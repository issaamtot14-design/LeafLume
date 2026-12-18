"""All directory examples use the test fixture's isolated home and reserved phone range."""

import io
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zipfile import ZipFile

import pytest
from test_prospects import command, write
from test_ranked import result
from test_workbooks import inspect

from leadgen.admin import block
from leadgen.config import settings
from leadgen.db import connect
from leadgen.prospects import DRAFT
from leadgen.site_review import today
from leadgen.sources.directory import COLUMNS


def listing(number: int) -> dict[str, str]:
    return dict.fromkeys(COLUMNS, "") | {
        "business": f"Example Roofing {number} Ltd",
        "company_number": f"ZZ{number:06}",
        "company_type": "ltd",
        "company_status": "active",
        "register_url": f"https://find-and-update.company-information.service.gov.uk/company/ZZ{number:06}",
        "listing_url": f"https://directory.test/firm/{number}",
        "town": "Harrow",
        "region": "Greater London",
        "trade": "roofing",
        "coverage_url": f"https://trade.test/roofing/{number}",
        "coverage_note": "Trade record identifies a Harrow roof repair specialist.",
        "phones": f"020 7946 {number:04}",
        "decision": "no_site_found",
        "identity_match": "company_number",
        "evidence_url": f"https://trade.test/roofing/{number}",
        "name_location_checked": "yes",
        "trading_names_checked": "yes",
        "clues_resolved": "yes",
        "checked_on": today().isoformat(),
        "review_note": "Trading name and Harrow location searches found only trade listings.",
    }


def test_directory_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path
    good = listing(1)
    rows = [
        good,
        listing(2) | {"clues_resolved": "", "phones": ""},
        listing(3) | {"decision": "found", "evidence_url": "https://roofer.test/"},
        good,
        listing(4) | {"checked_on": str(today() - timedelta(days=10))},
        listing(5) | {"company_status": "dissolved"},
    ]
    write(p / "input.csv", COLUMNS, rows)
    command(monkeypatch, "ingest", "directory", "--file", p / "input.csv", "--report", p / "report.csv")
    report = result(p / "report.csv")
    assert [r["decision"] for r in report] == [
        "imported",
        "held",
        "excluded",
        "duplicate",
        "held",
        "excluded",
    ]
    assert "clues_resolved" in report[1]["reason"] and "published business phone" in report[1]["reason"]
    assert "7946" not in (p / "report.csv").read_text()
    assert not settings().lia_approved and not settings().online
    review = p / "review.csv"
    command(monkeypatch, "prospects", "--trade", "roofing", "--region", "London", "--out", review)
    draft = result(review)
    assert len(draft) == 1
    row = draft[0]
    assert row["id"] == "ch:ZZ000001" and row["score"] == "50"
    assert good["listing_url"] in row["source"] and "7946" not in review.read_text()
    capsys.readouterr()
    entry = {
        "id": row["id"],
        "url": "https://profile.test/harrow",
        "text": "Example Roofing 1 Ltd | 020 7946 0001",
    }
    same_source = entry | {"url": good["listing_url"]}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(same_source)))
    command(monkeypatch, "match-phones", "--format", "jsonl")
    refusal = json.loads(capsys.readouterr().out.splitlines()[0])["results"][0]
    assert refusal["result"] == "independent_source_required" and not refusal["phone_proof"]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(entry)))
    command(monkeypatch, "match-phones", "--format", "jsonl")
    output = json.loads(capsys.readouterr().out.splitlines()[0])
    row.update(
        identity_basis="registration",
        review_decision="Confirmed",
        review_reason="Matched the fictional registration and trade profile.",
        evidence_url=good["register_url"],
        reviewed_at_utc=datetime.now(UTC).isoformat(),
        phone_proof=output["results"][0]["phone_proof"],
    )
    write(review, DRAFT, draft)
    command(monkeypatch, "workbooks", "--reviewed", review)
    assert inspect(p) == ([1], [], [])
    assert result(p / "Screening.csv") == [
        dict(phone="02079460001", screened_at="", tps="", ctps="", provider="")
    ]
    command(monkeypatch, "ingest", "directory", "--file", p / "input.csv", "--report", p / "again.csv")
    assert result(p / "again.csv")[0]["decision"] == "duplicate"
    db = connect(settings())
    block(db, "phone", good["phones"])
    db.close()
    command(monkeypatch, "workbooks")
    assert inspect(p) == ([], [], [])
    assert result(p / "Screening.csv") == []
    command(monkeypatch, "ingest", "directory", "--file", p / "input.csv", "--report", p / "blocked.csv")
    assert result(p / "blocked.csv")[0]["decision"] == "excluded"


@pytest.mark.parametrize("decision", ["uncertain", "found"])
def test_corrected_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: str) -> None:
    p = tmp_path
    good = listing(7)
    change = good | {"decision": decision, "evidence_url": "https://example-roofer.test/"}
    for i, row in enumerate([good, good | {"checked_on": str(today() - timedelta(days=1))}, change]):
        write(p / f"in{i}.csv", COLUMNS, [row])
        report = p / f"out{i}.csv"
        command(monkeypatch, "ingest", "directory", "--file", p / f"in{i}.csv", "--report", report)
        queue = p / f"draft{i}.csv"
        command(monkeypatch, "prospects", "--trade", "roofing", "--out", queue)
        assert len(result(queue)) == (1 if i < 2 else 0)
        if i == 2:
            assert "withdrawn" in result(report)[0]["reason"]


def test_directory_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    trustmark = "https://www.trustmark.org.uk/firms/Example%20Roofing-ABC?id=aaaa0000-1234-4321-abcd-000000000000"
    good = listing(8) | {"listing_url": trustmark, "emails": "office@example.test"}
    rows = [
        good,
        listing(9) | {"listing_url": trustmark},
        listing(10) | {"listing_url": "https://directory.test/firm/?token=tracking"},
        listing(11) | {"company_number": "00000000"},
        listing(12) | {"missing_evidence": "Service area is unconfirmed."},
        listing(13) | {"phones": "invalid"},
        listing(14) | {"checked_on": str(today() + timedelta(days=1))},
    ]
    write(p / "list.csv", COLUMNS, rows)
    command(monkeypatch, "ingest", "directory", "--file", p / "list.csv", "--report", p / "log.csv")
    report = result(p / "log.csv")
    assert [r["decision"] for r in report] == ["imported"] + ["held"] * 6
    assert "Service area is unconfirmed" in report[4]["reason"]
    command(monkeypatch, "prospects", "--trade", "roofing", "--out", p / "draft.csv")
    draft = result(p / "draft.csv")
    assert len(draft) == 1 and trustmark in draft[0]["source"]
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM findings").fetchone()[0] == 0
    db.execute(
        "INSERT INTO findings VALUES (?,?,?,?)",
        ("ch:ZZ000008", json.dumps({"site_status": "blocked"}), 4102444800, 1),
    )
    db.close()
    command(monkeypatch, "prospects", "--trade", "roofing", "--out", p / "after.csv")
    assert result(p / "after.csv") == []


def test_directory_links_only_the_matching_overture_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    map_id = "ov:00000000-0000-4000-8000-000000000008"
    good = listing(8) | {"map_id": map_id, "postcode": "HA11AA"}
    db = connect(settings())
    origin = db.execute(
        "INSERT INTO sources(kind,url,fetched,stamp) VALUES('overture','https://stac.test/',0,'test')"
    ).lastrowid
    db.execute(
        "INSERT INTO business VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            map_id,
            good["business"],
            "unconfirmed",
            "active",
            "HA11AA",
            "HA1",
            "HARROW",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            origin,
            0,
        ),
    )
    db.execute(
        "INSERT INTO osm VALUES(?,?,?,?,?,?,?,?,?)",
        (map_id, "overture=roofing", 51.0, 0.0, "", "+442079460008", "", "", 0.0),
    )
    db.execute(
        "INSERT INTO overture VALUES(?,?,?,?,?,?,?,?,?)",
        (map_id, "2026-11-18.0", "roofing", "roofing", "open", 0, "[]", 1.0, ""),
    )
    db.close()
    write(p / "input.csv", (*COLUMNS, "map_id"), [good | {"postcode": "HA12AA"}, good])
    command(
        monkeypatch, "ingest", "directory", "--file", p / "input.csv", "--report", p / "decisions.csv"
    )
    assert [r["decision"] for r in result(p / "decisions.csv")] == ["held", "imported"]
    command(monkeypatch, "prospects", "--trade", "roofing", "--out", p / "draft.csv")
    rows = result(p / "draft.csv")
    assert [r["id"] for r in rows] == ["ch:ZZ000008"]
    assert map_id.removeprefix("ov:") in rows[0]["source"]


@pytest.mark.parametrize("legal_form", ["sole trader", "unconfirmed", "partnership"])
def test_directory_phone_without_registration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    legal_form: str,
) -> None:
    p = tmp_path
    url = "https://directory.test/firm/example"
    business = "Example Roof Repairs"
    record = listing(8) | {
        "business": business,
        "company_number": "",
        "register_url": "",
        "company_type": legal_form,
        "identity_match": "name_phone",
        "listing_url": url,
        "coverage_url": url,
        "evidence_url": url,
    }
    write(p / "input.csv", COLUMNS, [record, record])
    command(monkeypatch, "ingest", "directory", "--file", p / "input.csv", "--report", p / "report.csv")
    assert [r["decision"] for r in result(p / "report.csv")] == ["imported", "duplicate"]
    draft = p / "review.csv"
    command(monkeypatch, "prospects", "--trade", "roofing", "--region", "London", "--out", draft)
    rows = result(draft)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"].startswith("dir:")
    capsys.readouterr()
    entry = {"id": row["id"], "url": url, "text": "Example Roof Repairs | 020 7946 0008"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(entry)))
    command(monkeypatch, "match-phones", "--format", "jsonl")
    match = json.loads(capsys.readouterr().out.splitlines()[0])["results"][0]
    assert match["result"] == "matched"
    row.update(
        identity_basis="business_profile",
        review_decision="Confirmed",
        review_reason="The trade listing covers Harrow and attributes the published line to the business.",
        evidence_url=url,
        reviewed_at_utc=datetime.now(UTC).isoformat(),
        phone_proof=match["phone_proof"],
    )
    write(draft, DRAFT, rows)
    command(monkeypatch, "workbooks", "--reviewed", draft)
    research = result(p / "Researched.csv")
    assert len(research) == 1 and research[0]["call_ok"] == "False"
    with ZipFile(p / "Researched.xlsx") as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml")
        assert b"DO NOT CALL" in sheet and row["id"].encode() in sheet
    assert result(p / "Screening.csv") == [
        dict(phone="02079460008", screened_at="", tps="", ctps="", provider="")
    ]
    assert result(p / "Verified-Email-only.csv") == []
    db = connect(settings())
    block(db, "phone", record["phones"])
    db.close()
    command(monkeypatch, "workbooks")
    assert result(p / "Screening.csv") == []
