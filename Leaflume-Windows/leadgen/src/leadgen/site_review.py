"""Independent website evidence. This module never makes network requests."""

import csv
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .cache import digest
from .compliance import FREE, suppressed
from .config import Issue, load
from .db import indexes, meta, tx
from .enrich.contacts import EMAIL, PHONE, hostname, root, safe_text
from .enrich.match import normal
from .enrich.trade import canonical, eligible, infer, taxonomy
from .enrich.website_finder import SOCIAL, blocked
from .enrich.website_finder import candidates as domain_guesses
from .models import Obj
from .net import Net
from .output import cell

DECISIONS = ("found", "no_site_found", "uncertain")
MATCHES = {"name_phone", "name_postcode", "name_address", "company_number"}
INPUT = (
    "decision",
    "identity_match",
    "evidence_url",
    "name_location_checked",
    "trading_names_checked",
    "clues_resolved",
    "checked_on",
    "review_note",
)
FIELDS = (
    "id",
    "identity_key",
    "name",
    "trading_names",
    "trade",
    "town",
    "district",
    "automatic_check",
    "domain_clues",
    "flags",
    "prior_result",
    "prior_date",
    "prior_evidence",
    *INPUT,
)
GENERIC = FREE | {
    "outlook.co.uk",
    "msn.com",
    "hotmail.co.uk",
    "yahoo.co.uk",
    "me.com",
    "btopenworld.com",
    "sky.com",
    "virginmedia.com",
    "ymail.com",
    "live.com",
    "outlook.live.com",
    "aol.co.uk",
    "protonmail.com",
    "talktalk.net",
}


def today() -> date:
    return datetime.now(UTC).date()


def signature(b: Obj) -> str:
    """Tie a web decision to the business rather than an export position."""
    identity = [b.get(k) for k in ("id", "name", "pc", "town", "address", "status")]
    identity.extend(
        sorted(set(b.get(k, []))) for k in ("phones", "emails", "websites", "aliases", "trading_names")
    )
    identity.append(
        sorted((x["id"], x["release"], x["issues"], x["state"]) for x in b.get("map_evidence", []))
    )
    identity.append(b.get("domain_hints", []))
    if b.get("directory"):
        identity.extend((b["directory"], b["kind"]))
    current = digest(json.dumps(identity, ensure_ascii=True, separators=(",", ":")))
    # Keep the verified review only if the exact remaining fields still match after phone erasure.
    # No phone digits are stored here. A changed email, address, site or linked record breaks the match.
    if not b.get("phones") and b.get("clean_identity") == current and b.get("old_identity"):
        return str(b["old_identity"])
    return current


def state(b: Obj, days: int) -> str:
    previous = b.get("web_decision")
    if not previous:
        return "pending"
    if b.get("web_key") != signature(b):
        return "changed"
    age = (today() - date.fromisoformat(b["web_date"])).days
    if d := b.get("directory"):
        if not 0 <= (today() - date.fromisoformat(d["checked_on"])).days < days:
            return "expired"
    if not 0 <= age < days:
        return "expired"
    return str(previous)


def name_key(name: str) -> str:
    return normal(name).replace(" ", "")


class Clues:
    """Look for independently recorded domains, without treating namesakes as matches."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.by_name: dict[str, set[str]] = defaultdict(set)
        self.by_phone: dict[str, set[str]] = defaultdict(set)
        self.sites: set[str] = set()
        for row in db.execute("""SELECT b.name,o.website,o.phone FROM osm o
             JOIN business b ON b.id=o.id WHERE b.status<>'absent'"""):
            name, website, phones = row
            self.add(name, website, phones.split("|"))
        for row in db.execute("""SELECT b.name,f.payload FROM findings f JOIN business b ON f.id=b.id
                  WHERE b.status='active' AND json_extract(f.payload,'$.website') IS NOT NULL"""):
            data = json.loads(row[1])
            self.add(row[0], data["website"], data.get("phones", []))

    def add(self, name: str, site: str, phones: list[str]) -> None:
        domain = hostname(site or "")
        if not domain or blocked(domain):
            return
        self.sites.add(domain.removeprefix("www."))
        key = name_key(name)
        if len(key) >= 4:
            self.by_name[key].add(domain)
        for p in phones:
            if p:
                self.by_phone[p].add(domain)

    def inspect(self, b: Obj) -> tuple[list[str], list[str]]:
        flags = set()
        domains = set()
        for n in [b["name"], *b.get("trading_names", [])]:
            # Only compare generated names against domains actually observed locally.
            recorded = self.sites.intersection(domain_guesses(n))
            if recorded:
                flags.add("domain_name")
                domains.update(recorded)
            matches = self.by_name.get(name_key(n))
            if matches:
                flags.add("similar_name")
                domains.update(matches)
        for p in b["phones"]:
            matches = self.by_phone.get(p)
            if matches:
                flags.add("shared_phone")
                domains.update(matches)
        for addr in b["emails"]:
            h = hostname(addr.split("@")[-1])
            if h and h not in GENERIC and not blocked(h):
                flags.add("email_domain")
                domains.add(h)
        if any(root(site) in SOCIAL for site in b["websites"]):
            flags.add("social_profile")
        for info in b.get("map_evidence", []):
            flags.update(filter(None, info["issues"].split("|")))
        b["domain_hints"] = sorted(domains)
        return sorted(domains), sorted(flags)


def candidates(
    n: Net, trade: str = "", region: str = "", town: str = "", ids: tuple[str, ...] = ()
) -> Iterator[Obj]:
    from .engine import Query, assemble, sql_candidates

    if meta(n.db, "ingesting"):
        raise Issue("register incomplete", "finish the active import first")
    if not n.db.execute("SELECT 1 FROM business LIMIT 1").fetchone():
        return
    indexes(n.db)
    ex = load(n.s.exclusions_file)
    trades = taxonomy(n.s.trades_file)
    trade = canonical(trade, trades)
    blocked_ids = {r[0] for r in n.db.execute("SELECT token FROM suppress")}
    has_maps = bool(n.db.execute("SELECT 1 FROM osm LIMIT 1").fetchone())
    region = region.strip().upper()
    if region == "GREATER LONDON":
        region = "LONDON"
    # Candidate records must have an independent published contact source.
    q = Query(trade=trade, town=town, channel="phone", ids=ids)
    sql, args = sql_candidates(n, q)
    for row in n.db.execute(sql + " ORDER BY b.id", args):
        b = assemble(n.db, row, has_maps)
        if not eligible(b, ex) or suppressed(n.db, b, blocked_ids):
            continue
        if not b["phones"] and not b["emails"]:
            continue
        if b["employees"] is not None and b["employees"] > n.s.max_employees:
            continue
        if region and b.get("region") != region:
            continue
        inferred, _ = infer(b, trades)
        if trade and inferred != trade:
            continue
        if inferred == "unknown":
            continue
        if b.get("website") or any(root(w) not in SOCIAL for w in b["websites"]):
            continue
        if b["site_status"] == "confirmed":
            continue
        b["trade"] = inferred
        yield b


def review_rows(
    n: Net, trade: str, region: str, town: str, stats: Obj
) -> Iterator[tuple[Obj, str, dict[str, str]]]:
    """Use one set of clues and the same eligibility rules for both review formats."""
    stats.update(
        {
            "candidates": 0,
            "domain_clues": 0,
            "automatic_conflicts": 0,
            **{k: 0 for k in ("pending", "expired", "changed", *DECISIONS)},
            "queued": 0,
        }
    )
    clues = Clues(n.db)
    for b in candidates(n, trade, region, town):
        domains, flags = clues.inspect(b)
        current = state(b, n.s.ttl["negative"])
        stats["candidates"] += 1
        stats[current] += 1
        stats["domain_clues"] += int(bool(domains))
        if b.get("map_conflict") or b["site_status"] not in {"unchecked", "no_site", "social_only"}:
            stats["automatic_conflicts"] += 1
            flags.append("automatic_conflict")
        values = (
            b["id"],
            signature(b),
            safe_text(b["name"]),
            safe_text(" | ".join(sorted(set(b.get("trading_names", []))))),
            b["trade"],
            safe_text(b["town"]),
            safe_text(b["district"]),
            b["site_status"],
            safe_text("|".join(domains)),
            "|".join(flags),
            b.get("web_decision") or "",
            b.get("web_date") or "",
            b.get("web_ref") or "",
            *[""] * len(INPUT),
        )
        yield b, current, dict(zip(FIELDS, map(cell, values), strict=True))
    stats["attribution"] = (
        "© OpenStreetMap contributors, ODbL / Overture Maps Places, https://docs.overturemaps.org/attribution/"
    )


def write_rows(dest: Path, rows: list[dict[str, str]]) -> None:
    with dest.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def queue(
    n: Net,
    trade: str,
    region: str,
    town: str,
    dest: Path | None,
    include_reviewed: bool,
    uncertain_only: bool = False,
) -> Obj:
    if uncertain_only and include_reviewed:
        raise Issue("choose either --uncertain-only or --include-reviewed")
    if dest and (dest.suffix.lower() != ".csv" or dest.exists()):
        raise Issue("choose an unused CSV filename", "use --review-file work/sites.csv")
    stats: Obj = {}
    rows = []
    for _, current, row in review_rows(n, trade, region, town, stats):
        if uncertain_only:
            if current != "uncertain":
                continue
        elif current in DECISIONS and not include_reviewed:
            continue
        stats["queued"] += 1
        if dest:
            rows.append(row)
    if dest:
        dest.parent.mkdir(exist_ok=True, parents=True)
        write_rows(dest, rows)
    return stats


def valid_url(url: str, found: bool) -> bool:
    try:
        parts = urlsplit(url)
        host = hostname(url)
        if not (
            url.startswith(("https://", "http://"))
            and host
            and parts.hostname
            and parts.netloc.lower() == host
        ):
            return False
        if found and (
            blocked(host)
            or root(host)
            in {
                "cylex-uk.co.uk",
                "thomsonlocal.com",
                "yellowtom.co.uk",
                "localroofer.directory",
                "trustatrader.com",
                "checkatrade.com",
                "gov.uk",
                "192.com",
                "myjobquote.co.uk",
            }
        ):
            return False
        if parts.query or parts.fragment or len(url) > 380:
            return False
        if any(c.isspace() or c in "\\@" for c in unquote(url)):
            return False
        return not PHONE.search(unquote(url)) and not EMAIL.search(unquote(url))
    except ValueError:
        return False


def check(row: dict[str, str], b: Obj, days: int) -> tuple[str, ...]:
    decision, match, url, base, aliases, resolve, stamp, note = (row[x].strip() for x in INPUT)
    try:
        age = (today() - date.fromisoformat(stamp)).days
    except ValueError:
        age = -1
    if not 0 <= age < days or not re.fullmatch(r"\d{4}-\d\d-\d\d", stamp):
        raise Issue(
            "website review date is missing, expired or in the future",
            "recheck and use YYYY-MM-DD in UTC",
        )
    if b.get("web_date") and stamp < b["web_date"]:
        raise Issue("older evidence than the current decision", "export a fresh queue")
    if row["identity_key"] != signature(b):
        raise Issue("business details changed", "export a fresh queue and recheck this business")
    if row.get("prior_result", "") != (b.get("web_decision") or "") or row.get("prior_date", "") != (
        b.get("web_date") or ""
    ):
        raise Issue("website decision changed since export", "export a fresh queue")
    if (
        decision not in DECISIONS
        or not 12 <= len(note) <= 400
        or safe_text(note) != note
        or "@" in note
        or "://" in note
    ):
        raise Issue(
            "invalid decision or review note", "record a specific reason without contact details"
        )
    if decision != "uncertain":
        if match not in MATCHES or (match == "company_number" and not b["id"].startswith("ch:")):
            raise Issue("insufficient identity evidence", "use a supported business match or uncertain")
        if match == "name_postcode" and not re.fullmatch(r"[A-Z]{1,2}\d[A-Z0-9]?\d[A-Z]{2}", b["pc"]):
            raise Issue("missing postcode evidence", "use another match or uncertain")
        if (match == "name_phone" and not b["phones"]) or (match == "name_address" and not b["address"]):
            raise Issue("missing identity evidence", "use another match or uncertain")
    elif match not in MATCHES | {"unresolved", ""}:
        raise Issue("invalid website match")
    if (url or decision != "uncertain") and not valid_url(url, decision == "found"):
        raise Issue(
            "invalid evidence URL", "use a public page without credentials, tracking or personal details"
        )
    if decision == "no_site_found":
        if (base, aliases, resolve) != ("yes", "yes", "yes"):
            raise Issue(
                "web checks incomplete", "check the name, location, trading names and all domain clues"
            )
        if b.get("map_conflict") or b["site_status"] not in {"unchecked", "no_site", "social_only"}:
            raise Issue("conflicting automated evidence", "resolve the conflict or mark uncertain")
    return b["id"], row["identity_key"], decision, match, url, stamp, note


def ingest(n: Net, file: Path) -> Obj:
    required = {"id", "identity_key", *INPUT}
    items: dict[str, dict[str, str]] = {}
    with file.open("r", encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        if (
            not rd.fieldnames
            or len(rd.fieldnames) != len(set(rd.fieldnames))
            or not required <= set(rd.fieldnames)
        ):
            raise Issue("invalid website review header", "start from the websites review CSV")
        for row in rd:
            if None in row or any(v is None for v in row.values()):
                raise Issue("malformed review CSV")
            if not any(row[k].strip() for k in INPUT):
                continue
            key = row["id"]
            if key in items or not key:
                raise Issue("missing or duplicate reviewed ID")
            items[key] = row
    if not items:
        raise Issue("no completed website reviews", "fill at least one review decision")
    indexes(n.db)
    keys = list(items)
    counts: Obj = {k: 0 for k in DECISIONS}
    with tx(n.db):
        clues = Clues(n.db)
        for start in range(0, len(keys), 400):
            batch = keys[start : start + 400]
            business = {b["id"]: b for b in candidates(n, ids=tuple(batch))}
            for key in batch:
                if key not in business:
                    raise Issue(
                        "unknown, linked, suppressed or ineligible ID", "refresh the website queue"
                    )
                clues.inspect(business[key])
                values = check(items[key], business[key], n.s.ttl["negative"])
                n.db.execute("REPLACE INTO website_reviews VALUES(?,?,?,?,?,?,?)", values)
                counts[values[2]] += 1
    return {"reviewed": len(items), **counts}


def compare(n: Net, key: str, url: str, text: str) -> Obj:
    """Check authorised text locally. Do not retain page text or reveal matched values."""
    b = next(candidates(n, ids=(key,)), None)
    if not b or b["id"] != key:
        raise Issue("record unavailable", "select a current ID from the website review queue")
    return compare_text(b, url, text)


def compare_text(b: Obj, url: str, text: str) -> Obj:
    from .enrich.contacts import phones

    key = b["id"]
    if not valid_url(url, True) or not text.strip() or len(text) > 100_000:
        raise Issue(
            "invalid first-party evidence",
            "use one public website URL and at most 100000 characters of approved text",
        )
    words = " " + normal(text) + " "
    variants = set([b["name"], *b["trading_names"]])
    for full in list(variants):
        # A descriptive suffix is common in listing titles. Require a second identity signal.
        brand = re.split(r"\s+(?:-|–|—|\|)\s+", full, maxsplit=1)[0]
        if len(normal(brand).split()) >= 2:
            variants.add(brand)
    name = any(len(k) >= 3 and (" " + k + " ") in words for k in (normal(x) for x in variants))
    same_phone = bool(set(b["phones"]).intersection(phones(text)))
    pc = b["pc"]
    same_pc = bool(
        re.fullmatch(r"[A-Z]{1,2}\d[A-Z0-9]?\d[A-Z]{2}", pc)
        and re.search(r"\b" + re.escape(pc[:-3]) + r"\s*" + re.escape(pc[-3:]) + r"\b", text, re.I)
    )
    addr = normal(b["address"])
    same_addr = len(addr) > 8 and " " + addr + " " in words
    same_number = bool(
        key.startswith("ch:") and re.search(r"\b" + re.escape(key[3:]) + r"\b", text, re.I)
    )
    checks = {
        "company_number": same_number,
        "name_phone": name and same_phone,
        "name_postcode": name and same_pc,
        "name_address": name and same_addr,
    }
    matches = [reason for reason, yes in checks.items() if yes]
    return dict(
        id=key,
        identity_matches=matches,
        name_matches=name,
        phone_matches=same_phone,
        postcode_matches=same_pc,
        decision="review_ownership" if matches else "unresolved",
        requires_review=True,
    )


MAX_INPUT = 4_000_000


def compare_many(n: Net, source: str, *, phone_links: bool = False) -> Obj:
    """Compare several approved excerpts in one local lookup. Never persist or echo them."""
    if len(source) > MAX_INPUT:
        raise Issue("excerpt input too large", "split into inputs of at most 4000000 characters")
    items: list[dict[str, str]] = []
    for i, line in enumerate(source.split("\n"), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            if (
                not isinstance(item, dict)
                or set(item) != {"id", "url", "text"}
                or not all(isinstance(v, str) and v.strip() for v in item.values())
            ):
                raise ValueError
        except (ValueError, RecursionError) as err:
            raise Issue(
                f"invalid page input at line {i}", "supply JSON lines with id, url and text"
            ) from err
        items.append(item)
    if not items:
        raise Issue("missing excerpts", "provide at least one JSON line")
    keys = list(dict.fromkeys(item["id"] for item in items))
    lookup = {
        b["id"]: b for i in range(0, len(keys), 400) for b in candidates(n, ids=tuple(keys[i : i + 400]))
    }
    output = []
    for position, item in enumerate(items, 1):
        b = lookup.get(item["id"])
        if phone_links:
            from .evidence import compare_listing
            from .restrictions import no_calls

            if not b or no_calls(n.db, b):
                output.append(dict(record=position, result="unavailable", phone_proof=""))
                continue
            try:
                match = compare_listing(b, item["url"], item["text"])
            except Issue:
                output.append(dict(record=position, result="invalid_evidence", phone_proof=""))
                continue
            output.append(dict(record=position, **match))
            continue
        if not b:
            raise Issue(f"record {position} is unavailable", "use a current website review ID")
        try:
            result = compare_text(b, item["url"], item["text"])
        except Issue as err:
            raise Issue(f"record {position} - {err}", err.fix) from err
        output.append(dict(record=position, **result))
    return dict(compared=len(items), results=output)
