"""Regression scenarios using the CLI, real SQLite and private, fictional workbook pairs."""

from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile

import pytest
from conftest import seed_web_reviews
from test_finalize import book, checked
from test_prospects import command, confirm, research, write
from test_ranked import result
from test_workbooks import initial, inspect

from leadgen.config import settings
from leadgen.db import connect
from leadgen.history import ACTIONS
from leadgen.prospects import TEMPLATE
from leadgen.workbooks import OUTPUTS


def clear(p: Path, mp: pytest.MonkeyPatch) -> None:
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    rows = result(p / "Screening.csv")
    write(p / "clear.csv", TEMPLATE, [checked(r, age=2) for r in rows])
    command(mp, "workbooks", "--file", p / "clear.csv")


@pytest.mark.parametrize("legacy", [False, True])
def test_late_correction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 4)
    clear(p, mp)
    assert inspect(p) == ([], [1, 2, 4], [3])
    db = connect(settings())
    if legacy:
        db.execute("DELETE FROM review_lines")
        db.execute("DELETE FROM meta WHERE k='line_index_v1'")
    db.execute(
        "UPDATE workbook_reviews SET decision=json_set(decision,'$.reviewed_at_utc','2001-01-01T00:00:00+00:00')"
    )
    db.close()
    rows = result(p / "clear.csv")
    write(
        p / "late.csv",
        TEMPLATE,
        [
            checked(rows[0], "listed"),
            checked(rows[1], ctps="listed") | {"phone": "1134960002"},
            checked(rows[2], ctps="unknown"),
            checked({"phone": "01134969999"}, ctps="listed"),
        ],
    )
    command(mp, "workbooks", "--file", p / "late.csv")
    assert inspect(p) == ([], [], [])
    assert result(p / "Do-Not-Interact.csv") == [{"business_name": "Example Roofing 0002"}]
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM listed_numbers").fetchone()[0] == 2
    assert (
        db.execute(
            "SELECT count(*) FROM findings WHERE id in ('ch:ZZ000001','ch:ZZ000002') AND json_extract(payload,'$.phones') IS NOT NULL"
        ).fetchone()[0]
        == 0
    )
    db.close()
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([4], [], [1, 3])
    command(mp, "workbooks", "--file", p / "clear.csv")
    assert inspect(p) == ([4], [], [1, 3])
    for path in [p / k for k in OUTPUTS]:
        if path.suffix == ".xlsx":
            with ZipFile(path) as z:
                content = b" ".join(z.read(k) for k in z.namelist())
        else:
            content = path.read_bytes()
        assert b"1134960001" not in content and b"1134960002" not in content


def test_delayed_positive_requires_fresh_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 2)
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    rows = result(p / "Screening.csv")
    db = connect(settings())
    db.execute(
        "UPDATE workbook_reviews SET decision=json_set(decision,'$.reviewed_at_utc','2001-01-01T00:00:00+00:00')"
    )
    db.close()
    write(p / "return.csv", TEMPLATE, [checked(rows[0]), checked(rows[1], ctps="listed", age=29)])
    command(mp, "workbooks", "--file", p / "return.csv")
    assert inspect(p) == ([], [], [])
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([2], [1], [])
    assert not result(p / "Do-Not-Interact.csv")


def test_shared_destinations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    research(p, 7, True)
    db = connect(settings())
    db.execute("""UPDATE findings SET payload=json_set(payload,'$.phones[0]','+441134960001')
        WHERE id IN ('ch:ZZ000002','ch:ZZ000003','ch:ZZ000007')""")
    db.execute("""UPDATE findings SET payload=json_set(payload,'$.phones[0]','+441134960004','$.phones[1]','+441134960006')
        WHERE id='ch:ZZ000006'""")
    seed_web_reviews(db)
    db.close()
    command(mp, "prospects", "--out", p / "review.csv")
    confirm(p / "review.csv")
    clear(p, mp)
    assert inspect(p) == ([], [7, 4, 5, 6], [1, 3])
    lines = [r["phone"] for r in result(p / "Verified-Phone.csv")]
    assert len(set(lines)) == 4 and lines[0] == "01134960001" and lines[-1] == "01134960006"
    collision = result(p / "Shared-contacts.csv")
    assert len(collision) == 4 and [r["id"] for r in collision if r["route"] == "Held"] == [
        "ch:ZZ000002"
    ]
    assert not result(p / "Do-Not-Interact.csv")
    command(mp, "mark", "ch:ZZ000007", "contacted", "--channel", "phone")
    assert inspect(p) == ([], [4, 5, 6], [1, 3])
    command(mp, "workbooks", "--file", p / "clear.csv")
    assert inspect(p) == ([], [4, 5, 6], [1, 3])


def test_contact_log_followups_and_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 4)
    clear(p, mp)
    entries = result(p / "Contact-updates.csv")
    assert len(entries) == 4
    for r in entries:
        if r["id"].endswith("1"):
            r.update(outcome="no answer", follow_up=str(date.today()), note="Follow up as agreed")
        if r["id"].endswith("2"):
            r.update(outcome="contacted")
        if r["id"].endswith("3"):
            r.update(outcome="sent", follow_up=str(date.today()))
        if r["id"].endswith("4"):
            r.update(outcome="callback", follow_up=str(date.today() + timedelta(days=3)))
    write(p / "outcomes.csv", ACTIONS, entries)
    for _ in range(2):
        command(mp, "workbooks", "--contacts", p / "outcomes.csv")
        assert inspect(p) == ([], [1], [3])
        assert len(result(p / "Contact-History.csv")) == 4
        calls, mail = book(p / "Verified.xlsx")
        for row in calls + mail:
            assert row["Last activity (UTC)"][:4].isdigit() and row["Last activity (UTC)"].endswith("Z")
            assert row["Last activity (UTC)"] in row["Recent contact history"]
            assert row["Logged events"] == "1" and row["Contact queue"] == "Follow-up due"
            assert row["Follow-up date"] == str(date.today()) and row["Recent contact history"]
        assert calls[0]["Last outcome"] == "no_answer" and mail[0]["Last outcome"] == "sent"
    command(mp, "mark", "ch:ZZ000001", "contacted", "--channel", "phone")
    command(mp, "mark", "ch:ZZ000003", "replied", "--channel", "email")
    command(mp, "mark", "ch:ZZ000003", "won", "--channel", "email")
    assert inspect(p) == ([], [], [])
    assert len(result(p / "Contact-History.csv")) == 7
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([], [], [])
    db = connect(settings())
    db.execute("UPDATE contact_events SET due=? WHERE id='ch:ZZ000004'", (str(date.today()),))
    db.close()
    command(mp, "workbooks")
    assert inspect(p) == ([], [4], [])
    write(p / "listed.csv", TEMPLATE, [checked(result(p / "clear.csv")[-1], ctps="listed")])
    command(mp, "workbooks", "--file", p / "listed.csv")
    assert inspect(p) == ([], [], [])
    assert len(result(p / "Do-Not-Interact.csv")) == 1
    assert "113496" not in (p / "Contact-History.csv").read_text()


@pytest.mark.parametrize("fault", ["phone_note", "wrong_id", "bad_date", "duplicate", "closed"])
def test_bad_updates_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 3)
    clear(p, mp)
    old = {name: (p / name).read_bytes() for name in OUTPUTS}
    rows = result(p / "Contact-updates.csv")
    rows[0]["outcome"] = "contacted"
    rows[1]["outcome"] = "contacted"
    if fault == "phone_note":
        rows[1]["note"] = "Call 01134960002"
    elif fault == "wrong_id":
        rows[1]["id"] = "ch:ZZ000003"
    elif fault == "bad_date":
        rows[1]["follow_up"] = "tomorrow"
    elif fault == "duplicate":
        rows.append(rows[0] | {"outcome": "lost"})
    else:
        rows[1].update(outcome="lost", follow_up=str(date.today()))
    write(p / "input.csv", ACTIONS, rows)
    with pytest.raises(SystemExit):
        command(mp, "workbooks", "--contacts", p / "input.csv")
    assert old == {name: (p / name).read_bytes() for name in OUTPUTS}
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM contact_events").fetchone()[0] == 0
    db.close()


def test_next_and_ranked_do_not_recycle_a_shared_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    p, mp = tmp_path, monkeypatch
    research(p, 4, True)
    db = connect(settings())
    db.execute(
        """UPDATE findings SET payload=json_set(payload,'$.phones[0]','+441134960002') WHERE id='ch:ZZ000004'"""
    )
    seed_web_reviews(db)
    db.close()
    command(mp, "prospects", "--out", p / "review.csv")
    confirm(p / "review.csv")
    clear(p, mp)
    for i in [0, 1]:
        if i:
            command(mp, "mark", "ch:ZZ000002", "no_answer", "--channel", "phone")
        for mode in ("next", "ranked"):
            output = p / f"{mode}{i}.csv"
            command(
                mp,
                mode,
                "--channel",
                "phone",
                "--out",
                output,
                *(["--format", "csv"] if mode == "next" else []),
            )
            entries = result(output)
            assert len(entries) == 3 - i
            assert len({r["phone"] for r in entries}) == len(entries)
            assert all(not r["id"].endswith("4") for r in entries)


def test_email_followup_on_dual_business(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 2)
    clear(p, mp)
    command(mp, "mark", "ch:ZZ000001", "sent", "--channel", "email", "--follow-up", str(date.today()))
    assert inspect(p) == ([], [2], [1])
    assert result(p / "Verified-Email-only.csv")[0]["queue"] == "Follow-up due"
    command(mp, "mark", "ch:ZZ000001", "replied", "--channel", "email")
    assert inspect(p) == ([], [2], [])
    db = connect(settings())
    assert db.execute("SELECT count(*) FROM contact_events").fetchone()[0] == 2
    db.close()


def test_v112_marks_and_shared_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 4)
    clear(p, mp)
    db = connect(settings())
    db.execute("DELETE FROM meta WHERE k in ('history_migrated','line_index_v1')")
    db.execute("DELETE FROM review_lines")
    db.execute("INSERT INTO marks VALUES('ch:ZZ000002','contacted','phone','sample',1711111111)")
    db.execute("INSERT INTO marks VALUES('ch:ZZ000003','replied','email','sample',1711111112)")
    db.close()
    for _ in range(2):
        command(mp, "workbooks")
        assert inspect(p) == ([], [1, 4], [])
        assert len(result(p / "Contact-History.csv")) == 2


def test_phone_withdrawn_while_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p, mp = tmp_path, monkeypatch
    initial(p, mp, 2)
    clear(p, mp)
    db = connect(settings())
    db.execute("DELETE FROM workbook_reviews")
    db.close()
    write(p / "corrected.csv", TEMPLATE, [checked(r, ctps="listed") for r in result(p / "clear.csv")])
    command(mp, "workbooks", "--file", p / "corrected.csv")
    assert inspect(p) == ([], [], [])
    command(mp, "workbooks", "--reviewed", p / "review.csv")
    assert inspect(p) == ([], [], [1])
    assert len(result(p / "Do-Not-Interact.csv")) == 1
