"""Fictional website decisions, provenance, changes and final campaign behaviour."""

import asyncio
import csv
import json
import sqlite3
import sys
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from test_overture import NUM, V, evidence, sample, scan

from leadgen import cli
from leadgen import site_review as web
from leadgen.admin import block, purge
from leadgen.config import Issue, Settings
from leadgen.engine import Query, run
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.sources import overture


@pytest.fixture
def net(db: sqlite3.Connection, conf: Settings) -> Iterator[Net]:
    overture.install(db, V, scan(sample(1)))
    n = Net(db, conf, Metrics())
    yield n
    asyncio.run(n.client.aclose())


def blank(net: Net, folder: Path) -> dict[str, str]:
    target = folder / "queue.csv"
    stats = web.queue(net, "roofers", "London", "", target, False)
    assert stats["queued"] == stats["domain_clues"] == 1
    with target.open(encoding="utf-8-sig") as f:
        row = next(csv.DictReader(f))
    assert "email_domain" in row["flags"]
    assert NUM not in target.read_text() and "info@" not in target.read_text()
    return row


def completed(net: Net, folder: Path) -> dict[str, str]:
    row = blank(net, folder)
    row.update(
        decision="no_site_found",
        identity_match="name_phone",
        evidence_url="https://trade.test/listing",
        name_location_checked="yes",
        trading_names_checked="yes",
        clues_resolved="yes",
        checked_on=web.today().isoformat(),
        review_note="Fictional business and area checked against its listing.",
    )
    return row


def submit(net: Net, folder: Path, *rows: dict[str, str]) -> None:
    target = folder / "done.csv"
    with target.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=web.FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    web.ingest(net, target)


def total(n: Net) -> int:
    return asyncio.run(run(n, Query(qualified=True, trade="roofing")))[1]


def test_double_check(net: Net, tmp_path: Path) -> None:
    evidence(net.db)
    assert total(net) == 0
    row = completed(net, tmp_path)
    submit(net, tmp_path, row)
    assert total(net) == 1
    rows, _ = asyncio.run(run(net, Query(trade="roofing")))
    assert rows[0]["web_review"] == "no_site_found"
    assert rows[0]["sources"]["web_review"][1] == row["evidence_url"]
    assert web.queue(net, "", "", "", None, False)["queued"] == 0
    with pytest.raises(Issue):
        submit(net, tmp_path, row)
    net.db.execute("DELETE FROM screened")
    assert total(net) == 0
    evidence(net.db)
    net.db.execute("UPDATE findings SET expires=1")
    assert total(net) == 0


@pytest.mark.parametrize("edit", ["name", "phone", "site", "expiry", "clue"])
def test_renew(net: Net, tmp_path: Path, edit: str) -> None:
    evidence(net.db)
    row = completed(net, tmp_path)
    submit(net, tmp_path, row)
    assert total(net) == 1
    if edit == "name":
        net.db.execute("UPDATE business SET name='Other Roofing Ltd'")
    if edit == "phone":
        net.db.execute("UPDATE osm SET phone='+442079460009'")
    if edit == "expiry":
        net.db.execute(
            "UPDATE website_reviews SET checked_on=?", ((web.today() - timedelta(days=7)).isoformat(),)
        )
    if edit == "site":
        net.db.execute("UPDATE osm SET website='https://demo.test'")
    if edit == "clue":
        newer = sample(2, num="+442079460003", site="https://same-business.test")
        newer["names"] = sample(1)["names"]
        overture.install(net.db, V, scan(sample(1), newer))
        evidence(net.db)
    assert total(net) == 0
    if edit != "site":
        q = web.queue(net, "roofing", "", "", None, False)
        assert q["queued"] == 1 and q["expired" if edit == "expiry" else "changed"] == 1


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("checked_on", "2099-01-01"),
        ("checked_on", "2000-01-01"),
        ("identity_key", "abc"),
        ("name_location_checked", ""),
        ("trading_names_checked", "no"),
        ("clues_resolved", "no"),
        ("review_note", "call the number " + NUM),
        ("review_note", "Contact help@example.test today"),
        ("decision", "guessed"),
        ("identity_match", "company_number"),
        ("identity_match", "name"),
        ("evidence_url", ""),
        ("evidence_url", "https://local.test/?phone=345"),
        ("evidence_url", "file:///tmp/page"),
        ("evidence_url", "https://u:p@x.test/"),
    ],
)
def test_rejects_incomplete(net: Net, tmp_path: Path, field: str, invalid: str) -> None:
    row = completed(net, tmp_path)
    row[field] = invalid
    with pytest.raises(Issue):
        submit(net, tmp_path, row)
    assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0


def test_atomic_and_suppressed(net: Net, tmp_path: Path) -> None:
    row = completed(net, tmp_path)
    for bad in (row, row | {"id": "ch:ZZ111111"}):
        with pytest.raises(Issue):
            submit(net, tmp_path, row, bad)
        assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0
    block(net.db, "phone", NUM)
    with pytest.raises(Issue):
        submit(net, tmp_path, row)
    assert web.queue(net, "", "", "", None, True)["queued"] == 0


def test_found_and_purge(net: Net, tmp_path: Path) -> None:
    evidence(net.db)
    row = completed(net, tmp_path)
    row["decision"] = "found"
    for url in [
        "https://www.facebook.com/demo",
        "https://www.yell.com/biz/demo",
        "https://find-and-update.company-information.service.gov.uk/company/11111111",
    ]:
        with pytest.raises(Issue):
            submit(net, tmp_path, row | {"evidence_url": url})
    submit(net, tmp_path, row | {"evidence_url": "https://roofer.test/contact"})
    assert total(net) == 0
    rows, _ = asyncio.run(run(net, Query(trade="roofing")))
    assert rows[0]["website"] == "https://roofer.test/contact" and rows[0]["site_status"] == "confirmed"
    net.db.execute("UPDATE business SET created=1")
    purge(net.db, net.s, 365)
    assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0


def test_uncertain(net: Net, tmp_path: Path) -> None:
    evidence(net.db)
    row = completed(net, tmp_path)
    submit(
        net,
        tmp_path,
        row | {"decision": "uncertain", "identity_match": "unresolved", "evidence_url": ""},
    )
    assert total(net) == 0
    assert web.queue(net, "", "", "", None, True)["uncertain"] == 1


def test_match(net: Net) -> None:
    url = "https://roof.test/"
    key = "ov:" + sample(1)["id"]
    title = sample(1)["names"]["primary"]
    assert web.compare(net, key, url, title)["identity_matches"] == []
    assert web.compare(net, key, url, "Someone else " + NUM)["identity_matches"] == []
    result = web.compare(net, key, url, title + " " + NUM + " E1 1AA")
    assert result["identity_matches"] == ["name_phone", "name_postcode"]
    assert NUM not in json.dumps(result) and result["requires_review"]
    assert net.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0] == 0
    with pytest.raises(Issue):
        web.compare(net, key, "https://facebook.com/", title)
    with pytest.raises(Issue):
        web.compare(net, key, url, "a" * 100001)


def test_command_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for args in (
        ["websites", "--review-file", str(tmp_path / "queue.csv")],
        ["ingest", "websites", "--file", "absent.csv"],
        ["match-site", "ch:ZZ000001", "--url", "https://example.test"],
    ):
        monkeypatch.setattr(sys, "argv", ["leads", *args, "--dry-run"])
        cli.main()
    assert not list(tmp_path.iterdir())
