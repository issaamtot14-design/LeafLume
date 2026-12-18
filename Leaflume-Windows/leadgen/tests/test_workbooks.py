"""Exercise a real pair of Excel files across successive synthetic screening returns."""

from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from conftest import seed_web_reviews
from test_finalize import book, checked
from test_prospects import command, confirm, research, write
from test_ranked import result

from leadgen.admin import block
from leadgen.cache import digest
from leadgen.config import settings
from leadgen.db import connect
from leadgen.prospects import DRAFT, TEMPLATE
from leadgen.workbooks import OUTPUTS

type Rows = list[dict[str, str]]


def initial(p: Path, mp: pytest.MonkeyPatch, n: int = 8, approved: bool = True) -> Rows:
    research(p, n, approved)
    db = connect(settings())
    db.execute("UPDATE findings SET payload=json_remove(payload,'$.phones') WHERE id='ch:ZZ000003'")
    seed_web_reviews(db)
    db.close()
    command(mp, "prospects", "--out", p / "review.csv")
    return confirm(p / "review.csv")


def ids(rows: Rows, key: str = "id") -> list[int]:
    return [int(r[key][-5:]) for r in rows]


def inspect(p: Path) -> tuple[list[int], list[int], list[int]]:
    assert set(f.name for f in p.glob("*.xlsx")) == {"Researched.xlsx", "Verified.xlsx"}
    assert all((p / f).is_file() for f in OUTPUTS)
    a, b, c = [
        result(p / k) for k in ("Researched.csv", "Verified-Phone.csv", "Verified-Email-only.csv")
    ]
    with ZipFile(p / "Researched.xlsx") as z:
        assert len(ET.fromstring(z.read("xl/workbook.xml")).findall(".//{*}sheet")) == 1
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows = sheet.findall(".//{*}sheetData/{*}row")
        assert "DO NOT CALL" in "".join(rows[1].itertext())
        cells = [["".join(col.itertext()) for col in r.findall("{*}c")] for r in rows[3:]]
        assert [r[cells[0].index("Business ID")] for r in cells[1:]] == [r["id"] for r in a]
        assert [r[cells[0].index("Phone")] for r in cells[1:]] == [r["phone"] for r in a]
    phone, mail = book(p / "Verified.xlsx")
    assert ids(b) == ids(phone, "Business ID")
    assert ids(c) == ids(mail, "Business ID")
    assert all("phone" not in r and r["email_ok"] == "True" for r in c)
    assert all(r["call_ok"] == "True" and r["tps"] == r["ctps"] == "clear" for r in b)
    assert all(r["call_ok"] == "False" and r["phone"] and "email" not in r for r in a)
    assert len({r["id"] for r in a + b + c}) == len(a + b + c)
    for group in (a, b, c):
        assert [int(r["rank"]) for r in group] == list(range(1, len(group) + 1))
    return ids(a), ids(b), ids(c)


def test_partial_then_full_then_repeat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    initial(p, monkeypatch)
    command(monkeypatch, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([7, 1, 2, 4, 5, 6, 8], [], [3])
    rows = {int(r["phone"][-4:]): r for r in result(p / "Screening.csv")}
    file = p / "return.csv"
    write(
        file,
        TEMPLATE,
        [
            checked(rows[2]),
            checked(rows[1], "listed"),
            checked(rows[4], ctps="listed"),
            checked(rows[7]),
            rows[5],
        ],
    )
    source = file.read_bytes()
    command(monkeypatch, "workbooks", "--file", file)
    assert inspect(p) == ([5, 6, 8], [7, 2], [1, 3])
    assert result(p / "Screening.csv") == [rows[i] for i in (5, 6, 8)]
    assert result(p / "Do-Not-Interact.csv") == [{"business_name": "Example Roofing 0004"}]
    assert file.read_bytes() == source
    command(monkeypatch, "finalize", "--file", file)
    assert inspect(p) == ([5, 6, 8], [7, 2], [1, 3])
    # A later file can contain old blank template rows. Previous checked records still belong in Verified.
    write(file, TEMPLATE, [rows[2], checked(rows[6]), checked(rows[5]), checked(rows[8]), rows[7]])
    command(monkeypatch, "ingest", "tps", "--file", file)
    assert inspect(p) == ([], [7, 2, 5, 6, 8], [1, 3])
    assert not result(p / "Screening.csv")
    write(file, TEMPLATE, [checked(rows[7], ctps="listed")])
    command(monkeypatch, "finalize", "--file", file)
    assert inspect(p) == ([], [2, 5, 6, 8], [7, 1, 3])
    with ZipFile(p / "Verified.xlsx") as z:
        assert all(b"1134960007" not in z.read(k) for k in z.namelist())
    command(monkeypatch, "workbooks")
    assert inspect(p) == ([], [2, 5, 6, 8], [7, 1, 3])


def test_unknown_incomplete_and_stale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    initial(p, monkeypatch, 5)
    command(monkeypatch, "prospects", "--reviewed", p / "review.csv")
    a, b, c, d = result(p / "Screening.csv")
    file = p / "checked.csv"
    write(
        file,
        TEMPLATE,
        [
            checked(a, "unknown", age=1),
            checked(b, ctps=""),
            checked(c, age=28),
            checked(d),
            checked({"phone": "01134969999"}),
        ],
    )
    command(monkeypatch, "workbooks", "--file", file)
    assert inspect(p) == ([1, 2, 4], [5], [3])
    assert result(p / "Screening.csv") == [a, b, c]
    assert not result(p / "Do-Not-Interact.csv")
    write(file, TEMPLATE, [checked(a), checked(b), checked(c)])
    command(monkeypatch, "workbooks", "--file", file)
    assert inspect(p) == ([], [1, 2, 4, 5], [3])
    db = connect(settings())
    db.execute(
        "UPDATE screened SET screened=? WHERE token=?",
        (str(date.today() - timedelta(days=28)), digest("+441134960002")),
    )
    block(db, "company", "ZZ000004")
    db.close()
    command(monkeypatch, "workbooks")
    assert inspect(p) == ([2], [1, 5], [3])
    assert result(p / "Screening.csv") == [b]


def test_batches_add_withdraw_and_expire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    rows = initial(p, monkeypatch, 6)
    live = p / "current"
    write(p / "a.csv", DRAFT, rows[:3])
    write(p / "b.csv", DRAFT, rows[3:])
    command(monkeypatch, "workbooks", "--reviewed", p / "a.csv", "--folder", live, "--high-score", 40)
    assert inspect(live) == ([1, 2], [], [3])
    write(p / "checked.csv", TEMPLATE, [checked(result(live / "Screening.csv")[0])])
    command(monkeypatch, "workbooks", "--file", p / "checked.csv")
    assert inspect(live) == ([2], [1], [3])
    for _ in range(2):
        command(monkeypatch, "workbooks", "--reviewed", p / "b.csv")
        assert inspect(live) == ([2, 4, 5, 6], [1], [3])
        assert all(r["priority"] == "High" for r in result(live / "Researched.csv"))
    rows[0]["review_decision"] = "Conflict"
    write(p / "a.csv", DRAFT, rows[:3])
    command(monkeypatch, "workbooks", "--reviewed", p / "a.csv")
    assert inspect(live) == ([2, 4, 5, 6], [], [3])
    db = connect(settings())
    db.execute(
        "UPDATE workbook_reviews SET decision=json_set(decision,'$.reviewed_at_utc','2001-01-01T00:00:00+00:00') WHERE id='ch:ZZ000003'"
    )
    db.execute("UPDATE business SET name='Different trader' WHERE id='ch:ZZ000005'")
    db.close()
    command(monkeypatch, "workbooks")
    assert inspect(live) == ([2, 4, 6], [], [])


def test_no_approval_gates_and_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    command(monkeypatch, "workbooks", "--reviewed", p / "not-real.csv", "--dry-run")
    assert not list(p.iterdir())
    initial(p, monkeypatch, 4, False)
    command(monkeypatch, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([1, 2, 4], [], [])
    write(p / "checks.csv", TEMPLATE, [checked(r) for r in result(p / "Screening.csv")])
    with pytest.raises(SystemExit):
        command(monkeypatch, "workbooks", "--file", p / "checks.csv")
    assert inspect(p) == ([1, 2, 4], [], [])
    (p / "config.toml").write_text("lia_approved=true\n")
    command(monkeypatch, "workbooks", "--file", p / "checks.csv")
    assert inspect(p) == ([], [1, 2, 4], [])
    # No email-only contact was exposed at research time. Confirm it separately.
    command(monkeypatch, "prospects", "--out", p / "more.csv")
    confirm(p / "more.csv")
    command(monkeypatch, "workbooks", "--reviewed", p / "more.csv")
    assert inspect(p) == ([], [1, 2, 4], [3])


@pytest.mark.parametrize("case", ["edited", "open", "corrupt", "install", "same_path"])
def test_failed_updates_preserve_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    import os

    p = tmp_path
    initial(p, monkeypatch, 4)
    command(monkeypatch, "workbooks", "--reviewed", p / "review.csv")
    a, b, c = result(p / "Screening.csv")
    file = p / "checked.csv"
    write(
        file,
        TEMPLATE,
        [checked(a), checked(b, "listed"), checked(c, "invalid" if case == "corrupt" else "clear")],
    )
    if case == "edited":
        (p / "Verified.xlsx").write_bytes(b"Private changes")
    if case == "open":
        (p / "~$Verified.xlsx").write_bytes(b"locked")
    if case == "same_path":
        file = p / "Screening.csv"
    if case == "install":
        real = os.replace

        def fail_once(src: Path, dst: Path) -> None:
            if Path(dst) == p / "Verified.xlsx" and Path(src).parent.name != "prior":
                raise PermissionError("Excel has the file open")
            real(src, dst)

        monkeypatch.setattr(os, "replace", fail_once)
    previous = {k: (p / k).read_bytes() for k in OUTPUTS}
    with pytest.raises(SystemExit):
        command(monkeypatch, "workbooks", "--file", file)
    assert all((p / k).read_bytes() == v for k, v in previous.items())
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM screened").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM do_not_interact").fetchone()[0] == 0
    db.close()


def test_number_and_email_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path
    initial(p, monkeypatch, 8)
    db = connect(settings())
    # Extend one firm with an alternate line. Exclude a named address, missing MX and a private subscriber.
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.phones[1]','+441134960099') WHERE id='ch:ZZ000002'"
    )
    db.execute(
        "UPDATE findings SET payload=json_remove(payload,'$.phones') WHERE id IN ('ch:ZZ000005','ch:ZZ000007')"
    )
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.emails[0]','owner.jane@sample.test','$.mx[0]','owner.jane@sample.test') WHERE id='ch:ZZ000005'"
    )
    db.execute("UPDATE findings SET payload=json_remove(payload,'$.mx') WHERE id='ch:ZZ000007'")
    db.execute("UPDATE business SET kind='sole trader' WHERE id='ch:ZZ000003'")
    seed_web_reviews(db)
    db.close()
    command(monkeypatch, "prospects", "--out", p / "review2.csv")
    confirm(p / "review2.csv")
    command(monkeypatch, "workbooks", "--reviewed", p / "review2.csv")
    assert inspect(p) == ([1, 2, 4, 6, 8], [], [])
    nums = result(p / "Screening.csv")
    assert len(nums) == 6
    write(p / "first.csv", TEMPLATE, [checked(r) for r in nums if r["phone"].endswith("99")])
    command(monkeypatch, "workbooks", "--file", p / "first.csv")
    assert inspect(p) == ([1, 4, 6, 8], [2], [])
    assert len(result(p / "Screening.csv")) == 4
    assert result(p / "Verified-Phone.csv")[0]["phone"] == "01134960099"
    write(p / "last.csv", TEMPLATE, [checked({"phone": "01134960002"}, ctps="listed")])
    command(monkeypatch, "workbooks", "--file", p / "last.csv")
    assert inspect(p) == ([1, 4, 6, 8], [], [])
    assert len(result(p / "Do-Not-Interact.csv")) == 1
