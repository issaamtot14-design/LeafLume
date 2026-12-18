import asyncio
import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from leadgen.config import Issue, Settings
from leadgen.enrich import website_finder as wf
from leadgen.models import Metrics, Obj
from leadgen.net import Net
from leadgen.ratelimit import Limiter
from leadgen.sources import companies_house_api as ch
from leadgen.sources import pagespeed, postcodes

F = Path(__file__).resolve().parent.parent / "fixtures"


def online(s: Settings, db: sqlite3.Connection) -> Net:
    s.online = True
    s.contact_url = "https://operator.test/policy"
    s.ch_key = SecretStr("fixture-only")
    s.psi_key = SecretStr("testing")
    s.permitted_domains = ["demo-roof.test"]
    return Net(db, s, Metrics())


def test_rolling_limit_and_http_headers(conf: Settings, db: sqlite3.Connection) -> None:
    conf.limits["ch"] = (1500, 1500)
    t = 1800000000.0

    async def tick(d: float) -> None:
        nonlocal t
        t += d

    async def simulate() -> None:
        limiter = Limiter(db, conf, Metrics(), lambda: t, tick)
        stamps = []
        for _ in range(1201):
            await limiter.take("ch")
            stamps.append(t)
        assert all(stamps[i + 600] - stamps[i] >= 300 for i in range(601))
        limiter.observe("ch", {"X-Ratelimit-Remain": "0", "X-Ratelimit-Reset": str(int(t) + 65)}, 200)
        await limiter.take("ch")
        assert t - stamps[-1] >= 65
        limiter.observe("ch", {}, 429)
        previous = t
        await limiter.take("ch")
        assert t - previous >= 300
        limiter.observe("psi", {"Retry-After": "10"}, 429)
        previous = t
        await limiter.take("psi")
        assert t - previous >= 10

    asyncio.run(simulate())


def test_budget(db: sqlite3.Connection, conf: Settings) -> None:
    conf.limits["dns"] = (1, 1)
    asyncio.run(Limiter(db, conf, Metrics()).take("dns"))
    with pytest.raises(Issue) as exc:
        asyncio.run(Limiter(db, conf, Metrics()).take("dns"))
    assert exc.value.code == 3


def test_ch(db: sqlite3.Connection, conf: Settings) -> None:
    async def simulate() -> None:
        n = online(conf, db)
        day = str(date.today())
        search = json.loads((F / "search.json").read_text())
        with respx.mock(assert_all_called=True) as mock:
            route = mock.get(ch.API + "/advanced-search/companies").respond(json=search)
            assert (await ch.sync(n, day, "roofing"))["changed"] == 1
            assert (await ch.sync(n, day, "roofing"))["changed"] == 0
            assert route.call_count == 1
            sent = route.calls[0].request
            assert (
                sent.headers["authorization"].startswith("Basic ")
                and sent.url.params["sic_codes"] == "43910"
            )
            url = ch.API + "/company/ZZ000039"
            p = mock.get(url).respond(json=search["items"][0])
            mock.get(url + "/officers").respond(
                json={
                    "items": [
                        {
                            "name": "Example, Pat",
                            "officer_role": "director",
                            "date_of_birth": {"year": 1900},
                            "address": {"street": "private"},
                        }
                    ]
                }
            )
            await ch.profile(n, "ch:ZZ000039", True)
            await ch.profile(n, "ch:ZZ000039", True)
            assert p.call_count == 1
            stored = db.execute("select items from officers").fetchone()[0]
            assert json.loads(stored) == [{"name": "Example, Pat", "role": "director"}]
            assert "1900" not in " ".join(db.iterdump())
            assert "fixture-only" not in " ".join(db.iterdump())
        await n.client.aclose()

    asyncio.run(simulate())


def test_geo_and_mobile(db: sqlite3.Connection, conf: Settings) -> None:
    async def simulate() -> None:
        n = online(conf, db)

        def geo_response(req: httpx.Request) -> httpx.Response:
            pcs = json.loads(req.content)["postcodes"]
            assert len(pcs) <= 100
            return httpx.Response(
                200,
                json={
                    "result": [
                        {
                            "query": pc,
                            "result": {"latitude": 53.8, "longitude": -1.55, "region": "Yorkshire"},
                        }
                        for pc in pcs
                    ]
                },
            )

        with respx.mock as mock:
            r = mock.post(postcodes.API + "/postcodes").mock(side_effect=geo_response)
            mock.get(postcodes.API + "/outcodes/LS1").respond(
                json={"result": {"latitude": 53.8, "longitude": -1.55}}
            )
            codes = [f"LS{i} {j}AA" for i in range(1, 15) for j in range(10)] + ["LS1", "BT1 1AA"]
            await postcodes.fill(n, codes)
            await postcodes.fill(n, codes)
            assert r.call_count == 2 and postcodes.geo(db, "LS1", 90) == (53.8, -1.55)
            assert postcodes.geo(db, "BT1 1AA", 90) is None
            route = mock.get(pagespeed.API).respond(
                json={"lighthouseResult": {"categories": {"performance": {"score": 0.61}}}}
            )
            for _ in range(2):
                assert await pagespeed.mobile(n, "https://demo-roof.test/") == 61
            assert route.call_count == 1
        await n.client.aclose()

    asyncio.run(simulate())


async def fake_dns(net: Net, host: str, q: str) -> list[str]:
    return ["0 mx.test."] if q == "MX" else ["93.184.216.34"]


def test_audit(db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wf, "dns_lookup", fake_dns)

    async def simulate() -> None:
        net = online(conf, db)
        b: Obj = {"id": "ch:ZZ000001", "name": "Demo Roof 01", "websites": ["https://demo-roof.test/"]}
        with respx.mock as mock:
            robots = mock.get("https://93.184.216.34/robots.txt").respond(text="User-agent: *\nAllow: /")
            home = mock.get("https://93.184.216.34/").respond(html=(F / "home.html").read_text())
            contact = mock.get("https://93.184.216.34/contact").respond(
                html=(F / "contact.html").read_text()
            )
            data = await wf.enrich(net, b)
            assert data["site_status"] == "confirmed"
            assert data["features"]["form"] and data["features"]["tel"]
            assert data["mx"] == ["info@demo-roof.test"]
            assert data["phones"] == ["+441134960001"]
            assert robots.call_count == home.call_count == contact.call_count == 1
            assert home.calls[0].request.headers["host"] == "demo-roof.test"
            assert "operator.test" in home.calls[0].request.headers["user-agent"]
        await net.client.aclose()

    asyncio.run(simulate())


@pytest.mark.parametrize(
    "h,expected",
    [
        ("facebook.com", "social_only"),
        ("abc.business.site", "retired"),
        ("trustatrader.com", "restricted"),
        ("unknown.test", "restricted"),
    ],
)
def test_skip(
    db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch, h: str, expected: str
) -> None:
    monkeypatch.setattr(wf, "dns_lookup", fake_dns)

    async def simulate() -> None:
        n = online(conf, db)
        assert (await wf.check_site(n, {"websites": [h]}))["site_status"] == expected
        assert n.m.calls.get("web", 0) == 0
        await n.client.aclose()

    asyncio.run(simulate())


def test_blocked_robots(db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wf, "dns_lookup", fake_dns)

    async def simulate() -> None:
        n = online(conf, db)
        with respx.mock as mock:
            mock.get("https://93.184.216.34/robots.txt").respond(text="User-agent: *\nDisallow: /")
            assert (await wf.check_site(n, {"websites": ["demo-roof.test"]}))[
                "site_status"
            ] == "restricted"
            assert n.m.calls["web"] == 1
        await n.client.aclose()

    asyncio.run(simulate())


def test_private_dns(db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    async def private(*args: Any) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(wf, "dns_lookup", private)
    n = online(conf, db)
    with pytest.raises(PermissionError):
        asyncio.run(wf.public_ip(n, "demo-roof.test"))
