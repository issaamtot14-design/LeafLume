"""Persistent restrictions use only synthetic records with network access disabled."""

import json
from pathlib import Path
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from conftest import seed_web_reviews
from test_finalize import book, checked, export
from test_prospects import command, research, write
from test_ranked import result

from leadgen import engine
from leadgen.admin import purge
from leadgen.cache import digest
from leadgen.compliance import suppressed
from leadgen.config import settings
from leadgen.db import connect
from leadgen.prospects import TEMPLATE


def finalize(p: Path, mp: pytest.MonkeyPatch, rows: list[dict[str, str]], stem: str = "done") -> None:
    path = p / (stem + "-input.csv")
    write(path, TEMPLATE, rows)
    command(mp, "finalize", "--file", path, "--out", p / (stem + ".xlsx"))


def test_listed_overrides_alternates_and_forgets_phone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 3, True)
    db = connect(settings())
    for i in (1, 2):
        raw = [f"+44113496000{i}", f"+44113496001{i}"]
        db.execute(
            """UPDATE findings SET payload=json_set(payload,'$.phones',json(?),'$.published',json(?)) WHERE id=?""",
            (
                json.dumps(raw),
                json.dumps({"phones": dict.fromkeys(raw, "https://example.test")}),
                f"ch:ZZ00000{i}",
            ),
        )
    seed_web_reviews(db)
    db.close()
    rows = export(p, monkeypatch)
    returns = [checked(x) for x in rows]
    for row in returns:
        if row["phone"].endswith("01"):
            row["ctps"] = "listed"
        if row["phone"].endswith("02"):
            row["tps"] = "listed"
    finalize(p, monkeypatch, returns)
    assert not result(p / "research-screening.csv")
    assert not result(p / "research.csv")
    assert not book(p / "research.xlsx", "Phone research")[0]
    calls, mail = book(p / "done.xlsx")
    assert [r["Phone"] for r in calls] == ["01134960003"]
    assert [r["Email"] for r in mail] == ["office@roof-1.test"] and "Phone" not in mail[0]
    assert "Call eligible" not in mail[0]
    assert result(p / "done-do-not-interact.csv") == [{"business_name": "Example Roofing 0002"}]
    with ZipFile(p / "done.xlsx") as z:
        text = b" ".join(z.read(f) for f in z.namelist() if f.endswith(".xml"))
    for f in (p / "done.csv", p / "done-email-only.csv", p / "done-do-not-interact.csv"):
        text += f.read_bytes()
    for row in rows:
        if not row["phone"].endswith("03"):
            assert row["phone"][1:].encode() not in text
    db = connect(settings())
    assert suppressed(db, {"id": "ch:ZZ000002"})
    assert not suppressed(db, {"id": "ch:ZZ000001"})
    assert (
        "113496" not in db.execute("SELECT payload FROM findings WHERE id='ch:ZZ000002'").fetchone()[0]
    )
    assert {r[0] for r in db.execute("SELECT token FROM listed_numbers")} == {
        digest("+441134960001"),
        digest("+441134960002"),
    }
    # The operator policy outlives normal result retention. No line for either company may return.
    db.execute("DELETE FROM screened")
    db.close()
    command(monkeypatch, "prospects", "--reviewed", p / "review.csv", "--out", p / "future.csv")
    assert [r["phone"] for r in result(p / "future-screening.csv")] == ["01134960003"]
    assert [r["id"] for r in result(p / "future-email-only.csv")] == ["ch:ZZ000001"]
    assert "other_phones" not in result(p / "future-email-only.csv")[0]
    finalize(p, monkeypatch, [checked(x) for x in rows], "rerun")
    assert result(p / "rerun-do-not-interact.csv") == result(p / "done-do-not-interact.csv")
    assert [r["Phone"] for r in book(p / "rerun.xlsx")[0]] == ["01134960003"]
    command(monkeypatch, "ranked", "--out", p / "legacy.csv")
    assert [r["id"] for r in result(p / "legacy.csv")] == ["ch:ZZ000003"]


def test_only_confirmed_effective_listings_permanent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 10, True)
    by_id = {int(r["phone"][-4:]): r for r in export(p, monkeypatch)}
    returns = [
        checked(by_id[2], "unknown"),
        checked(by_id[4], "listed", age=28),
        checked(by_id[6], "listed", age=1),
        checked(by_id[6]),
        checked(by_id[8], ctps="listed"),
        checked(by_id[8]),
        checked(by_id[10], "listed") | {"provider": ""},
        checked({"phone": "01134969999"}, "listed"),
    ]
    finalize(p, monkeypatch, returns)
    assert result(p / "done-do-not-interact.csv") == [{"business_name": "Example Roofing 0008"}]
    assert [r["Phone"] for r in book(p / "done.xlsx")[0]] == [by_id[6]["phone"]]
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM listed_numbers").fetchone()[0] == 1
    db.execute("DELETE FROM screened")
    db.close()
    command(monkeypatch, "prospects", "--reviewed", p / "review.csv", "--out", p / "later.csv")
    assert {r["phone"] for r in result(p / "later-screening.csv")} == {
        r["phone"] for i, r in by_id.items() if i != 8
    }
    finalize(p, monkeypatch, [checked(by_id[4], ctps="listed")], "second")
    assert result(p / "second-do-not-interact.csv") == [
        {"business_name": f"Example Roofing 000{i}"} for i in (4, 8)
    ]


def test_failed_import_does_not_suppress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 2, True)
    a, b = export(p, monkeypatch)
    with pytest.raises(SystemExit):
        finalize(p, monkeypatch, [checked(b, "listed"), checked(a, "invalid")])
    db = connect(settings())
    assert not suppressed(db, {"id": "ch:ZZ000002"})
    assert all(
        db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] == 0
        for t in ("screened", "listed_numbers", "call_restrictions", "do_not_interact")
    )
    assert (
        "1134960002" in db.execute("SELECT payload FROM findings WHERE id='ch:ZZ000002'").fetchone()[0]
    )
    db.close()
    assert not (p / "done-do-not-interact.csv").exists()


def test_exclusion_skips_checks_and_survives_reimport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 2, True)
    db = connect(settings())
    db.execute("UPDATE business SET name='Example Roofing 0002' WHERE id='ch:ZZ000001'")
    db.execute("""INSERT INTO business SELECT 'osm:n777',name,kind,status,pc,district,town,county,address,inc,
              accounts,s1,s2,s3,s4,origin,created FROM business WHERE id='ch:ZZ000002'""")
    db.execute(
        "INSERT INTO osm VALUES('osm:n777','craft=roofer',0,0,'','+441134960002','','ch:ZZ000002',1)"
    )
    seed_web_reviews(db)
    db.close()
    a, b = export(p, monkeypatch)
    finalize(p, monkeypatch, [checked(a), checked(b, "listed")])
    assert len(book(p / "done.xlsx")[0]) == 1
    command(monkeypatch, "websites", "--include-reviewed", "--review-file", p / "web.csv")
    assert [r["id"] for r in result(p / "web.csv")] == ["ch:ZZ000001"]
    db = connect(settings())
    assert suppressed(db, {"id": "osm:n777"}) and not suppressed(db, {"id": "ch:ZZ000001"})
    assert db.execute("SELECT phone FROM osm WHERE id='osm:n777'").fetchone()[0] == ""
    db.execute("UPDATE osm SET phone='+441134969999' WHERE id='osm:n777'")
    assert db.execute("SELECT phone FROM osm WHERE id='osm:n777'").fetchone()[0] == ""
    db.execute("UPDATE business SET created=0 WHERE id IN ('osm:n777','ch:ZZ000002')")
    purge(db, settings(), 1)
    assert db.execute("SELECT count(*) FROM do_not_interact").fetchone()[0] == 1
    db.execute("""INSERT INTO business SELECT 'ch:ZZ000002','Renamed Roofing',kind,status,pc,district,town,county,address,inc,
              accounts,s1,s2,s3,s4,origin,created FROM business WHERE id='ch:ZZ000001'""")
    db.execute(
        "INSERT INTO osm VALUES('osm:n777','craft=roofer',0,0,'','+441134960002','','ch:ZZ000002',1)"
    )
    assert db.execute("SELECT phone FROM osm WHERE id='osm:n777'").fetchone()[0] == ""
    db.execute(
        "INSERT INTO findings SELECT 'ch:ZZ000002',payload,0,stamp FROM findings WHERE id='ch:ZZ000001'"
    )
    db.close()
    (p / "config.toml").write_text("lia_approved=true\nonline=true\n")
    (p / ".env").write_text("LEADS_CONTACT_URL=https://demo.test/privacy\n")
    check = AsyncMock(return_value={})
    monkeypatch.setattr(engine, "enrich", check)
    command(monkeypatch, "prospects", "--refresh", "--out", p / "new.csv")
    check.assert_not_awaited()
    assert [r["id"] for r in result(p / "new.csv")] == ["ch:ZZ000001"]
