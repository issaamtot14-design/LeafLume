"""A repeatable, offline, two-page cold audit. No internet resolution or HTTP traffic."""

import asyncio
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import httpx

from leadgen.config import Settings
from leadgen.db import connect
from leadgen.engine import save_audit
from leadgen.enrich import website_finder as wf
from leadgen.models import Metrics, Obj
from leadgen.net import Net

COUNT = 500


async def bench() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        hosts = [f"roof-{i}.test" for i in range(COUNT)]
        settings = Settings(
            database=Path(tmp) / "bench.sqlite",
            online=True,
            permitted_domains=hosts,
            contact_url="https://operator.test/policy",
        )
        db = connect(settings)
        net = Net(db, settings, Metrics())
        await net.client.aclose()

        async def handler(r: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.05)
            number = r.headers["host"].split("-")[-1].split(".")[0]
            if r.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nAllow: /")
            if r.url.path == "/":
                return httpx.Response(
                    200,
                    text=f'<html><title>Roofing</title><body>Roofing company ZZ{int(number):06d} <a href="/contact">Contact us</a></body></html>',
                )
            return httpx.Response(
                200, text=f"<html><body>Contact us at info@roof-{number}.test</body></html>"
            )

        async def lookup(n: Net, h: str, q: str) -> list[str]:
            key = q + ":" + h
            old = n.cache.get("dns", key)
            if old:
                return list(old["answers"])
            await n.limit.take("dns")
            await asyncio.sleep(0.005)
            ips = ["93.184.216.34"] if q == "A" else ["5 mx.test."]
            n.cache.put("dns", key, {"answers": ips}, 7)
            return ips

        async def check(i: int) -> None:
            b: Obj = {"id": f"ch:ZZ{i:06d}", "name": f"Roofing {i}", "websites": ["https://" + hosts[i]]}
            item = await wf.enrich(net, b)
            assert item["site_status"] == "confirmed" and item["mx"] == [f"info@roof-{i}.test"]
            save_audit(net, b, item)

        net.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch.object(wf, "dns_lookup", lookup):
            t = time.perf_counter()
            await asyncio.gather(*(check(i) for i in range(COUNT)))
            duration = time.perf_counter() - t
        assert net.m.calls["web"] == 3 * COUNT
        print(
            json.dumps(
                dict(
                    sites=COUNT,
                    seconds=round(duration, 3),
                    per_minute=round(60 * COUNT / duration),
                    calls=net.m.calls,
                )
            )
        )
        await net.client.aclose()
        db.close()


if __name__ == "__main__":
    asyncio.run(bench())
