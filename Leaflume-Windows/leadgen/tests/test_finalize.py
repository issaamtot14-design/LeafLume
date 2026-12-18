"""Round-trip fictional reviews and screening files, inspecting actual Excel contents offline."""

import json
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from conftest import seed_web_reviews
from test_prospects import command, confirm, connect_count, research, write
from test_ranked import result

from leadgen.admin import block
from leadgen.config import settings
from leadgen.db import connect
from leadgen.prospects import DRAFT, TEMPLATE

type Rows = list[dict[str, str]]


def export(home: Path, mp: pytest.MonkeyPatch) -> Rows:
    review = home / "review.csv"
    command(mp, "prospects", "--out", review)
    confirm(review)
    command(mp, "prospects", "--reviewed", review, "--out", home / "research.csv")
    return result(home / "research-screening.csv")


def checked(
    row: dict[str, str], tps: str = "clear", ctps: str = "clear", age: int = 0
) -> dict[str, str]:
    return row | dict(
        tps=tps,
        ctps=ctps,
        screened_at=str(date.today() - timedelta(days=age)),
        provider="Fictional provider",
    )


def book(path: Path, first: str = "Phone") -> tuple[Rows, Rows]:
    with ZipFile(path) as z:
        assert z.testzip() is None
        names = ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet")
        assert [s.get("name") for s in names] == [first, "Email only"]
        sheets = []
        for i in (1, 2):
            tree = ET.fromstring(z.read(f"xl/worksheets/sheet{i}.xml"))
            assert tree.find(".//{*}autoFilter") is not None
            assert tree.find(".//{*}pane[@state='frozen']") is not None
            assert tree.find(".//{*}f") is None and tree.find(".//{*}hyperlink") is None
            rows = tree.findall(".//{*}sheetData/{*}row")
            if i == 1 and first == "Phone research":
                assert "DO NOT CALL" in "".join(rows[1].itertext())

            def values(row: ET.Element) -> list[str]:
                return ["".join(c.itertext()) for c in row.findall("{*}c")]

            fields = values(rows[3])
            sheets.append([dict(zip(fields, values(r), strict=True)) for r in rows[4:]])
            for row in rows[4:]:
                cells = row.findall("{*}c")
                if i == 1:
                    assert cells[fields.index("Phone")].get("t") == "inlineStr"
                assert cells[fields.index("Business ID")].get("t") == "inlineStr"
    return sheets[0], sheets[1]


def test_operator_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    p = tmp_path
    research(p, 12, True)
    db = connect(settings())
    db.execute("UPDATE findings SET payload=json_remove(payload,'$.phones') WHERE id='ch:ZZ000011'")
    seed_web_reviews(db)
    db.close()
    numbers = export(p, monkeypatch)
    before, mail = book(p / "research.xlsx", "Phone research")
    assert len(before) == len(numbers) == 11 and len(mail) == 1
    assert all(r["Call eligible"] == "False" for r in before)
    r = {int(x["phone"][-4:]): x for x in numbers}
    returned = [
        checked(r[1], "listed"),
        checked(r[2], "clear", "listed"),
        checked(r[3], "unknown"),
        checked(r[4], age=28),
        r[5],
        checked(r[6], ctps=""),
        checked(r[7]) | {"phone": "1134960007"},
        checked(r[8])
        | {
            "phone": "+44 (0)113 496 0008",
            "tps": "CLEAR",
            "screened_at": date.today().strftime("%d/%m/%Y"),
        },
        checked(r[9]),
        checked(r[9], ctps="listed"),
        checked(r[12]),
        checked({"phone": "01134969998"}),
    ]
    db = connect(settings())
    block(db, "phone", r[12]["phone"])
    db.close()
    file = p / "checked.csv"
    write(file, TEMPLATE, returned[::-1])
    old = {f: f.read_bytes() for f in (file, p / "review.csv")}
    capsys.readouterr()
    command(monkeypatch, "finalize", "--file", file)
    stdout = capsys.readouterr().out
    assert "113496" not in stdout and "office@" not in stdout
    info = json.loads(stdout.splitlines()[0])
    assert (info["phone"], info["email_only"], info["withheld_businesses"]) == (2, 5, 5)
    assert (
        info["expired_numbers"],
        info["incomplete_numbers"],
        info["missing_numbers"],
        info["outside_batch_rows"],
    ) == (1, 2, 1, 2)
    assert all(f.read_bytes() == b for f, b in old.items())
    assert not result(p / "research-email-only.csv")
    assert info["earlier_files_cleaned"] == 4 and not info["earlier_files_to_check"]
    calls, emails = book(p / "checked-cleared.xlsx")
    assert [r["Phone"] for r in calls] == ["01134960007", "01134960008"]
    assert [r["Rank"] for r in calls] == ["1", "2"] and [r["Priority"] for r in calls] == [
        "High",
        "Standard",
    ]
    assert all(
        r["TPS"] == r["CTPS"] == "clear"
        and r["Call eligible"] == "True"
        and r["Provider"] == "Fictional provider"
        for r in calls
    )
    assert calls[0]["Email"] and not calls[1]["Email"]
    assert {int(r["Business ID"][-4:]) for r in emails} == {1, 3, 5, 9, 11}
    assert all(
        r["Email"] and r["Email eligible"] == "True" and "Phone" not in r and "Call eligible" not in r
        for r in emails
    )
    for data, suffix in [(calls, ""), (emails, "-email-only")]:
        compare = result(p / ("checked-cleared" + suffix + ".csv"))
        assert [(r["id"], r["rank"], r.get("phone"), r["email"]) for r in compare] == [
            (r["Business ID"], r["Rank"], r.get("Phone"), r["Email"]) for r in data
        ]
    for f in p.glob("checked-cleared*"):
        text = (
            f.read_text()
            if f.suffix == ".csv"
            else "".join(ZipFile(f).read(f"xl/worksheets/sheet{i}.xml").decode() for i in (1, 2))
        )
        assert not any(r[i]["phone"][1:] in text for i in r if i not in (7, 8))
    # Seven distinct numbers with complete evidence. The conflicting duplicate shares one record.
    assert connect_count() == 7


def test_unknown_with_clear_alternate_and_empty_tabs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 2, True)
    db = connect(settings())
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.phones',json(?)) WHERE id='ch:ZZ000002'",
        (json.dumps(["+441134960002", "+441134960003"]),),
    )
    seed_web_reviews(db)
    db.close()
    a, b, c = export(p, monkeypatch)
    file = p / "returned.csv"
    write(file, TEMPLATE, [checked(b, "unknown"), checked(c), checked(a)])
    rev = p / "review.csv"
    data = result(rev)
    data[0]["local_evidence"] = "=1+1"
    write(rev, DRAFT, data)
    command(
        monkeypatch,
        "finalize",
        "--reviewed",
        rev,
        "--file",
        file,
        "--out",
        p / "ready.xlsx",
        "--high-score",
        "10",
    )
    calls, emails = book(p / "ready.xlsx")
    assert not emails and len(calls) == 2
    assert calls[1]["Phone"] == "01134960003" and all(r["Priority"] == "High" for r in calls)
    assert calls[0]["Local evidence"] == "'=1+1"
    # A later export may reuse current clearance which was not due for screening.
    write(file, TEMPLATE, [])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "again.xlsx")
    assert len(book(p / "again.xlsx")[0]) == 2
    # Explicit incomplete or adverse results cannot fall back to that previous clearance.
    write(file, TEMPLATE, [a, checked(c, ctps="unknown")])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "held.xlsx")
    calls, emails = book(p / "held.xlsx")
    assert not calls and len(emails) == 1 and "Phone" not in emails[0]


@pytest.mark.parametrize(
    "case",
    [
        "approval",
        "malformed",
        "existing",
        "emailcollision",
        "listcollision",
        "date",
        "phone",
        "header",
        "review",
        "extension",
    ],
)
def test_no_partial_release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    p = tmp_path
    research(p, 2, case != "approval")
    a, b = export(p, monkeypatch)
    out = p / "ready.xlsx"
    file = p / "returned.csv"
    rows = [checked(a), checked(b)]
    if case == "date":
        rows[1]["screened_at"] = str(date.today() + timedelta(days=1))
    if case == "phone":
        rows[1]["phone"] = "error" + b["phone"]
    if case == "malformed":
        rows[1]["tps"] = "OK"
    if case == "existing":
        out.write_bytes(b"keep me")
    if case == "listcollision":
        (p / "ready-do-not-interact.csv").write_bytes(b"keep me")
    if case == "emailcollision":
        (p / "ready-email-only.csv").write_bytes(b"keep me")
    if case == "review":
        (p / "review.csv").unlink()
    if case == "extension":
        out = p / "ready.xls"
    write(file, TEMPLATE, rows)
    if case == "header":
        file.write_text("phone,tps,ctps\n")
    with pytest.raises(SystemExit):
        command(monkeypatch, "finalize", "--file", file, "--out", out)
    assert connect_count() == 0 and not (p / "ready.csv").exists()
    assert all(f.read_bytes() == b"keep me" for f in p.glob("ready*"))


def test_plan_and_no_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    file = p / "checked.csv"
    command(monkeypatch, "finalize", "--file", file, "--dry-run", "--out", p / "empty.xlsx")
    assert not list(p.iterdir())
    research(p, 2, True)
    a, b = export(p, monkeypatch)
    db = connect(settings())
    db.execute("UPDATE findings SET expires=0 WHERE id='ch:ZZ000001'")
    db.close()
    write(file, TEMPLATE, [checked(a), checked(b, ctps="listed")])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "empty.xlsx")
    assert book(p / "empty.xlsx") == ([], [])
    assert connect_count() == 1


def test_all_priorities(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 501, True)
    rows = export(p, monkeypatch)
    file = p / "checked.csv"
    write(file, TEMPLATE, [checked(r) for r in rows[::-1]])
    command(monkeypatch, "finalize", "--file", file)
    calls, emails = book(p / "checked-cleared.xlsx")
    assert not emails and len(calls) == 501
    assert [r["Priority"] for r in calls] == ["High"] * 71 + ["Standard"] * 430
    assert [int(r["Rank"]) for r in calls] == list(range(1, 502))


def test_newer_and_conflicting_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    research(p, 2, True)
    a, b = export(p, monkeypatch)
    file = p / "checked.csv"
    write(file, TEMPLATE, [checked(a, age=1), checked(b, tps="unknown", age=1)])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "yesterday.xlsx")
    calls, _ = book(p / "yesterday.xlsx")
    assert [r["Phone"] for r in calls] == [a["phone"]]
    write(file, TEMPLATE, [checked(a, ctps="listed"), checked(b)])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "today.xlsx")
    calls, emails = book(p / "today.xlsx")
    assert [r["Phone"] for r in calls] == [b["phone"]]
    assert len(emails) == 1 and "Phone" not in emails[0]
    # A conflicting same-day clearance must lose to a stored listing, even in another file.
    write(file, TEMPLATE, [checked(a), checked(b, age=1, tps="listed")])
    command(monkeypatch, "finalize", "--file", file, "--out", p / "repeat.xlsx")
    calls, emails = book(p / "repeat.xlsx")
    assert not calls and len(emails) == 1 and "Phone" not in emails[0]


def test_reviews_are_bound_to_the_original_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = tmp_path
    research(p, 4, True)
    rows = export(p, monkeypatch)
    data = result(p / "review.csv")
    data[0]["review_decision"] = "Conflict"
    data[1]["review_key"] = "changed"
    write(p / "review.csv", DRAFT, data)
    db = connect(settings())
    db.execute("UPDATE business SET name='New operator' WHERE id='ch:ZZ000003'")
    db.close()
    file = p / "checked.csv"
    write(file, TEMPLATE, [checked(r) for r in rows])
    command(monkeypatch, "finalize", "--file", file)
    calls, emails = book(p / "checked-cleared.xlsx")
    assert [r["Phone"] for r in calls] == [rows[3]["phone"]] and not emails
    assert connect_count() == 1
