import math
import re
import sqlite3

from ..config import Issue
from ..db import now, one, tx
from ..models import compact, district
from ..net import Net

API = "https://api.postcodes.io"


def distance(a: float, b: float, c: float, d: float) -> float:
    u, v, x, y = map(math.radians, (a, b, c, d))
    return 7917.52 * math.asin(
        min(
            1.0,
            math.sqrt(
                math.sin((u - x) / 2) ** 2 + math.cos(u) * math.cos(x) * math.sin((v - y) / 2) ** 2
            ),
        )
    )


def geo(db: sqlite3.Connection, pc: str, days: int) -> tuple[float, float] | None:
    row = one(db, "SELECT lat,lon FROM geo WHERE pc=? AND stamp>?", compact(pc), now() - days * 86400)
    return (
        (row["lat"], row["lon"]) if row.get("lat") is not None and row.get("lon") is not None else None
    )


async def fill(net: Net, codes: list[str]) -> None:
    keys = sorted({compact(x) for x in codes if x})
    todo = []
    for code in keys:
        if code.startswith("BT") and not net.s.ni_licensed:
            continue
        if one(
            net.db,
            "SELECT 1 FROM geo WHERE pc=? AND stamp>?",
            code,
            now() - 86400 * net.s.ttl["postcodes"],
        ):
            net.m.hits += 1
            continue
        if not net.s.online:
            continue
        if not re.fullmatch(r"[A-Z]{1,2}\d[A-Z0-9]?(?:\d[A-Z]{2})?", code):
            continue
        net.m.misses += 1
        if code == district(code):
            url = API + "/outcodes/" + code
            result = (await net.request("postcodes", url)).get("result") or {}
            net.db.execute(
                "REPLACE INTO geo VALUES(?,?,?,?,?,?,?,?)",
                (code, result.get("latitude"), result.get("longitude"), "", "", "", now(), url),
            )
        else:
            todo.append(code)
    for start in range(0, len(todo), 100):
        chunk = todo[start : start + 100]
        url = API + "/postcodes"
        response = await net.request("postcodes", url, payload={"postcodes": chunk})
        if not isinstance(response.get("result"), list):
            raise Issue("invalid postcode response", "retry later", 4, "source")
        with tx(net.db):
            for item in response["result"]:
                pc = compact(item["query"])
                if pc not in chunk:
                    continue
                x = item["result"] or {}
                net.db.execute(
                    "REPLACE INTO geo VALUES(?,?,?,?,?,?,?,?)",
                    (
                        pc,
                        x.get("latitude"),
                        x.get("longitude"),
                        (x.get("admin_county") or "").upper(),
                        (x.get("region") or x.get("country") or "").upper(),
                        (x.get("admin_district") or "").upper(),
                        now(),
                        url,
                    ),
                )
