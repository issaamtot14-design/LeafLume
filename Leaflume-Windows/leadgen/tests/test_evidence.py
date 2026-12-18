"""Exercise the Codex handoff with invented names, reserved numbers and local excerpts."""

import io
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import seed_web_reviews
from test_finalize import book, checked
from test_prospects import command, confirm, research, write
from test_ranked import result

from leadgen.cache import digest
from leadgen.config import settings
from leadgen.db import connect, now
from leadgen.evidence import code, compare_listing, discovery, links
from leadgen.models import Obj
from leadgen.prospects import DRAFT, TEMPLATE

URL = "https://business.test/listing"
LINE = "+441134960002"


def test_excerpts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    research(tmp_path, 2)
    texts = [
        "Example Roofing 0002 Ltd – bookings +44 (0)113 496 0002",
        "Example Roofing 0001 – 0113 496 0002",
        "Example Roofing 0002 – 0113 496 0001",
        "Example Roofing 0002 – 0113 496 0001 or 0113 496 0002",
        "Registration ZZ000002 – 0113 496 0002",
        "Example Roofing 0002",
    ]
    source = "\n".join(json.dumps(dict(id="ch:ZZ000002", url=URL, text=text)) for text in texts)
    monkeypatch.setattr(sys, "stdin", io.StringIO(source))
    command(monkeypatch, "match-phones", "--format", "jsonl")
    out = capsys.readouterr().out
    report = json.loads(out.splitlines()[0])["results"]
    assert [r["result"] for r in report] == [
        "matched",
        "identity_mismatch",
        "number_mismatch",
        "split_per_line",
        "matched",
        "number_mismatch",
    ]
    assert all(bool(r["phone_proof"]) == (r["result"] == "matched") for r in report)
    assert "booking" not in out and "496 000" not in out and LINE not in out
    assert report[0]["phone_proof"] == report[4]["phone_proof"]


def test_line_binding() -> None:
    b: Obj = dict(
        id="ch:ZZ000002", name="Fictional Tiles Ltd", trading_names=["Acorn Interiors"], phones=[LINE]
    )
    s = compare_listing(b, URL, "Acorn Interiors, quotes 0113 496 0002")
    stamp = datetime.now(UTC)
    r = dict(
        identity_basis="business_profile",
        reviewed_at_utc=stamp.isoformat(),
        phone_proof=s["phone_proof"],
    )
    assert links(b, r, 7) == {LINE: URL}
    assert not links(b | {"id": "ch:ZZ000001"}, r, 7)
    assert not links(b | {"phones": ["+441134960003"]}, r, 7)
    assert not links(b, r | {"phone_proof": r["phone_proof"] + "-changed"}, 7)
    for delta in (-7, 1):
        d = (stamp.date() + timedelta(days=delta)).isoformat()
        assert not links(b, r | {"phone_proof": d + ":" + code(b["id"], LINE, URL, d) + ":" + URL}, 7)


def test_no_optional_requirements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 6, True)
    review = p / "review.csv"
    command(monkeypatch, "prospects", "--out", review)
    data = confirm(review)
    byid = {r["id"][-1]: r for r in data}
    byid["1"]["identity_basis"] = ""  # Missing identity blocks both routes.
    byid["2"]["phone_proof"] = byid["4"]["phone_proof"]  # Never approve a different ID.
    byid["3"]["phone_proof"] = ""  # Email is independent.
    byid["4"].update(
        owner="Incomplete owner",
        reputation="Unknown",
        staff="Tel 01134960004",
        staff_source=URL,
        staff_confidence="High",
    )
    byid["5"].update(
        owner="Sam Example",
        owner_source=URL,
        owner_confidence="High",
        enquiries_contact="Jess Example",
        enquiries_contact_source=URL,
        enquiries_contact_confidence="High",
        staff="Taylor Example, estimator",
        staff_source=URL,
        staff_confidence="Medium",
    )
    write(review, DRAFT, data)
    command(monkeypatch, "workbooks", "--reviewed", review)
    research_rows = result(p / "Researched.csv")
    assert {r["id"][-1] for r in research_rows} == {"4", "5", "6"}
    assert {r["id"][-1] for r in result(p / "Verified-Email-only.csv")} == {"3"}
    assert {r["score"] for r in research_rows} == {"45"}
    assert all(
        r["staff"] == r["owner"] == r["reputation"] == ""
        for r in research_rows
        if not r["id"].endswith("5")
    )
    assert all(
        r["phone_match"] == "Confirmed" and r["phone_source"] == "https://directory.test/fixture"
        for r in research_rows
    )
    rows = result(p / "Screening.csv")
    assert len(rows) == 3
    write(p / "return.csv", TEMPLATE, [checked(r) for r in rows])
    command(monkeypatch, "workbooks", "--file", p / "return.csv")
    first, second = book(p / "Verified.xlsx")
    assert len(first) == 3 and len(second) == 1
    assert all(
        r["Identity match"] == "business_profile" and r["Business phone match"] == "Confirmed"
        for r in first
    )
    lead = next(r for r in first if r["Business ID"].endswith("5"))
    assert lead["Owner"] == "Sam Example" and lead["Owner source"] == URL
    assert lead["Published enquiries contact"] == "Jess Example"
    write(
        p / "return.csv",
        TEMPLATE,
        [checked(r, ctps="listed") for r in rows if r["phone"].endswith("05")],
    )
    command(monkeypatch, "workbooks", "--file", p / "return.csv")
    mail = result(p / "Verified-Email-only.csv")
    assert len(mail) == 2 and all("phone_source" not in r and "enquiries_contact" not in r for r in mail)
    assert "Jess Example" not in (p / "Verified-Email-only.csv").read_text()
    assert not result(p / "Do-Not-Interact.csv")


def test_only_evidenced_alternate_can_clear(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 2, True)
    db = connect(settings())
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.phones[1]','+441134960099') WHERE id='ch:ZZ000002'"
    )
    db.execute(
        "INSERT INTO screened VALUES (?,?,?,?,?)",
        (digest(LINE), str(datetime.now(UTC).date()), 1, "earlier", now()),
    )
    seed_web_reviews(db)
    db.close()
    f = p / "review.csv"
    command(monkeypatch, "prospects", "--out", f)
    row = next(r for r in confirm(f) if r["id"].endswith("2"))
    assert row["published_lines"] == "2"
    row["phone_proof"] = row["phone_proof"].split("|")[-1]
    write(f, DRAFT, [row])
    command(monkeypatch, "workbooks", "--reviewed", f)
    assert not result(p / "Verified-Phone.csv")
    ret = result(p / "Screening.csv")
    assert [r["phone"] for r in ret] == ["01134960099"]
    write(
        p / "return.csv", TEMPLATE, [checked(ret[0]), checked({"phone": "01134960002"}, ctps="listed")]
    )
    command(monkeypatch, "workbooks", "--file", p / "return.csv")
    assert [r["phone"] for r in result(p / "Verified-Phone.csv")] == ["01134960099"]
    assert not result(p / "Do-Not-Interact.csv")
    assert not result(p / "Researched.csv")


def test_existing_review_needs_upgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 2, True)
    f = p / "review.csv"
    command(monkeypatch, "prospects", "--out", f)
    confirm(f)
    command(monkeypatch, "workbooks", "--reviewed", f)
    db = connect(settings())
    db.execute(
        "UPDATE workbook_reviews SET decision=json_remove(decision,'$.identity_basis','$.phone_proof')"
    )
    db.close()
    command(monkeypatch, "workbooks")
    assert not result(p / "Screening.csv")
    assert not result(p / "Verified-Email-only.csv")
    command(monkeypatch, "workbooks", "--reviewed", f)
    assert len(result(p / "Screening.csv")) == 2


def test_discovery_preserves_sources() -> None:
    refs = discovery(
        dict(
            company=["register", "https://register.test/profile", ""],
            osm=[["osm", URL, ""]],
            overture=[["map", "https://map.test/collection#sample", ""]],
        )
    )
    assert refs.split(" | ") == [
        URL,
        "https://map.test/collection#sample",
        "https://register.test/profile",
    ]
    assert discovery({"company": ["bulk", "file:///private/lead.csv", ""]}) == "bulk"


def test_similar_business_names_and_no_guessing() -> None:
    b = dict(id="ch:ZZ000002", name="J & K Roofing Services Ltd", phones=[LINE])
    assert compare_listing(b, URL, "J and K Roofing Services 0113 496 0002")["phone_proof"]
    assert not compare_listing(b, URL, "J and K Roofing Supplies 0113 496 0002")["phone_proof"]
    assert not compare_listing(b, URL, "J and K Roofing, 0113 496 0002")["phone_proof"]
