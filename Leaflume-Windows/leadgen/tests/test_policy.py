import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from leadgen.admin import block
from leadgen.cache import digest
from leadgen.compliance import COMPANY, channels, subscriber, suppressed
from leadgen.config import Settings
from leadgen.db import now
from leadgen.enrich.contacts import emails, phone
from leadgen.models import Obj
from leadgen.sources.tps import import_results


@pytest.mark.parametrize(
    "kind,corp",
    [(k, True) for k in sorted(COMPANY)]
    + [
        ("sole trader", False),
        ("ordinary partnership", False),
        ("unconfirmed", False),
        ("limited partnership", False),
        ("unknown", False),
    ],
)
@pytest.mark.parametrize(
    "email,permitted", [("office@a.test", True), ("jane@a.test", False), ("info@gmail.com", False)]
)
def test_decisions(
    db: sqlite3.Connection, conf: Settings, kind: str, corp: bool, email: str, permitted: bool
) -> None:
    b: Obj = dict(
        id="ch:ZZ000001",
        kind=kind,
        emails=[email],
        mx=[email],
        address="C/O Accountant",
        town="Leeds",
        pc="LS11AA",
        phones=["+441134960001"],
    )
    r = channels(db, b, conf, ["accountant"])
    assert r["email_ok"] == (corp and permitted)
    assert r["email"] == (email if corp and permitted else "")
    assert not r["phone"] and r["phone_status"] == "screen_required"
    assert r["post_ok"] and r["address_kind"] == "agent_likely"
    assert subscriber(b | {"id": "osm:n1"}) == "individual"
    conf.allow_named = True
    assert channels(db, b, conf, [])["email_ok"] == (corp and "gmail" not in email)
    conf.lia_approved = False
    assert channels(db, b, conf, [])["channels"] == ""


def test_scottish() -> None:
    assert subscriber(dict(id="ch:SL000001", kind="limited partnership")) == "corporate"
    assert subscriber(dict(id="ch:LP000001", kind="limited partnership")) == "individual"


def test_role_and_mx(db: sqlite3.Connection, conf: Settings) -> None:
    conf.allow_named = True
    a = ["jane@demo.test", "enquiries@demo.test"]
    b = dict(id="ch:ZZ000001", kind="ltd", emails=a, mx=a)
    assert channels(db, b, conf, [])["email"] == a[1]
    assert not channels(db, b | {"mx": []}, conf, [])["email"]
    assert emails("h..i@example.org a@localhost info@test.example") == ["info@test.example"]
    assert phone("+44 (0)113 496 0001") == phone("0113 496 0001") == "+441134960001"


@pytest.mark.parametrize(
    "age,clear,allowed", [(0, 1, True), (27, 1, True), (28, 1, False), (-1, 1, False), (1, 0, False)]
)
def test_screen(db: sqlite3.Connection, conf: Settings, age: int, clear: int, allowed: bool) -> None:
    p = "+441134960001"
    db.execute(
        "insert into screened values (?,?,?,?,?)",
        (digest(p), str(date.today() - timedelta(days=age)), clear, "test", now()),
    )
    r = channels(db, dict(id="osm:n1", kind="sole trader", phones=[p]), conf, [])
    assert r["call_ok"] == allowed and bool(r["phone"]) == allowed


def test_both_registers(db: sqlite3.Connection, conf: Settings, tmp_path: Path) -> None:
    p = tmp_path / "input.csv"
    b = dict(id="ch:ZZ000003", kind="ltd", phones=["+441134960001"])
    for status in ("clear", "listed", "clear"):
        p.write_text(
            f"phone,screened_at,tps,ctps,provider\n01134960001,{date.today()},clear,{status},fixture\n"
        )
        import_results(db, p)
    assert not channels(db, b, conf, [])["phone"]


@pytest.mark.parametrize(
    "what,val",
    [
        ("email", "OFFICE@demo.co.uk"),
        ("phone", "0113 496 0001"),
        ("domain", "www.demo.co.uk"),
        ("company", "ZZ000001"),
    ],
)
def test_permanent(db: sqlite3.Connection, what: str, val: str) -> None:
    block(db, what, val)
    b = dict(
        id="ch:ZZ000001", emails=["office@demo.co.uk"], phones=["+441134960001"], aliases=["osm:n99"]
    )
    assert suppressed(db, b)
    assert suppressed(db, dict(id="osm:n99"))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM suppress")
