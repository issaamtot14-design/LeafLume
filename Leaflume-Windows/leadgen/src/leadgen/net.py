import asyncio
import json
import sqlite3

import httpx

from .cache import Cache
from .config import Issue, Settings
from .models import Metrics, Obj
from .ratelimit import Limiter


class Net:
    def __init__(self, db: sqlite3.Connection, s: Settings, m: Metrics):
        self.db, self.s, self.m = db, s, m
        self.cache = Cache(db, m)
        self.limit = Limiter(db, s, m)
        self.client = httpx.AsyncClient(
            http2=True,
            timeout=10,
            trust_env=False,
            follow_redirects=False,
            headers={"User-Agent": s.agent},
        )
        self.global_limit = asyncio.Semaphore(s.concurrency)
        self.locks: dict[str, asyncio.Lock] = {}
        self.site_pages: dict[str, list[Obj]] = {}
        self.domains: set[str] = set()

    def lock(self, k: str) -> asyncio.Lock:
        return self.locks.setdefault(k, asyncio.Lock())

    def check(self, api: str) -> None:
        if not self.s.online or not self.s.ready:
            raise Issue(
                "network disabled or no contact URL", "configure online mode and LEADS_CONTACT_URL"
            )
        if api == "ch" and not self.s.ch_key:
            raise Issue("missing Companies House key", "set CH_API_KEY in .env")

    async def request(
        self, api: str, url: str, params: Obj | None = None, payload: Obj | None = None
    ) -> Obj:
        self.check(api)
        auth = (self.s.ch_key.get_secret_value(), "") if api == "ch" else None
        async with self.lock("api:" + api):
            for attempt in range(2):
                await self.limit.take(api)
                try:
                    r = await self.client.request(
                        "GET" if payload is None else "POST", url, params=params, json=payload, auth=auth
                    )
                    self.limit.observe(api, r.headers, r.status_code)
                    if r.status_code == 404 and api == "postcodes":
                        return {"result": None}
                    if r.status_code == 200:
                        val = r.json()
                        if isinstance(val, dict):
                            return val
                    if r.status_code < 500 and r.status_code != 429:
                        break
                except (httpx.HTTPError, json.JSONDecodeError):
                    pass
                if attempt == 0:
                    await asyncio.sleep(0.25)
        raise Issue(api + " unavailable", "check credentials, quotas or retry later", 4, "source")
