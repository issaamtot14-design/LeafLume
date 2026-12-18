import asyncio
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping
from email.utils import parsedate_to_datetime

from .config import Issue, Settings
from .db import one, tx
from .models import Metrics


class Limiter:
    def __init__(
        self,
        db: sqlite3.Connection,
        s: Settings,
        m: Metrics,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.db, self.s, self.m, self.clock, self.sleep = db, s, m, clock, sleep

    def pause(self, name: str, until: float) -> None:
        self.db.execute(
            "INSERT INTO paused VALUES(?,?) ON CONFLICT(name) DO UPDATE SET until=max(until,excluded.until)",
            (name, until),
        )

    def observe(self, name: str, headers: Mapping[str, str], status: int) -> None:
        h = {k.lower().replace("-", ""): v for k, v in headers.items()}
        t = self.clock()

        def number(k: str, fallback: int) -> int:
            try:
                return int(h.get(k, ""))
            except ValueError:
                return fallback

        reset = number("xratelimitreset", 0)
        if reset < 1000000:
            reset = int(t) + reset
        if status == 429 or number("xratelimitremain", number("xratelimitremaining", 1)) <= 0:
            wait = number("retryafter", 0)
            if not wait and "retryafter" in h:
                try:
                    wait = int(parsedate_to_datetime(h["retryafter"]).timestamp() - t) + 1
                except (ValueError, TypeError):
                    pass
            self.pause(
                name,
                max(
                    t + 1,
                    reset + 1,
                    t + wait if wait else (t if reset > t else t + (301 if name == "ch" else 60)),
                ),
            )
        elif name == "ch" and reset > t:
            left = number("xratelimitremain", number("xratelimitremaining", 600))
            if left < 600:
                self.pause(name, t + min(300, (reset - t) / max(1, left)))

    async def take(self, name: str) -> None:
        while True:
            t = self.clock()
            with tx(self.db):
                run, day = self.s.limits[name]
                prev = self.m.calls.get(name, 0)
                used = self.db.execute(
                    "SELECT count(*) FROM quota WHERE name=? AND stamp>=?", (name, t - t % 86400)
                ).fetchone()[0]
                if prev >= run or used >= day:
                    raise Issue(name + " budget reached", "resume after the cap resets", 3, "budget")
                until = float(
                    one(self.db, "SELECT until FROM paused WHERE name=?", name).get("until", 0)
                )
                if name == "ch":
                    old = self.db.execute(
                        "SELECT stamp FROM quota WHERE name='ch' AND stamp>? ORDER BY stamp DESC LIMIT 1 OFFSET 599",
                        (t - 300,),
                    ).fetchone()
                    if old:
                        until = max(until, float(old[0]) + 300.001)
                if until <= t:
                    self.db.execute("INSERT INTO quota VALUES(?,?)", (name, t))
                    if name == "psi":
                        self.pause(name, t + 60 / self.s.psi_per_minute)
                    self.m.calls[name] = prev + 1
                    return
            await self.sleep(until - t)
