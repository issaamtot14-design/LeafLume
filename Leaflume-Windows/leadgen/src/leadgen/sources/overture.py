"""Greater London discovery. Contact eligibility is always evaluated downstream."""

import json
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from ..config import Issue
from ..db import UPSERT, indexes, meta, now, putmeta, source, tx
from ..enrich.contacts import emails, hostname, phone, root
from ..enrich.match import link
from ..enrich.website_finder import SOCIAL
from ..models import Obj, clean, compact, district
from ..net import Net
from . import geofabrik
from . import overture_fetch as fetch

CREDIT = "Overture Maps Places / https://docs.overturemaps.org/attribution/ / boundary © OpenStreetMap contributors, ODbL"
TRADES = {
    "roofing": "roofing",
    "ceiling_and_roofing_repair_and_service": "roofing",
    "building_contractor": "builders",
    "builder": "builders",
    "masonry_contractor": "builders",
    "electrician": "electrical",
    "plumbing": "plumbing",
    "painting": "painting",
    "carpenter": "joinery",
    "flooring_contractor": "flooring",
    "handyman": "handyman",
    "landscaping": "landscaping",
    "plasterer": "plastering",
    "paving_contractor": "fencing",
    "fence_and_gate_sales_service": "fencing",
    "tiling": "tiling",
    "kitchen_remodeling": "kitchens",
}
LICENSES = {"CDLA-Permissive-2.0", "Apache-2.0", "CC0-1.0"}
ID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
CLOSED = {"temporarily_closed", "permanently_closed"}


def numbers(values: list[str] | None) -> set[str]:
    return {p for x in values or [] if (p := phone(x))}


class Scan:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.sites: set[str] = set()
        self.closed: set[str] = set()
        self.rows: dict[str, Obj] = {}
        self.inside = 0

    def read(self, t: Any) -> None:
        import pyarrow as pa
        import pyarrow.compute as pc

        self.inside += t.num_rows
        # Compare to other categories as well. Store only trade records in SQLite.
        for r in t.select(["phones", "websites", "operating_status"]).to_pylist():
            ns = numbers(r["phones"])
            self.counts.update(ns)
            if r["websites"]:
                self.sites.update(ns)
            if r["operating_status"] in CLOSED:
                self.closed.update(ns)
        primary = t["taxonomy"].combine_chunks().field("primary")
        for item in t.filter(pc.is_in(primary, pa.array(list(TRADES)))).to_pylist():
            self.add(item)

    def add(self, r: Obj) -> None:
        state = r["operating_status"] or "unknown"
        if state in CLOSED:
            return
        name = clean((r["names"] or {}).get("primary"))
        address = (r["addresses"] or [{}])[0]
        if not name or address.get("country") not in (None, "GB"):
            return
        key = "ov:" + r["id"]
        if key in self.rows or not re.fullmatch(ID, r["id"]) or state not in {"open", "unknown"}:
            raise fetch.unavailable()
        credits = sorted({(s["dataset"], s["license"]) for s in r["sources"] or []})
        if not credits or any(lic not in LICENSES for _, lic in credits):
            raise Issue(
                "unrecognised Overture data licence", "review source terms before importing", 4, "source"
            )
        sites = [hostname(s) for s in r["websites"] or []]
        socials = [hostname(s) for s in r["socials"] or [] if root(s) in SOCIAL]
        site = next(
            (s for s in sites if s and root(s) not in SOCIAL), next(filter(None, sites + socials), "")
        )
        category = r["taxonomy"]["primary"]
        self.rows[key] = dict(
            id=key,
            name=name,
            state=state,
            trade=TRADES[category],
            category=category,
            pc=compact(address.get("postcode") or ""),
            town=clean(address.get("locality")).upper(),
            address=clean(address.get("freeform")),
            lat=r["bbox"]["ymin"],
            lon=r["bbox"]["xmin"],
            phone="|".join(sorted(numbers(r["phones"]))),
            email="|".join(emails(" ".join(r["emails"] or []))),
            website="https://" + site if site else "",
            listed=int(bool(sites)),
            invalid=any(not s for s in sites),
            confidence=r["confidence"],
            credits=json.dumps(credits, separators=(",", ":")),
        )


def install(db: sqlite3.Connection, ver: str, scan: Scan) -> Obj:
    if not scan.rows:
        raise fetch.unavailable()
    indexes(db)
    linked = 0
    with tx(db):
        current = meta(db, "overture_london")
        if current and (current[:10], int(current[11:])) > (ver[:10], int(ver[11:])):
            raise fetch.unavailable()
        osm = osm_numbers(db)
        origin = source(
            db, "overture", fetch.CAT + ver + "/places/place/collection.json", "ov:london:" + ver
        )
        # Retire missing/closed listings and invalidate any audits based on earlier contacts.
        db.execute(
            "DELETE FROM findings WHERE id GLOB 'ov:*' OR id IN (SELECT matched FROM osm WHERE id GLOB 'ov:*' AND matched<>'')"
        )
        db.execute("UPDATE business SET status='absent' WHERE id GLOB 'ov:*'")
        db.execute("DELETE FROM osm WHERE id GLOB 'ov:*'")
        db.execute("DELETE FROM overture")
        for b in scan.rows.values():
            ident = b["id"]
            ns = set(filter(None, b["phone"].split("|")))
            problems = []
            if b["invalid"]:
                problems.append("invalid_website")
            if not b["listed"] and ns & scan.sites:
                problems.append("website_elsewhere")
            if ns & scan.closed:
                problems.append("closure_conflict")
            if ns & osm:
                problems.append("osm_overlap")
            if any(scan.counts[p] > 1 for p in ns):
                problems.append("shared_phone")
            db.execute(
                UPSERT,
                (
                    ident,
                    b["name"],
                    "unconfirmed",
                    "active" if b["state"] == "open" else "unknown",
                    b["pc"],
                    district(b["pc"]),
                    b["town"],
                    "GREATER LONDON",
                    b["address"],
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    origin,
                    now(),
                ),
            )
            mid, score = link(db, b)
            if mid:
                linked += 1
                db.execute("DELETE FROM findings WHERE id=?", (mid,))
            db.execute(
                "INSERT INTO osm VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    "overture=" + b["trade"],
                    b["lat"],
                    b["lon"],
                    b["website"],
                    b["phone"],
                    b["email"],
                    mid,
                    score,
                ),
            )
            db.execute(
                "INSERT INTO overture VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    ver,
                    b["trade"],
                    b["category"],
                    b["state"],
                    b["listed"],
                    b["credits"],
                    b["confidence"],
                    "|".join(problems),
                ),
            )
        putmeta(db, "overture_london", ver)
        putmeta(db, "overture_scanned", str(scan.inside))
    return {
        "release": ver,
        "inside": scan.inside,
        "rows": len(scan.rows),
        "linked": linked,
        "attribution": CREDIT,
    }


def osm_numbers(db: sqlite3.Connection) -> set[str]:
    return {
        p
        for z in db.execute("SELECT phone FROM osm WHERE id GLOB 'osm:*'")
        for p in z[0].split("|")
        if p
    }


def coverage(db: sqlite3.Connection, trade: str) -> Obj:
    rows = db.execute(
        """SELECT v.state,v.listed,v.issues,o.phone FROM overture v JOIN osm o USING(id)
                         WHERE v.trade=? OR ?=''""",
        (trade, trade),
    )
    count = with_phone = missing = 0
    raw: set[str] = set()
    accepted: set[str] = set()
    unknown: set[str] = set()
    opened: set[str] = set()
    previous = osm_numbers(db)
    for state, listed, issues, phones in rows:
        count += 1
        if not phones:
            continue
        with_phone += 1
        if listed:
            continue
        missing += 1
        for p in phones.split("|"):
            raw.add(p)
            if state == "open":
                opened.add(p)
            if not (set(filter(None, issues.split("|"))) - {"osm_overlap"}) and p not in previous:
                (accepted if state == "open" else unknown).add(p)
    return dict(
        release=meta(db, "overture_london") or "none",
        trade=trade or "all",
        map_rows_scanned=int(meta(db, "overture_scanned") or 0),
        nonclosed_listings=count,
        with_phone=with_phone,
        phone_no_web_listing=missing,
        distinct_numbers=len(raw),
        open_distinct=len(opened),
        open_single_listing_no_overlap=len(accepted),
        unknown_single_listing_no_overlap=len(unknown),
        osm_records_compared=db.execute("SELECT count(*) FROM osm WHERE id GLOB 'osm:*'").fetchone()[0],
        needs_independent_checks=True,
        attribution=CREDIT,
    )


async def latest(n: Net) -> Obj:
    try:
        prev = meta(n.db, "overture_london")
        if not n.s.online and prev and n.db.execute("SELECT 1 FROM overture LIMIT 1").fetchone():
            return {"cached": True, **coverage(n.db, "")}
        n.check("overture")
        version = await fetch.release(n)
        if prev == version and n.db.execute("SELECT 1 FROM overture LIMIT 1").fetchone():
            return {"cached": True, **coverage(n.db, "")}
        path, _ = await geofabrik.latest(n)
        area = fetch.boundary(path)
        scan = Scan()
        async for t in fetch.batches(n, version, area):
            scan.read(t)
        return install(n.db, version, scan)
    except fetch.ERRORS:
        raise fetch.unavailable() from None


def review(db: sqlite3.Connection, trade: str, dest: Path) -> int:
    """Write a contact-free research list. This is never a call list."""
    import csv

    from ..compliance import suppressed
    from ..enrich.contacts import safe_text
    from ..output import cell

    if dest.suffix.lower() != ".csv" or dest.exists():
        raise Issue("choose a new CSV path", "use --review-file work/map-review.csv")
    blocked = {r[0] for r in db.execute("SELECT token FROM suppress")}
    rows = db.execute(
        """SELECT v.*,b.name,b.town,b.district,o.matched,o.phone,o.email,o.website
        FROM overture v JOIN business b USING(id) JOIN osm o USING(id)
        WHERE (v.trade=? OR ?='') AND v.listed=0 AND (o.phone<>'' OR o.email<>'')
        ORDER BY v.state='open' DESC, v.issues='' DESC, b.name,v.id""",
        (trade, trade),
    )
    previous = osm_numbers(db)
    dest.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with dest.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "map_id",
                "matched_id",
                "business",
                "trade",
                "town",
                "district",
                "listed_status",
                "checks_needed",
                "release",
                "source_credits",
                "attribution",
            ]
        )
        for r in rows:
            b = dict(
                id=r["id"],
                aliases=[r["matched"]] if r["matched"] else [],
                phones=r["phone"].split("|"),
                emails=r["email"].split("|"),
                websites=[r["website"]],
            )
            if suppressed(db, b, blocked):
                continue
            checks = "identity|website|contact_permissions"
            if r["state"] != "open":
                checks += "|operating_status"
            issues = set(filter(None, r["issues"].split("|"))) - {"osm_overlap"}
            if set(b["phones"]) & previous:
                issues.add("osm_overlap")
            if issues:
                checks += "|" + "|".join(sorted(issues))
            writer.writerow(
                [
                    cell(x)
                    for x in (
                        r["id"],
                        r["matched"],
                        safe_text(r["name"]),
                        r["trade"],
                        safe_text(r["town"]),
                        safe_text(r["district"]),
                        r["state"],
                        checks,
                        r["release"],
                        r["credits"],
                        CREDIT,
                    )
                ]
            )
            n += 1
    return n
