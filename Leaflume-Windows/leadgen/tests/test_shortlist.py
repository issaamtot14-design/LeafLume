"""A whole shortlist using reserved test names, no external I/O."""

import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import seed_web_reviews
from pydantic import SecretStr

from leadgen import admin
from leadgen.config import Settings
from leadgen.engine import Query, run
from leadgen.enrich import website_finder as wf
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.output import render
from leadgen.sources import companies_house_api as ch
from leadgen.sources import companies_house_bulk as bulk
from leadgen.sources import osm

F = Path(__file__).resolve().parent.parent / "fixtures"


def seed(db: sqlite3.Connection, conf: Settings, folder: Path) -> None:
    bulk.ingest(db, F / "companies.csv")
    admin.load_geo(db, conf, F / "geo.csv")
    sample = folder / "roofers.osm"
    nodes = []
    for i in range(1, 31):
        pc = "LS1 1AA" if i % 2 else "LS6 1AB"
        nodes.append(
            f'<node id="{i}" lat="53.80" lon="-1.55" version="1"><tag k="name" v="Demo Roof {i:02} Ltd"/><tag k="craft" v="roofer"/><tag k="addr:postcode" v="{pc}"/><tag k="email" v="office@demo{i}.test"/></node>'
        )
    sample.write_text('<osm version="0.6">' + "".join(nodes) + "</osm>")
    assert osm.ingest(db, conf, sample, "UK")["linked"] == 30


async def fake_dns(net: Net, domain: str, q: str) -> list[str]:
    net.m.calls["dns"] = net.m.calls.get("dns", 0) + 1
    return ["10 mx.test."] if q == "MX" else []


def test_shortlist(
    db: sqlite3.Connection, conf: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(db, conf, tmp_path)
    conf.contact_url = "https://operator.test/policy"
    conf.ch_key = SecretStr("fixture-only")
    conf.online = True
    monkeypatch.setattr(wf, "dns_lookup", fake_dns)
    monkeypatch.setattr(ch, "sync", AsyncMock(return_value={"changed": 0}))

    async def simulate() -> None:
        n = Net(db, conf, Metrics())
        q = Query(
            trade="roofing",
            near="LS1",
            radius=15,
            channel="email",
            site="no_site",
            online=True,
            limit=30,
        )
        try:
            rows, matched = await run(n, q)
            assert len(rows) == matched == 30
            assert all("no_site+" not in r["reasons"] for r in rows)
            seed_web_reviews(db)
            rows, matched = await run(n, q)
            assert len(rows) == matched == 30
            calls = n.m.calls["dns"]
            assert all(
                r["email_ok"]
                and r["email_kind"] == "role"
                and r["aliases"]
                and r["angle"] == "no_site"
                and r["sources"]["email"]
                for r in rows
            )
            fields = "id,name,town,score,angle,email".split(",")
            body = render(rows, "tsv", fields)
            assert len(body.encode()) < 4500
            again, total = await run(n, q)
            assert total == 30 and render(again, "tsv", fields) == body and n.m.calls["dns"] == calls
            admin.block(db, "email", rows[0]["email"])
            q.online = False
            reduced, count = await run(n, q)
            assert count == len(reduced) == 29 and all(r["id"] != rows[0]["id"] for r in reduced)
            conf.lia_approved = False
            assert await run(n, q) == ([], 0)
        finally:
            await n.client.aclose()

    asyncio.run(simulate())
