"""Real CLI and local fixture database. Network access forbidden by conftest."""

import io
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from test_first_pass import DAY, TAT, YT, card, manifest
from test_prospects import command, write
from test_ranked import result

from leadgen.admin import block
from leadgen.cache import digest
from leadgen.config import settings
from leadgen.db import connect
from leadgen.enrich import website_finder
from leadgen.first_pass import read, run, save
from leadgen.prospects import DRAFT
from leadgen.website_links import entries, evidence, summary


def linked(
    name: str = "Aster", line: str = "02079460001", url: str = "https://aster-example.co.uk/"
) -> str:
    return card(name, line, link=f'<div class="icon-web"><a href="{url}">Website</a></div>')


def setup(path: Path, html: str) -> Path:
    db = connect(settings())
    db.close()
    page = manifest(path, html)
    run(settings(), page, path / "first", 100, 1)
    return page


def test_automatic_queue_and_backfill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    page = setup(p, linked() + linked() + card("Elm", "02079460002"))
    assert {r["kind"] for r in read(p / "first" / "requests.jsonl")} == {"name", "phone"}
    assert len(read(p / "first" / "requests.jsonl")) == 2
    assert read(p / "first" / "batch-0001.jsonl")[0]["name"] == "Elm"
    page.write_text(
        f"file,url,captured,unlinked_only\ncards.html,{YT}?page=2,{DAY},1\n", encoding="utf8"
    )
    for _ in range(2):
        command(monkeypatch, "website-links", "--backfill", page, "--offline")
    with connect(settings()) as db:
        (item,) = entries(db)
        assert item["state"] == "deferred" and item["found_on"] == DAY and len(item["sources"]) == 2
        assert {r["source"] for r in item["sources"]} == {YT, YT + "?page=2"}
        assert not db.execute("SELECT * FROM business").fetchall()
    assert not (p / "Researched.xlsx").exists() and not (p / "Screening.csv").exists()
    run(settings(), manifest(p, card("Aster", "02079460001")), p / "second", 100, 1)
    assert not read(p / "second" / "requests.jsonl")
    command(monkeypatch, "website-links", "--snapshot", p / "queue.xlsx")
    with ZipFile(p / "queue.xlsx") as z:
        assert b"DO NOT CALL" in z.read("xl/sharedStrings.xml")
    with connect(settings()) as db:
        block(db, "phone", "02079460001")
        assert summary(db)["businesses"] == 0
    run(settings(), manifest(p, linked()), p / "third", 100, 1)
    with connect(settings()) as db:
        assert summary(db)["businesses"] == 0


def test_new_profile_link_cancels_other_jobs(tmp_path: Path) -> None:
    p = tmp_path
    db = connect(settings())
    db.close()
    (p / "card.html").write_text("""
       <div class="profile-review-card">
       <a class="profile-review-card__heading-link" href="/traders/example">Example</a>
       <div class="profile-review-card__desc"><p><b>Plumbers</b> in <b>Harrow</b></p></div>
       <div class="profile-review-card__tel-no"><a href="tel:02079460001">Call</a></div>
       </div>""")
    page = p / "pages.csv"
    page.write_text(f"file,url,captured\ncard.html,{TAT},{DAY}\n")
    (p / "results").mkdir()
    url = "https://www.trustatrader.com/traders/example"
    save(
        p / "results" / "one.jsonl",
        [
            dict(
                id=digest("profile\n" + url),
                kind="profile",
                query=url,
                checked=DAY,
                service="Test",
                links=["https://example-plumbing.co.uk/"],
                status="ok",
                hits=[dict(url=url, title="Example")],
            )
        ],
    )
    run(settings(), page, p, 100, 1)
    assert not read(p / "requests.jsonl")
    with connect(settings()) as db:
        assert entries(db)[0]["sources"][0]["sites"] == ["https://example-plumbing.co.uk/"]


def test_incomplete_search_is_saved_once_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    page = setup(p, card("Aster", "02079460001"))
    folder = p / "first"
    job = next(j for j in read(folder / "requests.jsonl") if j["kind"] == "name")
    (folder / "results").mkdir()
    save(
        folder / "results" / "failed.jsonl",
        [job | dict(checked=DAY, status="failed", service="Fixture", hits=[])],
    )
    metrics = run(settings(), page, folder, 100, 1)
    assert metrics["followup_searches_deferred"] == 2 and not read(folder / "requests.jsonl")
    run(settings(), page, folder, 100, 1)
    assert not read(folder / "requests.jsonl")
    command(monkeypatch, "website-links", "--batch", p / "deferred.jsonl", "--offline")
    (item,) = read(p / "deferred.jsonl")
    assert item["checks"] == [] and "name check failed" in item["previous_reason"]
    with connect(settings()) as db:
        assert len(evidence(db, item["id"])) == 1
        assert {q["kind"] for q in evidence(db, item["id"])[0]["followups"]} == {"name", "phone"}


def test_link_batch_progress_and_conflicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    setup(
        p,
        linked()
        + linked("Birch", "02079460002", "https://birch-example.co.uk/")
        + linked("Elm", "02079460003"),
    )
    command(
        monkeypatch, "website-links", "--batch", p / "one.jsonl", "--size", 2, "--inspect", "--offline"
    )
    a, b = read(p / "one.jsonl")
    assert a["checks"][0]["access"] == "manual_check_needed"
    a.update(outcome="no_site_found", checked_on=DAY, reason="Site did not open for inspection.")
    a["checks"][0].update(access="failed")
    b.update(outcome="found", checked_on=DAY, reason="Business name and phone agree on the site.")
    b["checks"][0].update(
        access="opened",
        destination="https://birch-example.co.uk/about",
        ownership="business",
        reason="Exact trading name and business line agree.",
    )
    save(p / "one.jsonl", [a, b])
    for _ in range(2):
        command(monkeypatch, "website-links", "--apply", p / "one.jsonl")
    with connect(settings()) as db:
        assert [r["state"] for r in entries(db)] == ["held", "excluded", "deferred"]
        assert db.execute("SELECT count(*) FROM website_link_reviews").fetchone()[0] == 2
        assert not db.execute("SELECT * FROM business").fetchall()
    command(monkeypatch, "website-links", "--batch", p / "two.jsonl", "--size", 1)
    assert read(p / "two.jsonl")[0]["directory"]["business"] == "Elm"
    command(monkeypatch, "website-links", "--batch", p / "held.jsonl", "--held")
    assert read(p / "held.jsonl")[0]["id"] == a["id"]
    setup(p, linked("Elm", "02079460003", "https://another-site.co.uk"))
    (stale,) = read(p / "two.jsonl")
    stale.update(outcome="held", reason="This version should not change anything.", checked_on=DAY)
    save(p / "two.jsonl", [stale])
    command(monkeypatch, "website-links", "--apply", p / "two.jsonl")
    with connect(settings()) as db:
        assert entries(db)[-1]["state"] == "deferred" and len(entries(db)[-1]["sources"]) == 2


def test_inspect_explicit_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    (p / "config.toml").write_text('online=true\npermitted_domains=["aster-example.co.uk"]\n')
    monkeypatch.setattr(
        "leadgen.cli.settings",
        lambda: settings().model_copy(update={"contact_url": "https://test.co.uk/contact"}),
    )
    mock = AsyncMock(
        return_value=dict(
            url="https://aster-example.co.uk/contact",
            parked=False,
            text="Aster in London. Telephone 020 7946 0001.",
        )
    )
    monkeypatch.setattr(website_finder, "readpage", mock)
    setup(p, linked())
    command(monkeypatch, "website-links", "--batch", p / "offline.jsonl")
    mock.assert_not_called()
    command(monkeypatch, "website-links", "--batch", p / "online.jsonl", "--inspect")
    mock.assert_awaited_once()
    (item,) = read(p / "online.jsonl")
    assert item["checks"][0]["identity_matches"] == ["name_phone"]
    assert item["checks"][0]["destination"].endswith("/contact") and not item["outcome"]


def approve(p: Path, mp: pytest.MonkeyPatch) -> None:
    command(mp, "website-links", "--batch", p / "links.jsonl")
    (item,) = read(p / "links.jsonl")
    item.update(
        outcome="no_site_found",
        checked_on=DAY,
        reason="Advertised page is a different firm with another address.",
    )
    item["checks"][0].update(
        access="opened",
        destination="https://other-example.co.uk",
        ownership="other",
        reason="Destination has a different name and another registered address.",
    )
    item["directory"].update(
        company_status="active",
        company_type="unconfirmed",
        region="London",
        coverage_url=YT + "Aster",
        coverage_note="The London profile lists local construction services.",
        name_location_checked="yes",
        trading_names_checked="yes",
        clues_resolved="yes",
        identity_match="name_phone",
        evidence_url=YT + "Aster",
        review_note="Aster and London area searches found no business site after resolving the link.",
    )
    save(p / "links.jsonl", [item])
    command(
        mp, "website-links", "--apply", p / "links.jsonl", "--prospects", p / "review.csv", "--offline"
    )


def test_handoff_requires_independent_phone_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path
    setup(p, linked())
    approve(p, monkeypatch)
    assert not (p / "Researched.xlsx").exists()
    (row,) = result(p / "review.csv")
    row.update(
        identity_basis="business_profile",
        review_decision="Confirmed",
        reviewed_at_utc=datetime.now(UTC).isoformat(),
        evidence_url=YT + "Aster",
        review_reason="The London builders profile identifies this exact business.",
    )
    write(p / "review.csv", DRAFT, [row])
    command(monkeypatch, "workbooks", "--reviewed", p / "review.csv", "--folder", p / "live")
    assert result(p / "live" / "Screening.csv") == []
    with connect(settings()) as db:
        assert summary(db)["awaiting_review"] == 1
    capsys.readouterr()
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(dict(id=row["id"], url=YT + "Aster", text="Aster London Builders, 020 7946 0001"))
        ),
    )
    command(monkeypatch, "match-phones", "--format", "jsonl")
    row["phone_proof"] = json.loads(capsys.readouterr().out.splitlines()[0])["results"][0]["phone_proof"]
    assert row["phone_proof"]
    write(p / "confirmed.csv", DRAFT, [row])
    command(monkeypatch, "workbooks", "--reviewed", p / "confirmed.csv")
    with ZipFile(p / "live" / "Researched.xlsx") as z:
        xml = z.read("xl/worksheets/sheet1.xml")
        assert b"DO NOT CALL" in xml and b"02079460001" in xml
    assert result(p / "live" / "Screening.csv") == [
        dict(phone="02079460001", screened_at="", tps="", ctps="", provider="")
    ]
    with connect(settings()) as db:
        assert summary(db)["exported"] == 1
