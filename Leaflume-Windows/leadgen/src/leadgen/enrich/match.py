import re
import sqlite3
from difflib import SequenceMatcher

from ..models import Obj
from ..sources.postcodes import distance
from .contacts import phone, root


def normal(name: str) -> str:
    return " ".join(
        re.sub(
            r"\b(and|ltd|limited|llp|plc|sons?|the|services?|company|co)\b",
            " ",
            re.sub(r"[^a-z0-9]+", " ", name.casefold()),
        ).split()
    )


def confidence(a: Obj, b: Obj) -> float:
    first, second = normal(a["name"]), normal(b["name"])
    if not first or not second:
        return 0.0
    same = first == second
    if not same and SequenceMatcher(None, first, second).ratio() < 0.92:
        return 0.0
    local = bool(a["pc"] and a["pc"] == b["pc"])
    d = 999.0
    if all(x.get(k) is not None for x in (a, b) for k in ("lat", "lon")):
        d = distance(a["lat"], a["lon"], b["lat"], b["lon"])
    points = 0.54 if same else 0.41
    if local:
        points += 0.43
    elif d < 0.15:
        points += 0.38
    elif d < 1:
        points += 0.12
    if a.get("phone") and phone(a["phone"]) and phone(a["phone"]) == phone(b.get("phone", "")):
        points += 0.35
    if root(a.get("website", "")) and root(a["website"]) == root(b.get("website", "")):
        points += 0.31
    return min(1.0, round(points, 2))


def link(db: sqlite3.Connection, b: Obj) -> tuple[str, float]:
    from ..db import one

    if b.get("number"):
        wanted = "ch:" + b["number"]
        other = one(db, "SELECT * FROM business WHERE id=?", wanted)
        if other and normal(other["name"]) == normal(b["name"]):
            return wanted, 1.0
    first = normal(b["name"]).split()
    if not first:
        return "", 0.0
    rows = db.execute(
        """SELECT b.*,g.lat,g.lon,f.payload FROM business b LEFT JOIN geo g ON g.pc=b.pc LEFT JOIN findings f ON f.id=b.id
    WHERE b.rowid IN (SELECT rowid FROM names WHERE names MATCH ? LIMIT 501) AND b.id GLOB 'ch:*'""",
        (" AND ".join('"' + k + '"' for k in first),),
    ).fetchall()
    import json

    found = []
    if len(rows) > 500:
        return "", 0.0
    for raw in rows:
        a = dict(raw)
        if a.get("payload"):
            info = json.loads(a["payload"])
            a["phone"] = (info.get("phones") or [""])[0]
            a["website"] = info.get("website", "")
        n = confidence(a, b)
        if n >= 0.9:
            found.append((a["id"], n))
    return found[0] if len(found) == 1 else ("", 0.0)
