"""Priority is determined by score alone and never limits the export."""

import csv
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from conftest import seed_web_reviews

from leadgen import cli
from leadgen.admin import block
from leadgen.cache import digest
from leadgen.config import settings
from leadgen.db import UPSERT, connect, indexes, now, source, tx
from leadgen.sources import companies_house_api as ch


def prepare(home: Path, n: int = 500) -> None:
    (home / "config.toml").write_text("lia_approved = true\n")
    s = settings()
    db = connect(s)
    src = source(db, "ch-bulk", "fixture:synthetic", "fake")
    stamp = now()
    with tx(db):
        for i in range(1, n + 6):
            key = f"ch:ZZ{i:06d}"
            name = f"Example Roofing {i:04d}"
            addr = "" if i == n + 1 else f"Unit {i} Sample Yard"
            kind = "private limited company"
            status = "dissolved" if i == n + 2 else "active"
            accounts = "dormant" if i == n + 3 else "micro entity"
            if i == n + 4:
                name = "Wickes Example"
            db.execute(
                UPSERT,
                (
                    key,
                    name,
                    kind,
                    status,
                    "LS11AA",
                    "LS1",
                    "LEEDS",
                    "WEST YORKSHIRE",
                    addr,
                    "2018-01-10",
                    accounts,
                    "43910",
                    "",
                    "",
                    "",
                    src,
                    stamp,
                ),
            )
            mail = f"office@roof-{i}.test"
            state = "no_site" if i % 7 == 0 else "social_only"
            number = f"+44113496{i:04d}"
            data: dict[str, Any] = {
                "site_status": state,
                "independent_site_checked": True,
                "phones": [number] if i != n + 1 else [],
                "mx_at": stamp,
            }
            db.execute(
                "INSERT INTO screened VALUES (?,?,?,?,?)",
                (digest(number), str(date.today()), 1, "fixture:screened", stamp),
            )
            if i != n + 1 and i % 2:
                data.update(emails=[mail], mx=[mail])
            db.execute(
                "INSERT INTO findings VALUES(?,?,?,?)", (key, json.dumps(data), stamp + 86400, stamp)
            )
    indexes(db)
    seed_web_reviews(db)
    block(db, "company", f"ZZ{n + 5:06d}")
    db.close()


def result(p: Path) -> list[dict[str, str]]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def invoke(monkeypatch: pytest.MonkeyPatch, dest: Path, *args: str) -> None:
    monkeypatch.setattr(
        sys, "argv", ["leads", "ranked", "--trade", "roofing", "--out", str(dest), *args]
    )
    cli.main()


@pytest.mark.parametrize(
    "count,cutoff", [(500, 50), (500, 51), (500, 45), (500, 10), (1100, 50), (41, 0), (9, 100)]
)
def test_keep_all(
    count: int,
    cutoff: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    prepare(tmp_path, count)
    p = tmp_path / "local.csv"
    copy = tmp_path / "local-review.csv"
    extra = [] if cutoff == 50 else ["--high-score", str(cutoff)]
    invoke(monkeypatch, p, *extra)
    msgs = capsys.readouterr().out
    assert msgs.count("# ") == 1 and f"# {count} shown / {count} matched" in msgs
    assert "office@" not in msgs
    full, review = result(p), result(copy)
    assert len(full) == len(review) == count
    assert {r["id"] for r in full} == {f"ch:ZZ{i:06d}" for i in range(1, count + 1)}
    assert [r["id"] for r in full] == [r["id"] for r in review]
    assert full == sorted(full, key=lambda r: (-int(r["score"]), r["id"]))
    for rank, (r, v) in enumerate(zip(full, review, strict=True), 1):
        assert v["rank"] == r["rank"] == str(rank)
        assert v["priority"] == r["priority"] == ("High" if int(r["score"]) >= cutoff else "Standard")
        assert "phone" in r["channels"] and r["phone"] and r["phone_status"] == "clear"
        assert r["list"] == "Phone" and r["team_status"] == "unknown"
        assert not v["review_decision"]
    assert not ({"phone", "email", "address", "sources", "officers"} & review[0].keys())
    assert "Sample Yard" not in copy.read_text() and "office@" not in copy.read_text()
    assert "office@" in p.read_text() and "+441134960001" in p.read_text()
    assert result(tmp_path / "local-email-only.csv") == []
    assert full[0]["id"] == "ch:ZZ000007"
    high = sum(r["priority"] == "High" for r in full)
    expected = sum((50 if i % 7 == 0 else 45) >= cutoff for i in range(1, count + 1))
    assert high == expected and f"/ {high} high / {count - high} standard" in msgs
    if count == 500:
        print(f"score >= {cutoff}: {count} rows, {high} high, {count - high} standard")


def test_ranked_refresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prepare(tmp_path)
    (tmp_path / "config.toml").write_text("online=true\nlia_approved=true\n")
    (tmp_path / ".env").write_text(
        "CH_API_KEY=fixture-only\nLEADS_CONTACT_URL=https://test.test/policy\n"
    )
    sync = AsyncMock(return_value={"changed": 0})
    monkeypatch.setattr(ch, "sync", sync)
    p = tmp_path / "filtered.csv"
    invoke(monkeypatch, p, "--refresh", "--channel", "email", "--high-score", "50")
    sync.assert_awaited_once()
    rows = result(p)
    assert len(rows) == 250 and sum(r["priority"] == "High" for r in rows) == 36
    assert all(r["email"] and "email" in r["channels"] for r in rows)


def test_no_bypass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = tmp_path / "private.csv"
    invoke(monkeypatch, p, "--dry-run")
    assert not list(tmp_path.iterdir())
    for args in [
        [],
        ["--fields", "email"],
        ["--limit", "30"],
        ["--high-score", "-1"],
        ["--high-score", "101"],
        ["--top", "15"],
        ["--site", "broken"],
        ["--channel", "post"],
    ]:
        with pytest.raises(SystemExit) as exc:
            invoke(monkeypatch, p, *args)
        assert exc.value.code == 2
    assert not p.exists()
    prepare(tmp_path)
    db = connect(settings())
    db.execute("delete from screened")
    db.close()
    invoke(monkeypatch, p, "--channel", "phone")
    assert result(p) == []


def test_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(tmp_path, 500)
    db = connect(settings())
    # Keep a mix of dual-channel firms, email only, screened phones, post only,
    # missing numbers, lapsed checks and an explicit negative screening response.
    with tx(db):
        for i in range(1, 501):
            if i % 5 == 0:
                db.execute("DELETE FROM screened WHERE token=?", (digest(f"+44113496{i:04d}"),))
        db.execute(
            "UPDATE screened SET screened=? WHERE token=?",
            (str(date.today() - timedelta(days=28)), digest("+441134960001")),
        )
        db.execute("UPDATE screened SET clear=0 WHERE token=?", (digest("+441134960002"),))
        db.execute("UPDATE findings SET payload=json_remove(payload,'$.phones') WHERE id='ch:ZZ000003'")
        seed_web_reviews(db)
    db.close()
    dest = tmp_path / "leeds.csv"
    invoke(monkeypatch, dest)
    phone = result(dest)
    other = result(tmp_path / "leeds-email-only.csv")
    rev = result(tmp_path / "leeds-review.csv")
    assert (len(phone), len(other), len(rev)) == (397, 52, 449)
    assert all(r["phone"] and r["call_ok"] == "True" and r["list"] == "Phone" for r in phone)
    assert any(r["email"] for r in phone)
    assert all("phone" not in r and r["email"] and r["list"] == "Email only" for r in other)
    assert not {r["id"] for r in phone} & {r["id"] for r in other}
    assert {r["id"] for r in phone + other} == {r["id"] for r in rev}
    for rows in (phone, other):
        assert [int(r["rank"]) for r in rows] == list(range(1, len(rows) + 1))
        assert rows == sorted(rows, key=lambda r: (-int(r["score"]), r["id"]))
    assert "101 need screening" in capsys.readouterr().out
    assert "+441134960001" not in dest.read_text()
    assert "+441134960002" not in dest.read_text()
    assert not any(r["id"] == "ch:ZZ000002" for r in rev)
    assert all("phone" not in r and "email" not in r and "address" not in r for r in rev)


def test_site_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prepare(tmp_path, 13)
    db = connect(settings())
    for i, state in enumerate(
        [
            "confirmed",
            "broken",
            "expired_ssl",
            "unconfirmed",
            "restricted",
            "unchecked",
            "parked",
            "retired",
            "social_only",
        ],
        1,
    ):
        payload = {"site_status": state, "phones": [f"+44113496{i:04d}"]}
        db.execute("UPDATE findings SET payload=? WHERE id=?", (json.dumps(payload), f"ch:ZZ{i:06d}"))
    db.execute("UPDATE findings SET expires=1 WHERE id='ch:ZZ000010'")
    db.execute(
        "UPDATE findings SET payload=json_set(payload,'$.website','https://roof.test') WHERE id='ch:ZZ000011'"
    )
    db.close()
    p = tmp_path / "local.csv"
    invoke(monkeypatch, p)
    assert {r["id"] for r in result(p)} == {"ch:ZZ000012", "ch:ZZ000013"}
    invoke(monkeypatch, p, "--site", "no_site")
    assert not result(p)


def test_team_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prepare(tmp_path, 12)
    doc = tmp_path / "teams.csv"
    doc.write_text(
        "id,employees,as_of,source\n"
        + "".join(
            f"ch:ZZ{i:06d},{n},2025-12-31,fixture:team\n"
            for i, n in enumerate([11, 2, 4, 10, 1, 3, 20, 21, 100, 0], 1)
        )
    )
    monkeypatch.setattr(sys, "argv", ["leads", "ingest", "team", "--file", str(doc)])
    cli.main()
    p = tmp_path / "mixed.csv"
    invoke(monkeypatch, p)
    rows = result(p)
    # 20 has a stronger opportunity. The other firms tie, so 1 then 2 then 3 etc.
    assert [r["employees"] for r in rows] == ["20", "1", "2", "3", "4", "10", "11", "0", "", ""]
    assert [r["score"] for r in rows] == ["50"] + ["45"] * 9
    assert len({r["reasons"] for r in rows[1:]}) == 1
    assert {r["priority"] for r in rows[1:]} == {"Standard"}
    assert {r["team_status"] for r in rows} == {"known", "0 reported", "unknown"}
    assert result(tmp_path / "mixed-email-only.csv") == []
    assert all(r["employees_basis"] == "reported" for r in rows if r["employees"])
    (tmp_path / "config.toml").write_text("lia_approved=true\nmax_employees=10\n")
    invoke(monkeypatch, p)
    assert len(result(p)) == 8
