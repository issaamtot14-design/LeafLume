"""End-to-end checks for number removal, entirely offline with synthetic records."""

import csv
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from conftest import seed_web_reviews
from test_finalize import book, checked, export
from test_prospects import command, research
from test_ranked import result
from test_restrictions import finalize

from leadgen.config import settings
from leadgen.db import connect

NO_PHONE = {
    "phone",
    "other_phones",
    "phone_status",
    "call_ok",
    "tps",
    "ctps",
    "provider",
    "screened_at",
    "screening_status",
    "use_only",
}


def verify_email(path: Path) -> None:
    with path.open(encoding="utf-8-sig", newline="") as f:
        fields = next(csv.reader(f))
    assert not NO_PHONE.intersection(fields)
    assert "email" in fields and "email_ok" in fields


def test_remove_previously_cleared_from_every_managed_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 3, True)
    rows = export(p, monkeypatch)
    finalize(p, monkeypatch, [checked(r) for r in rows], "previous")
    command(monkeypatch, "ranked", "--out", p / "ranked.csv")
    assert len(book(p / "previous.xlsx")[0]) == 3
    new = [checked(rows[0], ctps="listed"), checked(rows[1], tps="listed"), checked(rows[2])]
    finalize(p, monkeypatch, new, "current")
    assert result(p / "current-input.csv") == new
    assert not result(p / "research.csv")
    for stem in ("ranked", "previous", "current"):
        calls = result(p / (stem + ".csv"))
        assert len(calls) == 1 and calls[0]["id"] == "ch:ZZ000003" and calls[0]["rank"] == "1"
        verify_email(p / (stem + "-email-only.csv"))
    for f in p.glob("*.xlsx"):
        with ZipFile(f) as z:
            text = b" ".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))
            assert b"1134960001" not in text and b"1134960002" not in text
            xml = z.read("xl/worksheets/sheet2.xml")
            assert all(
                k not in xml
                for k in [b">Phone<", b"DO NOT CALL", b"Call eligible", b"TPS", b"Phone status"]
            )
    assert [r["Phone"] for r in book(p / "previous.xlsx")[0]] == [rows[2]["phone"]]
    assert [r["Email"] for r in book(p / "current.xlsx")[1]] == ["office@roof-1.test"]
    assert result(p / "current-do-not-interact.csv") == [{"business_name": "Example Roofing 0002"}]
    assert not result(p / "research-screening.csv")


def test_resume_with_deleted_phones_and_no_false_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 1, True)
    db = connect(settings())
    db.execute("""INSERT INTO business SELECT 'osm:n1',name,kind,status,pc,district,town,county,address,inc,
              accounts,s1,s2,s3,s4,origin,created FROM business WHERE id='ch:ZZ000001'""")
    db.execute(
        "INSERT INTO osm VALUES('osm:n1','craft=roofer',0,0,'','+441134960002','','ch:ZZ000001',1)"
    )
    seed_web_reviews(db)
    db.close()
    a, b = export(p, monkeypatch)
    finalize(p, monkeypatch, [checked(a, ctps="listed"), checked(b)])
    db = connect(settings())
    assert db.execute("SELECT phone FROM osm WHERE id='osm:n1'").fetchone()[0] == ""
    for _ in (1, 2):
        assert (
            "113496000"
            not in db.execute("SELECT payload FROM findings WHERE id='ch:ZZ000001'").fetchone()[0]
        )
        db.execute("UPDATE osm SET phone='+441134960002' WHERE id='osm:n1'")
        assert not db.execute("SELECT phone FROM osm WHERE id='osm:n1'").fetchone()[0]
        db.execute(
            """UPDATE findings SET payload=json_set(payload,'$.phones',json(?),'$.published.phones',json(?)) WHERE id='ch:ZZ000001'""",
            (json.dumps(["+441134960001"]), json.dumps({"+441134960001": "https://example.test"})),
        )
    db.close()
    finalize(p, monkeypatch, [], "again")
    assert book(p / "again.xlsx")[1][0]["Email"] == "office@roof-1.test"
    db = connect(settings())
    db.execute(
        """UPDATE findings SET payload=json_set(payload,'$.emails[0]','office@changed.test','$.mx[0]','office@changed.test') WHERE id='ch:ZZ000001'"""
    )
    db.close()
    finalize(p, monkeypatch, [], "changed")
    assert book(p / "changed.xlsx") == ([], [])


def test_modified_files_are_protected_and_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path
    research(p, 2, True)
    a, b = export(p, monkeypatch)
    edited = p / "research.xlsx"
    edited.write_bytes(b"User edits")
    capsys.readouterr()
    finalize(p, monkeypatch, [checked(a, "listed"), checked(b)])
    info = json.loads(capsys.readouterr().out.splitlines()[0])
    assert info["earlier_files_to_check"] == [str(edited)]
    assert edited.read_bytes() == b"User edits"
    assert not result(p / "research.csv")
    assert not result(p / "research-screening.csv")
    assert [r["Email"] for r in book(p / "done.xlsx")[1]] == ["office@roof-1.test"]


def test_upgrade_retains_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 1, True)
    export(p, monkeypatch)
    db = connect(settings())
    db.execute("DELETE FROM meta WHERE k='restricted_phones_removed_v1'")
    db.execute("INSERT INTO call_restrictions VALUES ('ch:ZZ000001','ch:ZZ000001',0)")
    assert (
        "1134960001" in db.execute("SELECT payload FROM findings WHERE id='ch:ZZ000001'").fetchone()[0]
    )
    db.close()
    db = connect(settings())
    assert (
        "1134960001"
        not in db.execute("SELECT payload FROM findings WHERE id='ch:ZZ000001'").fetchone()[0]
    )
    db.close()
    finalize(p, monkeypatch, [])
    assert book(p / "done.xlsx")[1][0]["Email"] == "office@roof-1.test"
