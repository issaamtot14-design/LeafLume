import asyncio
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from .compliance import channels, suppressed
from .config import Issue, load
from .db import indexed, indexes, meta, now, one, tx
from .enrich.contacts import root, safe_text
from .enrich.trade import canonical, eligible, infer, taxonomy
from .enrich.website_finder import SOCIAL, enrich
from .models import Obj, compact, district, map_flags
from .net import Net
from .restrictions import Scope
from .score import score
from .site_review import Clues
from .site_review import state as web_state
from .sources import companies_house_api as ch
from .sources.pagespeed import API as PSI
from .sources.pagespeed import mobile
from .sources.postcodes import distance, fill, geo


@dataclass
class Query:
    trade: str = ""
    near: str = ""
    radius: float | None = None
    town: str = ""
    county: str = ""
    region: str = ""
    min_score: int = 0
    new_only: bool = False
    since: str = ""
    channel: str = ""
    site: str = ""
    uncontacted: bool = False
    ids: tuple[str, ...] = ()
    online: bool = False
    pending: bool = False
    limit: int = 20
    officers: bool = False
    refresh: bool = False
    spool: bool = False
    qualified: bool = False
    prospects: bool = False
    confirmations: dict[str, dict[str, str]] | None = None
    call_pool: set[str] | None = None
    screening_scope: Scope | None = None
    split_books: bool = False


def when(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds")


def canonical_id(db: sqlite3.Connection, id: str) -> str:
    return str(one(db, "SELECT matched FROM osm WHERE id=?", id).get("matched") or id)


def sql_candidates(net: Net, q: Query) -> tuple[str, list[object]]:
    trades = taxonomy(net.s.trades_file)
    args: list[object] = []
    clauses = [
        "b.status='active'",
        "coalesce(o.matched,'')=''",
        "NOT EXISTS (SELECT 1 FROM call_restrictions cr WHERE cr.id=b.id AND cr.inactive=1)",
    ]
    # A lead with no prior audit has no MX evidence or site score.
    if (not q.online or not net.s.online) and not q.ids:
        if (
            q.qualified
            or q.channel == "email"
            or q.min_score > net.s.weights["new_business"] + net.s.weights["reachable"]
        ):
            # Reviewed directory records can qualify through dated manual evidence.
            extra = (
                " UNION SELECT id FROM website_reviews WHERE decision='no_site_found'"
                if q.prospects
                else ""
            )
            clauses.append(
                "b.id IN (SELECT id FROM findings WHERE expires>? UNION SELECT id FROM directory"
                + extra
                + ")"
            )
            args.append(now())
        elif q.channel == "phone":
            clauses.append(
                "b.id IN (SELECT id FROM findings UNION SELECT id FROM directory UNION SELECT id FROM osm UNION SELECT matched FROM osm WHERE matched<>'')"
            )
    if q.ids:
        args.extend(canonical_id(net.db, i) for i in q.ids)
        clauses.append("b.id IN (" + ",".join("?" * len(q.ids)) + ")")
    else:
        ts = [trades[q.trade]] if q.trade else list(trades.values())
        codes = sorted({c for t in ts for c in t.sic})
        query = " OR ".join('"' + w.replace('"', '""') + '"' for t in ts for w in t.keywords)
        parts = []
        for k in ["s1", "s2", "s3", "s4"]:
            parts.append(
                f"SELECT rowid FROM business WHERE {k}<>'' AND {k} IN ("
                + ",".join("?" * len(codes))
                + ")"
            )
            args.extend(codes)
        if query:
            parts.append("SELECT rowid FROM names WHERE names MATCH ?")
            args.append(query)
        parts.append("SELECT rowid FROM business WHERE id GLOB 'osm:*'")
        parts.append("SELECT rowid FROM business WHERE id IN (SELECT id FROM directory)")
        # Include Overture-linked companies even when their registered name or SIC differs.
        parts.append("""SELECT b2.rowid FROM overture v JOIN osm o2 ON v.id=o2.id
            JOIN business b2 ON b2.id=coalesce(NULLIF(o2.matched,''),v.id) WHERE v.trade=? OR ?=''""")
        args.extend([q.trade, q.trade])
        if q.trade:
            parts.append("SELECT b2.rowid FROM scores s JOIN business b2 ON b2.id=s.id WHERE trade=?")
            args.append(q.trade)
        clauses.append("b.rowid IN (" + " UNION ".join(parts) + ")")
    if q.near and q.radius is None:
        pc = compact(q.near)
        if pc.isalpha():
            clauses.append("b.district GLOB ?")
            args.append(pc + "[0-9]*")
        elif district(pc) == pc:
            clauses.append("b.district=?")
            args.append(pc)
        else:
            clauses.append("b.pc=?")
            args.append(pc)
    if q.town:
        clauses.append("coalesce(json_extract(d.evidence,'$.town'), b.town)=?")
        args.append(q.town.upper())
    if q.since or q.new_only:
        start = date.fromisoformat(q.since) if q.since else date.today() - timedelta(days=30)
        clauses.append("b.inc>=?")
        args.append(str(start))
    if q.uncontacted:
        clauses.append("m.id IS NULL")
    return (
        """SELECT b.*,o.lat,o.lon,o.tags,o.website AS ow,o.phone AS op,o.email AS oe,m.stage,m.channel AS last_channel,m.stamp AS marked,f.payload,f.expires,f.stamp AS audited,
    d.evidence AS directory_evidence,d.phones AS directory_phones,d.emails AS directory_emails,
    v.identity_key AS web_key,clean.original AS old_identity,clean.clean AS clean_identity,v.decision AS web_decision,v.checked_on AS web_date,v.evidence_url AS web_ref,v.identity_match AS web_match,v.note AS web_note,
    w.employees,w.as_of AS employees_as_of,w.basis AS employees_basis,w.src AS team_src,w.stamp AS team_stamp,
    src.kind AS source,src.url AS source_url,src.fetched AS fetched,
    g.lat AS glat,g.lon AS glon,g.region,g.county AS gcounty,g.district AS admin,g.stamp AS gstamp,g.src AS gsrc
    FROM business b LEFT JOIN osm o ON o.id=b.id LEFT JOIN marks m ON m.id=b.id LEFT JOIN findings f ON b.id=f.id
    LEFT JOIN website_reviews v ON v.id=b.id LEFT JOIN clean_identity clean ON clean.id=b.id
    LEFT JOIN directory d ON d.id=b.id
    LEFT JOIN workforce w ON w.id=b.id
    JOIN sources src ON b.origin=src.id LEFT JOIN geo g ON g.pc=b.pc
    WHERE """
        + " AND ".join("(" + w + ")" for w in clauses),
        args,
    )


def assemble(db: sqlite3.Connection, r: sqlite3.Row, has_osm: bool) -> Obj:
    b = dict(r)
    for k in ("aliases", "trading_names", "emails", "phones", "websites", "osm_sources"):
        b[k] = []
    b["osm_contact_sources"] = {}
    b["match_confidence"] = 1.0 if b["id"].startswith("ch:") else 0.0
    b["site_status"] = "unchecked"
    b["tags"] = b["tags"] or ""

    def attach(o: Obj) -> None:
        b["emails"] += list(filter(None, (o["oe"] or "").split("|")))
        b["phones"] += list(filter(None, (o["op"] or "").split("|")))
        if o["ow"]:
            b["websites"].append(o["ow"])
        if o["id"].startswith("ov:"):
            info = one(db, "SELECT * FROM overture WHERE id=?", o["id"])
            if not info:
                raise Issue("missing Overture evidence", "refresh the London import")
            b.setdefault("map_evidence", []).append(info)
            ref = [
                "overture",
                "https://stac.overturemaps.org/"
                + info["release"]
                + "/places/place/collection.json#"
                + o["id"][3:],
                when(o["fetched"]),
            ]
            # A website on a competing listing, or conflicting closure evidence,
            # must be resolved before any no-site campaign.
            if set(info["issues"].split("|")) & {
                "invalid_website",
                "closure_conflict",
                "website_elsewhere",
            }:
                b["map_conflict"] = True
            if b["id"].startswith("ov:"):
                b["region"] = "LONDON"
        else:
            typ = {"n": "node", "w": "way", "r": "relation"}[o["id"][4]]
            ref = ["osm", f"https://www.openstreetmap.org/{typ}/" + o["id"][5:], when(o["fetched"])]
        b["osm_sources"].append(ref)

        for field in ("op", "oe"):
            for value in filter(None, (o[field] or "").split("|")):
                b["osm_contact_sources"].setdefault(value, []).append(b["osm_sources"][-1])

    if b["id"].startswith(("osm:", "ov:")):
        attach(b)
    elif has_osm:
        for other in db.execute(
            """SELECT o.id,b.name AS trading,o.phone AS op,o.email AS oe,o.website AS ow,o.tags,o.confidence,src.fetched,m.stage,m.stamp AS marked, w.employees,w.as_of AS employees_as_of,w.basis AS employees_basis,w.src AS team_src,w.stamp AS team_stamp FROM osm o LEFT JOIN workforce w ON w.id=o.id JOIN business b ON b.id=o.id JOIN sources src ON src.id=b.origin LEFT JOIN marks m ON m.id=o.id WHERE o.matched=?""",
            (b["id"],),
        ):
            attach(dict(other))
            b["trading_names"].append(other["trading"])
            b["aliases"].append(other["id"])
            if other["employees"] is not None and (other["employees_as_of"], other["employees"]) > (
                b.get("employees_as_of") or "",
                b.get("employees") or 0,
            ):
                for field in (
                    "employees",
                    "employees_as_of",
                    "employees_basis",
                    "team_src",
                    "team_stamp",
                ):
                    b[field] = other[field]
            b["match_confidence"] = min(other["confidence"], b["match_confidence"])
            b["tags"] += "|" + other["tags"]
            if not b.get("stage") and other["stage"]:
                b["stage"] = other["stage"]
                b["marked"] = other["marked"]
    if b.get("directory_evidence"):
        evidence = json.loads(b["directory_evidence"])
        b["directory"] = evidence
        b["trading_names"].extend(evidence["trading_names"])
        b["region"] = evidence["region"]
        b["town"] = evidence["town"]
        for field in ("phones", "emails"):
            b[field] = sorted(set(b[field] + json.loads(b["directory_" + field])))
    if b.get("payload"):
        p = json.loads(b["payload"])
        b["historical"] = {k: p.get(k, []) for k in ("emails", "phones")}
        if p.get("website"):
            b["websites"].append(p["website"])
        if b["expires"] > now():
            apply(b, p)
    if b.get("directory"):
        b["site_trades"] = [*b.get("site_trades", []), b["directory"]["trade"]]
    return b


def apply(b: Obj, p: Obj) -> None:
    for k, v in p.items():
        if k in {"phones", "emails"}:
            b[k] = sorted(set(b.get(k, []) + v))
        else:
            b[k] = v
    if p.get("website"):
        b["websites"].append(p["website"])


def save_audit(net: Net, b: Obj, p: Obj) -> None:
    ttl = net.s.ttl["audit" if p["site_status"] == "confirmed" else "negative"]
    b["audited"] = now()
    b["expires"] = now() + ttl * 86400
    b["payload"] = json.dumps(p)
    net.db.execute(
        "REPLACE INTO findings VALUES(?,?,?,?)", (b["id"], b["payload"], b["expires"], b["audited"])
    )
    apply(b, p)


def provenance(net: Net, b: Obj, ok: Obj) -> dict[str, object]:
    base = [b["source"], safe_text(b["source_url"]), when(b["fetched"])]
    osm = b["osm_sources"]
    if b["id"].startswith(("osm:", "ov:")) and osm:
        base = osm[0]
    prov: dict[str, object] = {
        "company": base,
        "osm": [entry for entry in osm if entry[0] == "osm"],
        "decision": ["local", "config.toml", when(now())],
    }
    if b.get("web_decision"):
        prov["web_review"] = [
            b["web_decision"],
            b["web_ref"],
            b["web_date"],
            b["web_match"],
            safe_text(b["web_note"]),
        ]
    if d := b.get("directory"):
        prov["directory"] = [["directory", url, d["checked_on"]] for url in d["links"]]
    if b.get("map_evidence"):
        prov["overture"] = [entry for entry in osm if entry[0] == "overture"]
        prov["map_evidence"] = b["map_evidence"]
    if b.get("audited"):
        prov["audit"] = [
            "website" if b.get("website") else "discovery",
            safe_text(b.get("website", "")) or "local:discovery",
            when(b["audited"]),
        ]
    if b.get("gsrc"):
        prov["location"] = [
            "postcodes.io" if b["gsrc"].startswith("https://api.postcodes.io/") else "geodata",
            safe_text(b["gsrc"]),
            when(b["gstamp"]),
        ]
    for k in ("email", "phone"):
        if ok[k]:
            page = b.get("published", {}).get(k + "s", {}).get(ok[k])
            prov[k] = (
                ["website", safe_text(page), when(b["audited"])]
                if page
                else b["osm_contact_sources"].get(ok[k], prov.get("directory", osm))
            )
    if b.get("psi") is not None:
        prov["psi"] = ["PageSpeed", PSI, when(b.get("psi_at", now()))]
    if ok["phone"]:
        from .cache import digest

        record = one(
            net.db, "SELECT screened,src,stamp FROM screened WHERE token=?", digest(ok["phone"])
        )
        if record:
            prov["screening"] = [
                "TPS+CTPS " + record["screened"],
                safe_text(record["src"]),
                when(record["stamp"]),
            ]
    if ok["email"]:
        prov["mx"] = [
            "DNS",
            "dns:" + ok["email"].split("@")[-1],
            when(int(b.get("mx_at") or b.get("audited") or now())),
        ]
    if b.get("team_src"):
        prov["team"] = [b["employees_basis"], safe_text(b["team_src"]), when(b["team_stamp"])]
    if b.get("officer_origin"):
        prov["officers"] = b["officer_origin"]
    if b.get("marked"):
        prov["mark"] = ["operator", "local:marks", when(b["marked"])]
    # Compact source records plus a per-field index. No raw contacts are keys here.
    mapping: dict[str, list[str]] = {}
    groups = [
        (
            "id name town district kind inc sic accounts status subscriber_type address address_kind",
            "company",
        ),
        ("county region miles", "company location osm"),
        ("aliases match_confidence", "company osm audit decision"),
        ("website features problems site_status", "audit osm psi web_review"),
        ("trade confidence", "company osm audit decision"),
        ("score angle reasons", "company osm audit psi mx screening team decision"),
        ("employees employees_basis employees_as_of team_status", "team decision"),
        ("channels email_ok call_ok post_ok", "company osm audit mx screening decision"),
        ("email email_kind", "email mx decision"),
        ("phone phone_status", "phone screening decision"),
        ("psi", "psi"),
        ("officers", "officers"),
        ("stage", "mark"),
    ]
    for names, refs in groups:
        if "osm" in refs.split():
            refs += " overture directory"
        for name in names.split():
            mapping[name] = [k for k in refs.split() if prov.get(k)] or ["decision"]
    prov["fields"] = mapping
    return prov


def public(net: Net, b: Obj, agents: list[str], call_pool: set[str] | None = None) -> Obj:
    # Restrict contact selection only. Identity, review and suppression use all published values.
    ok = channels(net.db, b, net.s, agents, call_pool=call_pool)
    if (
        call_pool is not None
        and b.get("phones")
        and not ok["call_ok"]
        and ok["phone_status"] != "restricted"
    ):
        ok["phone_status"] = "withheld"
    features = b.get("features", {})
    issues = [
        k
        for k in ("mobile", "https", "form", "tel", "schema", "title", "description")
        if features.get(k) is False
    ]
    problems = ["missing_" + k for k in issues] + features.get("age", [])
    if features.get("ms", 0) > 2500:
        problems.append("slow_response")
    if b.get("psi", 100) < 50:
        problems.append("low_mobile_score")
    out: Obj = {
        k: b.get(k) or "" for k in ("id", "inc", "site_status", "stage", "accounts", "kind", "district")
    }
    out.update(ok)
    out.update(
        employees=b["employees"] if b.get("employees") is not None else "",
        team_status="unknown"
        if b.get("employees") is None
        else "0 reported"
        if b["employees"] == 0
        else "known",
        employees_as_of=b.get("employees_as_of") or "",
        employees_basis=b.get("employees_basis") or "",
        name=safe_text(b["name"]),
        town=safe_text(b["town"]).title(),
        county=safe_text(b["county"] or b.get("gcounty") or "").title(),
        region=(b.get("region") or "").title(),
        trade=b["trade"],
        confidence=b["confidence"],
        website=safe_text(b.get("website", "")),
        web_review=b.get("web_result", "pending"),
        web_checked_on=b.get("web_date") or "",
        web_identity_match=b.get("web_match") or "",
        match_confidence=b["match_confidence"],
        miles=b.get("miles", ""),
        features=features,
        psi=b.get("psi", ""),
        problems="|".join(problems),
        sources=provenance(net, b, ok),
        aliases=b["aliases"],
        sic="|".join(filter(None, [b[f"s{i}"] for i in range(1, 5)])),
        status=b["status"],
    )
    scoring = b | ok
    if b.get("site_status") in {"no_site", "social_only"} and b.get("web_result") != "no_site_found":
        scoring["site_status"] = "unchecked"
    out.update(score(scoring, net.s.weights))
    if b.get("officers"):
        out["officers"] = b["officers"]
    return out


def batcher(cur: sqlite3.Cursor) -> Iterator[list[sqlite3.Row]]:
    while rows := cur.fetchmany(1000):
        yield rows


def size_order(x: Obj) -> int:
    # Unknown size and a reported zero do not establish the number of working owners.
    n = x.get("employees")
    return n if isinstance(n, int) and n > 0 else 2_147_483_647


def sortkey(x: Obj) -> tuple[int, int, str]:
    return -int(x["score"]), size_order(x), str(x["id"])


async def run(net: Net, q: Query) -> tuple[list[Obj], int]:
    db, s, m = net.db, net.s, net.m
    trades = taxonomy(s.trades_file)
    q.trade = canonical(q.trade, trades)
    ex = load(s.exclusions_file)
    if (q.prospects or q.confirmations is not None) and not q.qualified:
        raise Issue("review requires a qualified campaign")
    if q.radius is not None and (not q.near or q.radius <= 0):
        raise Issue("radius needs a postcode or district centre")
    if q.min_score < 0 or q.min_score > 100:
        raise Issue("score out of range", "use 0 to 100")
    if q.site and set(q.site.split(",")) - {
        "unchecked",
        "no_site",
        "social_only",
        "retired",
        "expired_ssl",
        "parked",
        "broken",
        "restricted",
        "unconfirmed",
        "confirmed",
    }:
        raise Issue("unknown site status", "see AGENT_USAGE.md")
    if q.channel and q.channel not in ("phone", "email", "post"):
        raise Issue("invalid channel")
    if q.spool:
        db.execute(
            "CREATE TEMP TABLE output_rows(id TEXT PRIMARY KEY,score INTEGER,team_order INTEGER,payload TEXT,osm INTEGER)"
        )
        db.execute("CREATE INDEX temp.output_sort ON output_rows(score DESC,team_order,id)")
    if meta(db, "ingesting"):
        raise Issue("snapshot is incomplete", "resume the same input file")
    online = q.online and s.online
    if online:
        local_only = q.prospects and not s.ch_key
        net.check("web" if local_only else "ch")
        if not local_only and not q.ids and not q.pending:
            sync_result = await ch.sync(net, trade=q.trade)
            if sync_result["changed"] and indexed(db):
                from .sources.osm import relink

                relink(db)
        if q.officers or q.refresh:
            for id in q.ids:
                if id.startswith("ch:") and not suppressed(db, {"id": id}):
                    await ch.profile(net, id, q.officers)
    if not indexed(db):
        if not db.execute("SELECT 1 FROM business LIMIT 1").fetchone():
            return [], 0
        indexes(db)
    centre = None
    if q.radius is not None:
        if online:
            await fill(net, [q.near])
        centre = geo(db, q.near, s.ttl["postcodes"])
        if centre is None or (compact(q.near).startswith("BT") and not s.ni_licensed):
            raise Issue(
                "no licensed coordinates for centre",
                "supply cached geodata or configure postcode lookup",
            )
    if (q.channel or q.qualified) and not s.lia_approved and not online and not q.prospects:
        return [], 0
    query, args = sql_candidates(net, q)
    has_osm = bool(db.execute("SELECT 1 FROM osm LIMIT 1").fetchone())
    blocked = {x[0] for x in db.execute("SELECT token FROM suppress")}
    ranked: list[Obj] = []
    shortlist: dict[str, Obj] = {}
    clues: Clues | None = None
    matched = processed = 0

    async def inspect(b: Obj) -> None:
        data = await enrich(net, b)
        data["mx_at"] = now()
        save_audit(net, b, data)
        m.new += 1

    from .website_links import PendingLinks

    pending_links = PendingLinks(db) if q.qualified else None
    for chunk in batcher(db.execute(query, args)):
        group = []
        for raw in chunk:
            if q.confirmations is not None and raw["id"] not in q.confirmations:
                continue
            b = assemble(db, raw, has_osm)
            if pending_links and pending_links.contains(b):
                continue
            if not eligible(b, ex) or (q.uncontacted and b.get("stage")) or suppressed(db, b, blocked):
                continue
            if q.qualified:
                if b.get("map_conflict"):
                    continue
                # Avoid spending the website check budget on map entries already
                # ineligible for a no-site campaign. Keep social pages for review.
                if b.get("map_evidence") and any(root(v) not in SOCIAL for v in b["websites"]):
                    continue
                if b["employees"] is not None and b["employees"] > s.max_employees:
                    continue
                # A no-site lead needs an independent published contact, even after refresh.
                if not b["phones"] and not b["emails"]:
                    continue
            if q.pending and b.get("expires", 0) and b["expires"] > now():
                continue
            if (b["pc"].startswith("BT") and not s.ni_licensed) or (
                b["gstamp"] and b["gstamp"] <= now() - 86400 * s.ttl["postcodes"]
            ):
                b.update(glat=None, glon=None, region="", gcounty="", admin="", gsrc="")
            if q.county and b["county"] and q.county.upper() != b["county"] and not b["gcounty"]:
                continue
            group.append(b)
        if (centre or q.region or q.county) and online:
            todo = [
                b
                for b in group
                if b["pc"]
                and (not b["gstamp"] or b["gstamp"] < now() - 86400 * s.ttl["postcodes"])
                and not b["id"].startswith("ov:")
                and (centre or q.region or not b["county"])
            ]
            if todo:
                await fill(net, [b["pc"] for b in todo])
                for b in todo:
                    if b["pc"].startswith("BT") and not s.ni_licensed:
                        continue
                    b.update(
                        one(
                            db,
                            "SELECT lat AS glat,lon AS glon,region,county AS gcounty,district AS admin,stamp AS gstamp,src AS gsrc FROM geo WHERE pc=?",
                            b["pc"],
                        )
                    )
        selected = []
        work = []
        for b in group:
            if b.get("directory"):
                b["region"] = b["directory"]["region"]
            if b["id"].startswith("ov:"):
                b["region"] = "LONDON"
            if q.region and not b["region"]:
                m.partial.add("missing_region")
            if (
                q.region
                and ("LONDON" if q.region.upper() == "GREATER LONDON" else q.region.upper())
                != b["region"]
            ):
                continue
            if q.county and q.county.upper() not in (b["county"], b["gcounty"], b["admin"]):
                continue
            if centre and q.radius:
                a = b["lat"] if b["lat"] is not None else b["glat"]
                z = b["lon"] if b["lon"] is not None else b["glon"]
                if a is None or z is None:
                    m.partial.add("missing_coordinates")
                    continue
                miles = distance(*centre, a, z)
                if miles > q.radius:
                    continue
                b["miles"] = round(miles, 2)
            cached = bool(b.get("expires") and b["expires"] > now())
            if (
                q.qualified
                and b["site_status"] == "social_only"
                and not b.get("independent_site_checked")
            ):
                cached = False
            if cached:
                m.hits += 1
                if (
                    b.get("emails")
                    and int(b.get("mx_at") or b["audited"]) + s.ttl["dns"] * 86400 <= now()
                ):
                    b["mx"] = []
                    if online:
                        from .enrich.website_finder import dns_lookup

                        for a in b["emails"]:
                            try:
                                if await dns_lookup(net, a.split("@")[-1], "MX"):
                                    b["mx"].append(a)
                            except LookupError:
                                continue
                        b["mx_at"] = now()
                        b["payload"] = json.dumps(
                            json.loads(b["payload"]) | {"mx": b["mx"], "mx_at": b["mx_at"]}
                        )
                        db.execute("UPDATE findings SET payload=? WHERE id=?", (b["payload"], b["id"]))
            elif online and not (q.officers or q.refresh):
                if processed < min(s.max_sites, q.limit if q.pending else s.max_sites):
                    processed += 1
                    work.append(inspect(b))
                elif q.pending:
                    continue
                else:
                    m.partial.add("site_limit")
            selected.append(b)
        if work:
            await asyncio.gather(*work)
        scores = []
        for b in selected:
            if suppressed(db, b, blocked):
                continue
            b["trade"], b["confidence"] = infer(b, trades)
            if q.trade and q.trade != b["trade"]:
                continue
            if b["trade"] == "unknown" and not (q.ids or q.pending):
                continue
            if q.officers:
                info = one(
                    db,
                    "SELECT items,src,stamp FROM officers WHERE id=? AND stamp>?",
                    b["id"],
                    now() - 86400 * s.ttl["ch"],
                )
                if info:
                    b["officers"] = json.loads(info["items"])
                    b["officer_origin"] = ["ch-officers", info["src"], when(info["stamp"])]
            if b.get("web_decision"):
                if clues is None:
                    clues = Clues(db)
                clues.inspect(b)
            b["web_result"] = web_state(b, s.ttl["negative"])
            if (
                b.get("directory")
                and b["web_result"] == "no_site_found"
                and b["site_status"] == "unchecked"
                and not b.get("payload")
            ):
                b["site_status"] = "no_site"
            if b["web_result"] == "found":
                b["site_status"] = "confirmed"
                b["website"] = b["web_ref"]
            if q.qualified:
                from .enrich.website_finder import qualifies_without_site

                if not qualifies_without_site(b):
                    if (
                        q.prospects
                        and not online
                        and b["web_result"] == "no_site_found"
                        and b["site_status"] == "unchecked"
                    ):
                        m.missing_audit += 1
                    continue
                if b["web_result"] != "no_site_found":
                    m.needs_web_review += 1
                    continue
            pool = q.call_pool
            evidence: dict[str, str] = {}
            if q.confirmations is not None:
                from .evidence import links

                # Only use individually matched lines, including when a previous screening exists.
                evidence = links(b, q.confirmations[b["id"]], s.ttl["negative"])
                pool = set(evidence) if pool is None else set(evidence) & pool
            item = public(net, b, ex["agents"], pool)
            if q.spool and q.qualified and item["call_ok"] and (q.split_books or not q.prospects):
                from .prospects import screen_state

                proven = [p for p in b["phones"] if pool is None or p in pool]
                clear, pending, _ = screen_state(net, proven)
                item["verified_lines"] = {p: evidence.get(p, "") for p in clear if p not in pending}
            if q.prospects or q.confirmations is not None:
                from .prospects import apply_review

                if not apply_review(
                    net,
                    b,
                    item,
                    q.prospects,
                    q.confirmations,
                    private=q.spool,
                    evidence=evidence,
                    screening_scope=q.screening_scope,
                    split_books=q.split_books,
                ):
                    continue
            if (
                q.qualified
                and not item["call_ok"]
                and item["phone_status"] == "screen_required"
                and not online
            ):
                m.needs_screening += 1
            if not q.prospects:
                scores.append((b["id"], b["trade"], b["confidence"], item["score"], now()))
            if (
                item["score"] < q.min_score
                or (q.qualified and not q.prospects and not (item["call_ok"] or item["email_ok"]))
                or (q.channel and q.channel not in item["channels"].split("|"))
                or (q.site and item["site_status"] not in q.site.split(","))
            ):
                continue
            matched += 1
            ranked.append(item)
            if online and s.psi_shortlist and item["website"]:
                shortlist[item["id"]] = b
        if scores:
            with tx(db):
                db.executemany(
                    "INSERT INTO scores VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET trade=excluded.trade,confidence=excluded.confidence,score=excluded.score,stamp=excluded.stamp WHERE scores.score<>excluded.score OR scores.trade<>excluded.trade OR scores.confidence<>excluded.confidence",
                    scores,
                )
        if q.spool and ranked:
            with tx(db):
                db.executemany(
                    "INSERT INTO output_rows VALUES(?,?,?,?,?)",
                    [
                        (
                            r["id"],
                            r["score"],
                            size_order(r),
                            json.dumps(r, ensure_ascii=False, separators=(",", ":")),
                            map_flags(r),
                        )
                        for r in ranked
                    ],
                )
            ranked.clear()
        if len(ranked) > q.limit:
            ranked = sorted(ranked, key=sortkey)[: q.limit]
            shortlist = {r["id"]: shortlist[r["id"]] for r in ranked if r["id"] in shortlist}
        if q.pending and processed >= min(s.max_sites, q.limit):
            break
    ranked.sort(key=sortkey)
    if online and s.psi_shortlist and s.psi_key:
        checked = 0
        for item in ranked:
            if checked >= s.psi_shortlist:
                break
            if item["id"] not in shortlist:
                continue
            checked += 1
            b = shortlist[item["id"]]
            value = await mobile(net, item["website"])
            if value is not None and value != b.get("psi"):
                data = json.loads(b["payload"]) | {"psi": value, "psi_at": now()}
                db.execute("UPDATE findings SET payload=? WHERE id=?", (json.dumps(data), b["id"]))
                apply(b, data)
                item.update(public(net, b, ex["agents"]))
                db.execute("UPDATE scores SET score=? WHERE id=?", (item["score"], item["id"]))
        ranked.sort(key=sortkey)
    return ranked, matched
