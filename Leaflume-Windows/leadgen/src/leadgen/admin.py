import csv
import json
import sqlite3
from pathlib import Path

from .compliance import suppress, suppressed
from .config import Issue, Settings
from .db import log, now, tx
from .models import Obj, compact


def load_geo(db: sqlite3.Connection, s: Settings, file: Path) -> int:
    n = 0
    with file.open(encoding="utf-8-sig", newline="") as f, tx(db):
        reader = csv.DictReader(f)
        if not {"postcode", "latitude", "longitude", "county", "region", "district", "source"}.issubset(
            reader.fieldnames or []
        ):
            raise Issue("invalid postcode columns", "check fixtures/geo.csv")
        for x in reader:
            pc = compact(x["postcode"])
            if pc.startswith("BT") and not s.ni_licensed:
                raise Issue("BT data requires a commercial licence", "review COMPLIANCE.md")
            if (
                not x["source"]
                or not pc
                or not (49 <= float(x["latitude"]) < 61.5 and -9 < float(x["longitude"]) < 2.5)
            ):
                raise Issue("invalid postcode source or coordinates")
            db.execute(
                "REPLACE INTO geo VALUES(?,?,?,?,?,?,?,?)",
                (
                    pc,
                    float(x["latitude"]),
                    float(x["longitude"]),
                    x["county"].upper(),
                    x["region"].upper(),
                    x["district"].upper(),
                    now(),
                    x["source"],
                ),
            )
            n += 1
    return n


def block(db: sqlite3.Connection, typ: str, value: str) -> None:
    from .website_links import redact

    with tx(db):
        suppress(db, typ, value)
        blocked = {r[0] for r in db.execute("SELECT token FROM suppress")}
        for ident, phones, emails in db.execute("SELECT id,phones,emails FROM directory"):
            suppressed(
                db, {"id": ident, "phones": json.loads(phones), "emails": json.loads(emails)}, blocked
            )
        rows = db.execute("""SELECT b.id,o.phone AS op,o.email AS oe,o.website AS ow,o.matched,f.payload
        FROM (SELECT id FROM osm UNION SELECT id FROM findings) b LEFT JOIN osm o ON b.id=o.id LEFT JOIN findings f ON f.id=b.id""")
        for r in rows:
            p = json.loads(r["payload"] or "{}")
            item = {
                "id": r["id"],
                "aliases": [r["matched"]] if r["matched"] else [],
                "emails": p.get("emails", []) + list(filter(None, (r["oe"] or "").split("|"))),
                "phones": p.get("phones", []) + list(filter(None, (r["op"] or "").split("|"))),
                "websites": [r["ow"] or "", p.get("website", "")],
            }
            suppressed(db, item, blocked)
        redact(db)


def purge(db: sqlite3.Connection, s: Settings, days: int) -> Obj:
    if days < 1:
        raise Issue("retention must be positive")
    threshold = now() - 86400 * days
    with tx(db):
        db.execute(
            """CREATE TEMP TABLE purge_ids AS SELECT b.id FROM business b WHERE b.created<? AND NOT EXISTS(SELECT 1 FROM marks m WHERE m.id=b.id)
            AND NOT EXISTS(SELECT 1 FROM osm o JOIN marks m ON m.id=o.matched WHERE b.id=o.id)""",
            (threshold,),
        )
        db.execute("CREATE UNIQUE INDEX rm ON purge_ids(id)")
        n = db.execute("SELECT count(*) FROM purge_ids").fetchone()[0]
        for table in (
            "findings",
            "directory",
            "officers",
            "scores",
            "workforce",
            "website_reviews",
            "overture",
            "osm",
            "business",
        ):
            db.execute(f"DELETE FROM {table} WHERE id IN (SELECT id FROM purge_ids)")
        db.execute("UPDATE osm SET matched='',confidence=0 WHERE matched IN (SELECT id FROM purge_ids)")
        db.execute("DROP TABLE purge_ids")
        db.execute("DELETE FROM cache WHERE expires<=?", (now(),))
        db.execute("DELETE FROM quota WHERE stamp<?", (now() - 86400,))
        db.execute("DELETE FROM screened WHERE stamp<?", (threshold,))
        db.execute("DELETE FROM officers WHERE stamp<?", (threshold,))
        db.execute("DELETE FROM website_links WHERE last_seen<date(?,'unixepoch')", (threshold,))
        db.execute("INSERT INTO purge_log VALUES(?,?,?)", (now(), days, n))
    log(s, "purge", removed=n, days=days)
    return {"removed": n, "days": days, "suppressions": "retained"}
