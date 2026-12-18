"""No real screening data or contact permissions are used by these offline tests."""

import csv
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import seed_web_reviews
from test_ranked import prepare, result

from leadgen import cli
from leadgen.admin import block
from leadgen.config import settings
from leadgen.db import connect
from leadgen.engine import assemble
from leadgen.evidence import compare_listing
from leadgen.prospects import DRAFT, TEMPLATE
from leadgen.sources import companies_house_api as ch


def command(mp: pytest.MonkeyPatch, *args: object) -> None:
    mp.setattr(sys, "argv", ["leads", *map(str, args)])
    cli.main()


def write(dest: Path, columns: tuple[str, ...], records: list[dict[str, str]]) -> None:
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(records)


def research(home: Path, count: int, approved: bool = False) -> None:
    prepare(home, count)
    db = connect(settings())
    db.execute("DELETE FROM screened")
    db.close()
    if not approved:
        (home / "config.toml").write_text("lia_approved=false\n")


def confirm(path: Path) -> list[dict[str, str]]:
    records = result(path)
    db = connect(settings())
    # These are invented fixtures only. Production proof comes from independent listing excerpts.
    fixtures = {
        row["id"]: assemble(db, row, True)
        for row in db.execute("""
            SELECT b.*,f.payload,f.expires,o.email AS oe,o.phone AS op,o.website AS ow,
            o.tags,s.fetched,NULL as stage,NULL AS employees FROM business b
            JOIN findings f ON b.id=f.id JOIN sources s ON s.id=b.origin LEFT JOIN osm o ON o.id=b.id""")
    }
    db.close()
    for r in records:
        b = fixtures[r["id"]]
        matches = [
            compare_listing(b, "https://directory.test/fixture", "{} Tel {}".format(b["name"], p))
            for p in b["phones"]
        ]
        r.update(
            phone_proof="|".join(m["phone_proof"] for m in matches),
            evidence_url="https://fictional.test/business",
            identity_basis="business_profile",
            review_decision="Confirmed",
            review_reason="Fixture reviewed for " + r["name"],
            reviewed_at_utc=datetime.now(UTC).isoformat(),
            next_step="Screen this fictional number.",
        )
    write(path, DRAFT, records)
    return records


def test_before_and_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    research(tmp_path, 8)
    review = tmp_path / "check.csv"
    queued = tmp_path / "pending.csv"
    numbers = tmp_path / "pending-screening.csv"
    calls = tmp_path / "calls.csv"
    command(monkeypatch, "prospects", "--trade", "roofing", "--out", review)
    data = confirm(review)
    assert len(data) == 8 and data[0]["score"] == "50" and data[-1]["score"] == "45"
    assert {r["priority"] for r in data} == {"High", "Standard"}
    assert all(r["list"] == "Phone research" for r in data)
    assert not {"phone", "email", "address", "other_phones"} & set(data[0])
    assert "113496" not in review.read_text() and "office@" not in review.read_text()
    # A hold and a blank may not be released. Reordering must not attach another firm's data.
    byid = {r["id"]: r for r in data}
    byid["ch:ZZ000006"]["review_decision"] = "Conflict"
    byid["ch:ZZ000007"]["review_decision"] = "Needs check"
    byid["ch:ZZ000008"]["review_decision"] = ""
    write(review, DRAFT, data[::-1])
    command(monkeypatch, "prospects", "--reviewed", review, "--out", queued)
    master = result(queued)
    assert len(master) == 5 and len(result(numbers)) == 5
    assert all(
        r["call_ok"] == "False" and not r["email"] and "DO NOT CALL" in r["use_only"] for r in master
    )
    assert all(r["phone"] == "0113496" + r["id"][-4:] for r in master)
    assert all(r["review_reason"].endswith(r["name"]) for r in master)
    assert not result(tmp_path / "pending-email-only.csv")
    nums = result(numbers)
    assert all(tuple(r) == TEMPLATE and not any(r[k] for k in TEMPLATE[1:]) for r in nums)
    assert "113496" not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        command(monkeypatch, "ranked", "--out", calls)
    assert not calls.exists()
    assert connect_count() == 0
    with pytest.raises(SystemExit):
        command(monkeypatch, "ingest", "tps", "--file", numbers)
    assert connect_count() == 0
    # Five current outcomes plus a clear record which was never confirmed by the reviewer.
    nums.append(dict(phone="01134960007"))
    for row, pair in zip(
        nums,
        [
            ("clear", "clear"),
            ("listed", "clear"),
            ("clear", "listed"),
            ("clear", "unknown"),
            ("clear", "clear"),
            ("clear", "clear"),
        ],
        strict=True,
    ):
        row.update(screened_at=str(date.today()), provider="synthetic", tps=pair[0], ctps=pair[1])
    nums[4]["screened_at"] = str(date.today() - timedelta(days=28))
    processed = tmp_path / "checked.csv"
    write(processed, TEMPLATE, nums)
    command(monkeypatch, "ingest", "tps", "--file", processed)
    assert connect_count() == 6
    with pytest.raises(SystemExit):
        command(monkeypatch, "ranked", "--reviewed", review, "--out", calls)
    (tmp_path / "config.toml").write_text("lia_approved=true\n")
    command(monkeypatch, "ranked", "--reviewed", review, "--out", calls)
    assert [r["id"] for r in result(calls)] == ["ch:ZZ000001"]
    first = result(calls)[0]
    assert first["call_ok"] == "True" and first["review_decision"] == "Confirmed"
    assert first["score"] == byid[first["id"]]["score"]
    email = result(tmp_path / "calls-email-only.csv")
    assert {r["id"] for r in email} == {"ch:ZZ000003", "ch:ZZ000005"}
    assert all(r["email"] and "phone" not in r for r in email)
    command(monkeypatch, "prospects", "--reviewed", review, "--out", tmp_path / "again.csv")
    pending = result(tmp_path / "again-screening.csv")
    assert [r["phone"] for r in pending] == ["01134960005"]
    assert all(r["call_ok"] == "False" for r in result(tmp_path / "again.csv"))
    assert not any("113496" in p.read_text() for p in tmp_path.rglob("*.log"))


def connect_count() -> int:
    db = connect(settings())
    try:
        return int(db.execute("SELECT count(*) FROM screened").fetchone()[0])
    finally:
        db.close()


def test_all_batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    research(tmp_path, 1100)
    review = tmp_path / "check.csv"
    command(monkeypatch, "prospects", "--out", review)
    assert len(confirm(review)) == 1100
    command(monkeypatch, "prospects", "--out", tmp_path / "all.csv", "--reviewed", review)
    ranked = result(tmp_path / "all.csv")
    assert len(ranked) == len(result(tmp_path / "all-screening.csv")) == 1100
    assert sum(r["priority"] == "High" for r in ranked) == 157
    assert [int(r["rank"]) for r in ranked] == list(range(1, 1101))
    assert [r["id"] for r in ranked] == [r["id"] for r in result(review)]
    assert connect_count() == 0


def test_multi_number_shared_and_email(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    research(tmp_path, 4, True)
    db = connect(settings())
    db.execute("UPDATE findings SET payload=json_remove(payload,'$.phones') WHERE id='ch:ZZ000003'")
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.phones',json(?)) WHERE id='ch:ZZ000002'",
        (json.dumps(["+441134960001", "+441134960002", "NOT_A_NUMBER"]),),
    )
    seed_web_reviews(db)
    db.close()
    queue = tmp_path / "draft.csv"
    command(monkeypatch, "prospects", "--out", queue)
    assert "office@" not in queue.read_text()
    confirm(queue)
    command(monkeypatch, "prospects", "--reviewed", queue, "--out", tmp_path / "a.csv")
    a, b = result(tmp_path / "a.csv"), result(tmp_path / "a-email-only.csv")
    assert len(a) == 3 and len(b) == 1
    assert a[1]["other_phones"] == "01134960002"
    assert b[0]["email"] and "phone" not in b[0]
    assert not set(r["id"] for r in a) & set(r["id"] for r in b)
    assert [r["phone"] for r in result(tmp_path / "a-screening.csv")] == [
        "01134960001",
        "01134960002",
        "01134960004",
    ]


def test_suppression_freshness_and_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    research(tmp_path, 9)
    review = tmp_path / "draft.csv"
    command(monkeypatch, "prospects", "--out", review)
    confirm(review)
    db = connect(settings())
    block(db, "phone", "01134960001")
    block(db, "company", "ZZ000002")
    db.execute("UPDATE business SET name='New Roofing' WHERE id='ch:ZZ000003'")
    db.execute("UPDATE findings SET expires=0 WHERE id='ch:ZZ000004'")
    db.execute(
        "UPDATE website_reviews SET note='Superseded by a different review' WHERE id='ch:ZZ000005'"
    )
    db.execute("UPDATE website_reviews SET decision='uncertain' WHERE id='ch:ZZ000006'")
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.site_status','parked') WHERE id='ch:ZZ000007'"
    )
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.phones[0]','+441134969999') WHERE id='ch:ZZ000008'"
    )
    db.close()
    command(monkeypatch, "prospects", "--reviewed", review, "--out", tmp_path / "a.csv")
    assert [r["phone"] for r in result(tmp_path / "a-screening.csv")] == ["01134960009"]
    command(
        monkeypatch, "prospects", "--reviewed", review, "--town", "Bristol", "--out", tmp_path / "b.csv"
    )
    assert not result(tmp_path / "b-screening.csv")


@pytest.mark.parametrize(
    "case", ["stale", "blank", "time", "dupe", "typo", "injection", "collision", "overwrite"]
)
def test_bad_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    research(tmp_path, 2)
    review = tmp_path / "draft.csv"
    command(monkeypatch, "prospects", "--out", review)
    rows = confirm(review)
    if case == "stale":
        rows[1]["reviewed_at_utc"] = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    if case == "time":
        rows[1]["reviewed_at_utc"] = "tomorrow"
    if case == "blank":
        rows[1]["review_reason"] = ""
    if case == "dupe":
        rows.append(rows[0])
    if case == "typo":
        rows[1]["review_decision"] = "Confimred"
    if case == "injection":
        rows[1]["review_reason"] = "Call this number 01134960003"
    write(review, DRAFT, rows)
    path = tmp_path / "a-screening.csv"
    if case == "collision":
        path.write_text("existing")
    if case == "overwrite":
        with pytest.raises(SystemExit):
            command(monkeypatch, "prospects", "--out", review)
        assert result(review) == rows
        return
    with pytest.raises(SystemExit):
        command(monkeypatch, "prospects", "--reviewed", review, "--out", tmp_path / "a.csv")
    assert not (tmp_path / "a.csv").exists()
    if case == "collision":
        assert path.read_text() == "existing"
    else:
        assert not path.exists()


def test_refresh_without_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    research(tmp_path, 2)
    (tmp_path / "config.toml").write_text("online=true\n")
    (tmp_path / ".env").write_text("LEADS_CONTACT_URL=https://demo.test/privacy\n")
    registry = AsyncMock()
    monkeypatch.setattr(ch, "sync", registry)
    command(monkeypatch, "prospects", "--refresh", "--out", tmp_path / "draft.csv")
    registry.assert_not_awaited()
    assert len(result(tmp_path / "draft.csv")) == 2


def test_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    command(
        monkeypatch, "prospects", "--dry-run", "--reviewed", "missing.csv", "--out", tmp_path / "a.csv"
    )
    assert not list(tmp_path.iterdir())
    assert json.loads(capsys.readouterr().out.splitlines()[0])["calling_allowed"] is False


def test_map_discovery_to_screening_without_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_overture import V, sample, scan

    from leadgen import engine
    from leadgen.site_review import FIELDS, today
    from leadgen.sources import overture

    (tmp_path / "config.toml").write_text("online=true\n")
    (tmp_path / ".env").write_text("LEADS_CONTACT_URL=https://demo.test/privacy\n")
    db = connect(settings())
    overture.install(db, V, scan(sample(1)))
    db.close()
    fake = AsyncMock(return_value={"site_status": "no_site", "independent_site_checked": True})
    monkeypatch.setattr(engine, "enrich", fake)
    command(monkeypatch, "prospects", "--region", "London", "--refresh", "--out", tmp_path / "first.csv")
    fake.assert_awaited_once()
    assert not result(tmp_path / "first.csv")
    web = tmp_path / "sites.csv"
    command(monkeypatch, "websites", "--review-file", web)
    entries = result(web)
    assert len(entries) == 1
    entries[0].update(
        decision="no_site_found",
        identity_match="name_phone",
        name_location_checked="yes",
        trading_names_checked="yes",
        clues_resolved="yes",
        checked_on=today().isoformat(),
        evidence_url="https://demo.test/place",
        review_note="Fictional map business verified against a sample trade entry.",
    )
    write(web, FIELDS, entries)
    command(monkeypatch, "ingest", "websites", "--file", web)
    review = tmp_path / "review.csv"
    command(monkeypatch, "prospects", "--region", "London", "--out", review)
    assert len(confirm(review)) == 1
    assert "79460001" not in review.read_text()
    command(monkeypatch, "prospects", "--reviewed", review, "--out", tmp_path / "map.csv")
    assert result(tmp_path / "map-screening.csv")[0]["phone"] == "02079460001"
    assert "Overture" in result(tmp_path / "map.csv")[0]["source_credits"]
    assert connect_count() == 0


def test_fallback_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_links(*args: object) -> None:
        raise OSError("no hardlinks on this volume")

    research(tmp_path, 1)
    monkeypatch.setattr(Path, "hardlink_to", no_links)
    review = tmp_path / "review.csv"
    command(monkeypatch, "prospects", "--out", review)
    confirm(review)
    command(monkeypatch, "prospects", "--reviewed", review, "--out", tmp_path / "research.csv")
    assert result(tmp_path / "research-screening.csv")[0]["phone"] == "01134960001"


def test_pending_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_overture import V, evidence, sample, scan

    from leadgen.sources import overture

    db = connect(settings())
    overture.install(db, V, scan(sample(1)))
    evidence(db)
    seed_web_reviews(db)
    db.execute("DELETE FROM screened")
    db.execute("DELETE FROM findings")
    db.close()
    command(monkeypatch, "prospects", "--trade", "roofing", "--out", tmp_path / "pending.csv")
    assert "1 reviewed but awaiting automated check" in capsys.readouterr().out
    assert result(tmp_path / "pending.csv") == []
