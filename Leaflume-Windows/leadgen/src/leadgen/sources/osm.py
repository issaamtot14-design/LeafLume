import re
import sqlite3
from pathlib import Path

from ..config import Issue, Settings
from ..db import UPSERT, fileid, indexes, now, source, tx
from ..enrich.contacts import emails, hostname, phones
from ..enrich.match import link
from ..enrich.trade import taxonomy
from ..jobs import checkpoint, progress
from ..models import Obj, clean, compact, district


def ingest(db: sqlite3.Connection, s: Settings, file: Path, region: str, *, source_url: str = "") -> Obj:
    import osmium

    if not file.is_file():
        raise Issue("local OSM extract missing", "supply --file uk.osm.pbf or configure osm_file")
    bounds = None
    if "," in region:
        bounds = tuple(map(float, region.split(",")))
        if len(bounds) != 4 or not (
            -9 <= bounds[0] < bounds[2] <= 2.5 and 49 <= bounds[1] < bounds[3] <= 61.5
        ):
            raise Issue("invalid UK bbox", "use west,south,east,north")
    allowed = {k for t in taxonomy(s.trades_file).values() for k in t.tags}
    key = "osm:" + fileid(file) + ":" + region + ":" + fileid(s.trades_file)
    pos, done = progress(db, key)
    if done:
        return {"rows": pos, "cached": True, "attribution": "© OpenStreetMap contributors / ODbL"}
    indexes(db)
    origin = source(db, "osm", source_url or file.resolve().as_uri(), key)
    stream = osmium.FileProcessor(str(file)).with_filter(
        osmium.filter.KeyFilter("craft", "shop", "office")
    )
    count = linked = 0
    batch: list[Obj] = []

    def write() -> None:
        nonlocal linked
        with tx(db):
            for b in batch:
                db.execute(
                    UPSERT,
                    (
                        b["id"],
                        b["name"],
                        "unconfirmed",
                        "active",
                        b["pc"],
                        district(b["pc"]),
                        b["town"],
                        b["county"],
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
                mid, conf = link(db, b)
                if mid:
                    linked += 1
                db.execute(
                    "REPLACE INTO osm VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        b["id"],
                        b["tags"],
                        b["lat"],
                        b["lon"],
                        b["website"],
                        b["phone"],
                        b["email"],
                        mid,
                        conf,
                    ),
                )
            checkpoint(db, key, count)
        batch.clear()

    for obj in stream:
        tags = dict(obj.tags)
        found = sorted(
            allowed.intersection(k + "=" + tags.get(k, "") for k in ("craft", "shop", "office"))
        )
        name = clean(tags.get("name"))
        if not found or not name:
            continue
        pc = compact(tags.get("addr:postcode", ""))
        addr = clean(tags.get("addr:housenumber", "") + " " + tags.get("addr:street", ""))
        town = clean(tags.get("addr:city") or tags.get("addr:town") or tags.get("addr:village")).upper()
        county = clean(tags.get("addr:county")).upper()
        lat = lon = None
        if isinstance(obj, osmium.osm.Node) and obj.location.valid():
            lat, lon = obj.lat, obj.lon
        if bounds:
            if (
                lat is None
                or lon is None
                or not (bounds[0] <= lon <= bounds[2] and bounds[1] <= lat <= bounds[3])
            ):
                continue
        elif (
            region.lower() not in {"uk", "gb", "all", "united kingdom", "great britain"}
            and region.upper() not in {town, county, district(pc), tags.get("addr:state", "").upper()}
            and not file.name.lower().startswith(region.lower().replace(" ", "-"))
        ):
            continue
        count += 1
        if count <= pos:
            continue

        def tag(k: str, tags: dict[str, str] = tags) -> str:
            return clean(tags.get("contact:" + k) or tags.get(k))

        site = tag("website") or tag("facebook") or tag("instagram")
        if hostname(site):
            site = ("http://" if site.startswith("http://") else "https://") + hostname(site)
        else:
            site = ""
        num = clean(tags.get("ref:GB:companies_house") or tags.get("ref:companies_house")).upper()
        batch.append(
            dict(
                id="osm:" + obj.type_str() + str(obj.id),
                pc=pc,
                tags="|".join(found),
                lat=lat,
                lon=lon,
                name=name,
                town=town,
                county=county,
                address=addr,
                website=site,
                email="|".join(emails(tag("email"))),
                phone="|".join(phones(tag("phone"))),
                number=num if re.fullmatch("[A-Z0-9]{8}", num) else "",
            )
        )
        if len(batch) >= 400:
            write()
    if batch:
        write()
    checkpoint(db, key, count, True)
    return {"rows": count, "linked": linked, "attribution": "© OpenStreetMap contributors / ODbL"}


def relink(db: sqlite3.Connection) -> int:
    updated = 0
    with tx(db):
        for r in db.execute(
            "SELECT b.*,o.lat,o.lon,o.website,o.phone,o.matched FROM business b JOIN osm o ON o.id=b.id"
        ):
            target, score = link(db, dict(r))
            if target and target != r["matched"]:
                db.execute("UPDATE osm SET matched=?,confidence=? WHERE id=?", (target, score, r["id"]))
                updated += 1
    return updated
