import asyncio
import json
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

from leadgen import admin, cli
from leadgen.config import Issue, Settings
from leadgen.engine import Query, run, save_audit
from leadgen.enrich.audit import owns, page
from leadgen.enrich.match import confidence, normal
from leadgen.enrich.trade import infer, taxonomy
from leadgen.enrich.website_finder import candidates
from leadgen.models import Metrics, Obj
from leadgen.net import Net
from leadgen.output import Options, render
from leadgen.score import score
from leadgen.sources import companies_house_bulk as bulk
from leadgen.sources import osm

F = Path(__file__).resolve().parent.parent / "fixtures"


def test_scoring(conf: Settings) -> None:
    b: Obj = dict(
        site_status="confirmed",
        features=dict(mobile=False, https=False, age=["tables"], ms=3001),
        channels="email",
    )
    r = score(b, conf.weights)
    assert r["score"] == 65 and r["angle"] == "not_mobile"
    assert score({"site_status": "unchecked"}, conf.weights)["score"] == 0
    assert score({"site_status": "no_site"}, conf.weights)["score"] == 40
    assert score(b, dict.fromkeys(conf.weights, 70))["score"] == 100
    assert sum(int(part.split("+")[1]) for part in r["reasons"].split("|")) == 65


def test_names(conf: Settings) -> None:
    assert normal("A B & Sons Services Limited") == "a b"
    assert len(candidates("British Demo Roofing Ltd")) == 12
    a = dict(name="Demo Roofing", pc="LS11AA")
    assert confidence(a, a | {"name": "Demo Roofing Ltd"}) > 0.9
    assert confidence(a, a | {"pc": "AB11AA"}) < 0.9
    assert infer(a | {"s1": "43999"}, taxonomy(conf.trades_file))[0] == "roofing"
    assert owns(a | {"id": "ch:ZZ123456"}, "company ZZ123456")
    assert not owns(a | {"id": "ch:ZZ123456"}, "Demo Roofing, Bristol")
    assert owns(a | {"id": "ch:ZZ123456"}, "Demo Roofing | LS1 1AA")
    assert not owns(a | {"id": "ch:ZZ123456"}, "ZZ1234567")


def test_parse() -> None:
    info = page((F / "home.html").read_bytes(), "https://demo-roof.test/", 4, 0)
    assert info["features"]["cms"] == "WordPress" and info["features"]["schema"]
    assert info["contact"] == "https://demo-roof.test/contact"
    assert info["features"]["year"] == 2018 and info["features"]["mobile"] is False
    assert page(b"<p>Buy this domain</p>", "https://example.test", 0, 0)["parked"]


def seed(db: sqlite3.Connection, conf: Settings) -> None:
    assert bulk.ingest(db, F / "companies.csv")["rows"] == 37
    assert bulk.ingest(db, F / "companies.csv")["cached"]
    assert admin.load_geo(db, conf, F / "geo.csv") == 4
    assert osm.ingest(db, conf, F / "local.osm", "UK")["linked"] == 1
    assert osm.ingest(db, conf, F / "local.osm", "UK")["cached"]


def test_full(db: sqlite3.Connection, conf: Settings) -> None:
    seed(db, conf)

    async def check() -> None:
        n = Net(db, conf, Metrics())
        q = Query(trade="roofing", near="LS1", radius=15, limit=30)
        rows, count = await run(n, q)
        assert len(rows) == 30 and count == 31
        assert all(r["town"] == "Leeds" for r in rows)
        assert rows == sorted(rows, key=lambda r: (-r["score"], r["id"]))
        r = next(r for r in rows if r["id"] == "ch:ZZ000001")
        assert r["aliases"] == ["osm:n90000001"] and not r["email"]
        assert (await run(n, Query(trade="roofing", near="LS")))[1] == 31
        assert (await run(n, Query(trade="roofing", region="South West")))[1] == 1
        assert (await run(n, Query(trade="plumbing", county="West Yorkshire")))[1] == 1
        for key in ("ch:ZZ000001", "osm:n90000002"):
            save_audit(
                n,
                {"id": key, "websites": []},
                {"site_status": "no_site", "mx": ["office@demo-roof.test", "hello@solo.test"]},
            )
        email, _ = await run(n, Query(channel="email"))
        assert len(email) == 1 and email[0]["email"] == "office@demo-roof.test"
        admin.block(db, "domain", "demo-roof.test")
        assert not (await run(n, Query(channel="email")))[0]
        assert not (await run(n, Query(ids=("osm:n90000001",))))[0]
        db.execute("UPDATE business SET created=1")
        db.execute("insert into marks values ('ch:ZZ000002','replied','post','',1)")
        admin.purge(db, conf, 30)
        assert db.execute("select count(*) from business").fetchone()[0] == 1
        assert db.execute("select count(*) from purge_log").fetchone()[0] == 1
        assert not (await run(n, Query(uncontacted=True)))[0]
        await n.client.aclose()

    asyncio.run(check())
    assert db.execute("select count(*) from suppress").fetchone()[0] >= 3


def test_refresh(db: sqlite3.Connection, tmp_path: Path) -> None:
    bulk.ingest(db, F / "companies.csv")
    p = tmp_path / "new.zip"
    with zipfile.ZipFile(p, "w") as archive:
        archive.writestr(
            "update.csv",
            "\n".join((F / "companies.csv").read_text().splitlines()[:3]).replace(
                "Demo Roof 01", "New Roofing"
            ),
        )
    assert bulk.ingest(db, p, complete=True)["changed"] == 1
    assert db.execute("select count(*) from business where status='active'").fetchone()[0] == 2
    assert db.execute("select count(*) from names where names match 'New'").fetchone()[0] == 1
    assert db.execute("select count(*) from names where names match 'Demo'").fetchone()[0] == 35


def test_formats() -> None:
    row = {"id": "ch:ZZ000001", "name": "=2+2"}
    assert render([row], "ids", ["id"]) == row["id"]
    assert json.loads(render([row], "jsonl", ["name"]))["name"] == row["name"]
    assert "id\tname" in render([row], "tsv", ["id", "name"])
    assert "'=2+2" in render([row], "csv", ["name"])
    with pytest.raises(Issue):
        Options(fields="payload").validate()


def test_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def call(*argv: str, code: int = 0) -> str:
        monkeypatch.setattr(sys, "argv", ["leads", *argv])
        if code:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == code
        else:
            cli.main()
        out = capsys.readouterr().out
        if not code:
            assert out.count("# ") == 1 and out.splitlines()[-1].startswith("# ")
        return out

    call("doctor", "--dry-run")
    assert not (tmp_path / ".leads").exists()
    call("ingest", "ch-bulk", "--file", str(F / "companies.csv"))
    call("ingest", "geo", "--file", str(F / "geo.csv"))
    rows = call("find", "--trade", "roofing", "--near", "LS1", "--radius", "15", "--limit", "30")
    assert len(rows.splitlines()) == 31 and len(rows.encode()) < 6000
    assert len(call("brief", "ch:ZZ000001").splitlines()) <= 5
    assert "ERR" in call("find", "--limit", "201", code=2)
    assert "ERR" in call("show", "ch:UNKNOWN", code=2)
    call("mark", "ch:ZZ000001", "contacted", "--channel", "email", code=2)
    call("suppress", "--company", "ZZ000001")
    p = tmp_path / "out.csv"
    call("export", "--out", str(p), "--format", "csv")
    assert "ZZ000001" not in p.read_text()
    assert "ZZ000001" not in call("brief", "ch:ZZ000001", code=2)
    call("mark", "ch:ZZ000002", "won", "--channel", "post")
    assert "won" in call("show", "ch:ZZ000002")
    call("stats")
    call("purge", "--older-than", "365d")
