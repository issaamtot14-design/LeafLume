"""Import operator-reviewed business listings without granting any contact permission."""

import csv
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from ..cache import digest
from ..compliance import COMPANY, remember, suppressed
from ..config import Issue, load
from ..db import indexes, meta, now, one, source, tx
from ..engine import Query, assemble, sql_candidates
from ..enrich.contacts import PHONE, emails, phone, root
from ..enrich.match import normal
from ..enrich.trade import eligible, infer, taxonomy
from ..enrich.website_finder import SOCIAL
from ..evidence import clean, listing_reference, reference
from ..models import Obj, compact, district
from ..net import Net
from ..output import cell
from ..restrictions import no_calls
from ..site_review import INPUT, MATCHES, Clues, check, signature, today, valid_url

COLUMNS = (
    "business",
    "company_number",
    "company_type",
    "company_status",
    "register_url",
    "listing_url",
    "trading_names",
    "town",
    "region",
    "postcode",
    "trade",
    "coverage_url",
    "coverage_note",
    "phones",
    "emails",
    *INPUT,
    "missing_evidence",
)
REPORT = ("record", "business", "id", "decision", "reason", "checked_on")
REGISTERED_TYPES = COMPANY | {"limited partnership", "limited-partnership"}
LISTED_TYPES = REGISTERED_TYPES | {"sole trader", "partnership", "unconfirmed", "unknown", ""}
COMPANY_NUMBER = re.compile(r"(?:[A-Z]{2}\d{6}|\d{8})")


class Decision(Exception):
    def __init__(self, outcome: str, reason: str, blocked: Obj | None = None):
        self.outcome = outcome
        self.reason = reason
        self.blocked = blocked


def parts(value: str) -> list[str]:
    return [v.strip() for v in value.split("|") if v.strip()]


def identifier(row: dict[str, str]) -> str:
    number = row["company_number"].upper()
    if number:
        return "ch:" + number if COMPANY_NUMBER.fullmatch(number) and number != "00000000" else ""
    listing = row["listing_url"]
    return "dir:" + digest(listing) if listing_reference(listing) else ""


def validate(row: dict[str, str], n: Net) -> Obj:
    number = row["company_number"].upper()
    ident = identifier(row)
    form = row["company_type"].lower()
    missing = []
    if not clean(row["business"]):
        missing.append("valid business name")
    if number and not ident:
        missing.append("valid UK company number")
    register = (
        "https://find-and-update.company-information.service.gov.uk/company/" + number if number else ""
    )
    if row["register_url"].rstrip("/") != register:
        missing.append("matching Companies House overview URL")
    if form not in (REGISTERED_TYPES if number else LISTED_TYPES):
        missing.append("supported legal form")
    if row["company_status"].lower() != "active":
        missing.append("active business status")
    for field in ("listing_url", "coverage_url", "evidence_url"):
        check_link = reference if field == "evidence_url" else listing_reference
        if not check_link(row[field]):
            missing.append("valid public " + field)
    if not clean(row["coverage_note"], 400) or len(row["coverage_note"]) < 12:
        missing.append("specific trade and service-area evidence")
    if row["trade"] not in taxonomy(n.s.trades_file):
        missing.append("supported trade")
    if not clean(row["town"]) or not clean(row["region"]):
        missing.append("verified trading town and region")
    if row["postcode"] and not re.fullmatch(
        r"[A-Z]{1,2}\d[A-Z0-9]?\d[A-Z]{2}", compact(row["postcode"])
    ):
        missing.append("valid postcode")
    names = parts(row["trading_names"])
    if not all(clean(name) for name in names):
        missing.append("valid trading names")
    numbers = parts(row["phones"])
    addresses = parts(row["emails"])
    if not all(PHONE.fullmatch(p) and phone(p) for p in numbers):
        missing.append("valid published UK numbers")
    if not all(emails(a) == [a.lower()] for a in addresses):
        missing.append("valid published email addresses")
    if not numbers and not addresses:
        missing.append("published business phone or email")
    elif not number and not numbers:
        missing.append("published business phone for a listing without a registration")
    try:
        age = (today() - date.fromisoformat(row["checked_on"])).days
    except ValueError:
        age = -1
    if not 0 <= age < n.s.ttl["negative"]:
        missing.append("current UTC review date")
    if row["decision"] != "no_site_found":
        missing.append("resolved standalone website check")
    if row["identity_match"] not in MATCHES or (
        not number and row["identity_match"] == "company_number"
    ):
        missing.append("supported identity match")
    for flag in ("name_location_checked", "trading_names_checked", "clues_resolved"):
        if row[flag] != "yes":
            missing.append(flag)
    if len(row["review_note"]) < 12 or not clean(row["review_note"], 400):
        missing.append("specific website review note")
    if row["missing_evidence"]:
        reason = row["missing_evidence"] if clean(row["missing_evidence"], 500) else "reviewer hold"
        if row["decision"] == "uncertain":
            raise Decision("held", reason)
        missing.insert(0, reason)
    if (
        row["decision"] == "found"
        and valid_url(row["evidence_url"], True)
        and row["identity_match"] in MATCHES
    ):
        raise Decision("excluded", "identified standalone website")
    if row["company_status"].lower() in {"dissolved", "liquidation", "inactive"}:
        raise Decision("excluded", "inactive registered company")
    if missing:
        raise Decision("held", " | ".join(missing))
    return {
        "id": ident,
        "kind": form or "unconfirmed",
        "name": row["business"],
        "phones": sorted({phone(p) for p in numbers}),
        "emails": sorted({a.lower() for a in addresses}),
        "trading_names": sorted(set(names)),
    }


def import_row(n: Net, row: dict[str, str], clues: Clues) -> None:
    candidate = validate(row, n)
    db = n.db
    key = candidate["id"]
    listing = row["listing_url"]
    stamp = row["checked_on"]
    if suppressed(db, candidate):
        raise Decision("excluded", "permanent suppression", candidate)
    if no_calls(db, candidate):
        raise Decision("excluded", "contact restriction")
    old = one(db, "SELECT * FROM directory WHERE id=?", key)
    linked = one(db, "SELECT id FROM directory WHERE listing=?", listing)
    if linked and linked["id"] != key:
        raise Decision("held", "listing already attributed to another business")
    existing = one(db, "SELECT * FROM business WHERE id=?", key)
    if existing:
        if registered_name(existing["name"]) != registered_name(candidate["name"]):
            raise Decision("held", "business name conflicts with existing identity")
        if existing["status"] != "active":
            raise Decision("excluded", "existing business is inactive")
    evidence = {
        "links": list(
            dict.fromkeys(
                row[k] for k in ("listing_url", "register_url", "coverage_url", "evidence_url") if row[k]
            )
        ),
        "checked_on": stamp,
        "trading_names": candidate["trading_names"],
        "trade": row["trade"],
        "region": "LONDON" if row["region"].upper() == "GREATER LONDON" else row["region"].upper(),
        "town": row["town"].upper(),
        "postcode": compact(row["postcode"]),
        "coverage_note": row["coverage_note"],
    }
    if row.get("map_id"):
        evidence["map_id"] = row["map_id"]
    if row["coverage_url"] == listing:
        evidence["phone_listing"] = listing
    contacts = (json.dumps(candidate["phones"]), json.dumps(candidate["emails"]))
    if old:
        if old["listing"] != listing:
            raise Decision("duplicate", "same company, different listing. Reconcile evidence by ID")
        if stamp < old["checked_on"]:
            raise Decision("held", "older than saved directory review")
        prior = one(db, "SELECT * FROM website_reviews WHERE id=?", key)
        if (
            stamp == old["checked_on"]
            and contacts == (old["phones"], old["emails"])
            and evidence == json.loads(old["evidence"])
            and prior.get("note") == row["review_note"]
            and prior.get("decision") == row["decision"]
            and prior.get("identity_match") == row["identity_match"]
        ):
            raise Decision("duplicate", "directory evidence already imported")
    pc = compact(row["postcode"])
    names = {normal(name) for name in [candidate["name"], *candidate["trading_names"]]}
    for other in db.execute(
        """SELECT b.id,b.name,b.pc,d.phones,d.evidence FROM business b JOIN directory d USING(id)
           WHERE b.id<>?""",
        (key,),
    ):
        other_evidence = json.loads(other["evidence"])
        other_names = {normal(name) for name in [other["name"], *other_evidence["trading_names"]]}
        if names & other_names and (
            (pc and pc == (other_evidence.get("postcode") or other["pc"]))
            or set(candidate["phones"]).intersection(json.loads(other["phones"]))
        ):
            raise Decision("held", "resolve possible directory duplicate " + other["id"])
    map_id = row.get("map_id", "")
    if map_id:
        mapped = one(
            db,
            """SELECT b.name,b.pc,o.phone,o.matched FROM overture v
            JOIN business b USING(id) JOIN osm o USING(id) WHERE v.id=? AND v.trade=?""",
            map_id,
            row["trade"],
        )
        if (
            not mapped
            or mapped["matched"] not in ("", key)
            or normal(mapped["name"]) not in names
            or not pc
            or pc != mapped["pc"]
            or not set(candidate["phones"]).intersection(mapped["phone"].split("|"))
        ):
            raise Decision("held", "map link requires agreeing names, postcode and published phone")
    for other in db.execute(
        """SELECT b.id,b.name,b.pc,o.phone,o.matched FROM business b
                JOIN osm o ON o.id=b.id WHERE o.matched<>?""",
        (key,),
    ):
        if other["id"] == map_id:
            continue
        if normal(other["name"]) in names and (
            (pc and pc == other["pc"])
            or set(candidate["phones"]).intersection(other["phone"].split("|"))
        ):
            raise Decision("held", "resolve possible map duplicate " + other["id"])
    if not existing:
        origin = source(
            db,
            "register-review" if row["register_url"] else "directory",
            row["register_url"] or listing,
            "directory:" + digest(row["register_url"] or listing),
        )
        db.execute(
            """INSERT INTO business VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                key,
                candidate["name"],
                candidate["kind"],
                "active",
                pc,
                district(pc),
                evidence["town"],
                "",
                "",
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
    db.execute(
        """INSERT INTO directory VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                  phones=excluded.phones,emails=excluded.emails,evidence=excluded.evidence,checked_on=excluded.checked_on""",
        (key, listing, *contacts, json.dumps(evidence), stamp),
    )
    if map_id:
        db.execute("UPDATE osm SET matched=?,confidence=1.0 WHERE id=?", (key, map_id))
    sql, args = sql_candidates(n, Query(ids=(key,)))
    record = db.execute(sql, args).fetchone()
    if not record:
        raise Decision("excluded", "inactive or restricted identity")
    b = assemble(db, record, True)
    if suppressed(db, b):
        raise Decision("excluded", "permanent suppression", b)
    if no_calls(db, b):
        raise Decision("excluded", "contact restriction")
    if not eligible(b, load(n.s.exclusions_file)):
        raise Decision("excluded", "business exclusion rule")
    if b["employees"] is not None and b["employees"] > n.s.max_employees:
        raise Decision("excluded", "employee limit exceeded")
    if infer(b, taxonomy(n.s.trades_file))[0] != row["trade"]:
        raise Decision("held", "trade conflicts with existing evidence")
    if b.get("web_decision") == "found" or any(root(w) not in SOCIAL for w in b["websites"]):
        raise Decision("held", "existing website evidence requires resolution")
    if b["payload"] and (
        b["site_status"] == "unchecked"
        or (b["site_status"] == "social_only" and not b.get("independent_site_checked"))
    ):
        raise Decision("held", "expired or incomplete automated finding requires resolution")
    clues.inspect(b)
    review = row | {
        "identity_key": signature(b),
        "prior_result": b["web_decision"] or "",
        "prior_date": b["web_date"] or "",
    }
    values = check(review, b, n.s.ttl["negative"])
    db.execute("REPLACE INTO website_reviews VALUES(?,?,?,?,?,?,?)", values)


def registered_name(name: str) -> str:
    return re.sub(r"\blimited$", "ltd", " ".join(name.casefold().split()).rstrip("."))


def withdraw(n: Net, row: dict[str, str], key: str, stamp: str) -> bool:
    """A fresh correction must not leave a previously accepted listing in the next export."""
    if not key or not stamp:
        return False
    try:
        if not 0 <= (today() - date.fromisoformat(stamp)).days < n.s.ttl["negative"]:
            return False
    except ValueError:
        return False
    prior = one(
        n.db,
        """SELECT b.name FROM directory d JOIN business b ON b.id=d.id
        JOIN website_reviews w ON w.id=d.id WHERE d.id=? AND d.listing=? AND d.checked_on<=?
        AND w.checked_on<=? AND w.decision='no_site_found'""",
        key,
        row["listing_url"],
        stamp,
        stamp,
    )
    if not prior or registered_name(prior["name"]) != registered_name(row["business"]):
        return False
    n.db.execute("DELETE FROM directory WHERE id=?", (key,))
    found = (
        row["decision"] == "found"
        and valid_url(row["evidence_url"], True)
        and row["identity_match"] in MATCHES
    )
    n.db.execute(
        """UPDATE website_reviews SET decision=?,checked_on=?,evidence_url=?,identity_match=?,note=?
        WHERE id=?""",
        (
            "found" if found else "uncertain",
            stamp,
            row["evidence_url"] if found else "",
            row["identity_match"] if found else "",
            "Directory evidence withdrawn. Recheck source.",
            key,
        ),
    )
    return True


def ingest(n: Net, file: Path, report: Path) -> Obj:
    if meta(n.db, "ingesting"):
        raise Issue("register incomplete", "finish the active import first")
    if report.suffix.lower() != ".csv" or report.exists():
        raise Issue("choose a new CSV report path")
    indexes(n.db)
    counts: Counter[str] = Counter()
    with file.open(encoding="utf-8-sig", newline="") as src, tx(n.db):
        reader = csv.DictReader(src, strict=True)
        if not reader.fieldnames or sorted(reader.fieldnames) not in (
            sorted(COLUMNS),
            sorted((*COLUMNS, "map_id")),
        ):
            raise Issue("invalid directory header", "use the directory CSV columns in README")
        clues = Clues(n.db)
        results = []
        for i, raw in enumerate(reader, 2):
            if None in raw or None in raw.values():
                raise Issue(f"malformed directory record {i}")
            row = {k: v.strip() for k, v in raw.items()}
            outcome, reason = "imported", "independent identity and per-line review required"
            try:
                with tx(n.db):
                    import_row(n, row, clues)
            except Decision as decision:
                outcome, reason = decision.outcome, decision.reason
                if decision.blocked:
                    # The per-row rollback must not forget an existing objection.
                    remember(n.db, decision.blocked)
            except Issue as issue:
                outcome, reason = "held", str(issue)
            counts[outcome] += 1
            key = identifier(row)
            name = row["business"] if clean(row["business"]) else ""
            stamp = row["checked_on"] if re.fullmatch(r"\d{4}-\d\d-\d\d", row["checked_on"]) else ""
            if outcome in {"held", "excluded"} and withdraw(n, row, key, stamp):
                reason += " | previous directory evidence withdrawn"
            results.append((str(i), name, key, outcome, reason, stamp))
        report.parent.mkdir(parents=True, exist_ok=True)
        with report.open("x", encoding="utf-8-sig", newline="") as dest:
            writer = csv.writer(dest)
            writer.writerow(REPORT)
            writer.writerows([cell(v) for v in item] for item in results)
    return {key: counts[key] for key in ("imported", "held", "excluded", "duplicate")}
