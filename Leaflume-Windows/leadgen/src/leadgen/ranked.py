"""Route a lead to one contact list and the shared review file."""

import csv
import json
import re
import sqlite3
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from .config import Issue
from .enrich.contacts import PHONE
from .evidence import EMAIL_GENERAL
from .history import HISTORY
from .managed import track
from .models import Metrics, Obj, map_notice
from .output import cell

# Fixed allowlist prevents --fields, notes, provenance URLs, officer data or
# newly added enrichment fields from silently leaking into the review export.
REVIEW = (
    "id",
    "name",
    "trade",
    "town",
    "employees",
    "team_status",
    "employees_as_of",
    "employees_basis",
    "district",
    "county",
    "region",
    "miles",
    "site_status",
    "website",
    "problems",
    "psi",
    "audit_date_utc",
    "web_review",
    "web_checked_on",
    "web_identity_match",
    "angle",
    "reasons",
    "channels",
    "confidence",
    "match_confidence",
    "sic",
    "inc",
    "status",
    "kind",
    "stage",
)
PRIVATE = (
    "email",
    "email_kind",
    "email_ok",
    "phone",
    "phone_status",
    "call_ok",
    "address",
    "address_kind",
    "post_ok",
    "subscriber_type",
)
HEAD = ("rank", "priority", "score", "list")
COMMENTS = (
    "review_decision",
    "review_reason",
    "evidence_url",
    "reviewed_at_utc",
    "local_evidence",
    "next_step",
)


# Explicit allowlist shared by the research, ranked and final email-only exports.
EMAIL_COLUMNS = frozenset(
    HEAD
    + REVIEW
    + COMMENTS
    + EMAIL_GENERAL
    + HISTORY
    + (
        "email",
        "email_kind",
        "email_ok",
        "subscriber_type",
        "website_evidence",
        "website_note",
        "source",
        "source_credits",
        "team_source",
        "review_key",
    )
)
BARE_NUMBER = re.compile(r"(?<![a-zA-Z0-9])(?:44[ .()-]*)?[12378](?:[ .()-]*[0-9]){8,9}(?![a-zA-Z0-9])")


def email_columns(columns: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(k for k in columns if k in EMAIL_COLUMNS)


def email_values(row: Obj, columns: tuple[str, ...]) -> list[str]:
    if not row.get("email_ok") or not row.get("email") or row.get("phone") or row.get("call_ok"):
        raise Issue("invalid email-only export")
    out = []
    for k in columns:
        value = cell(row.get(k, ""))
        if k == "next_step":
            value = "Email only"
        elif k == "channels":
            value = "email"
        elif k not in {
            "id",
            "email",
            "review_key",
            "reviewed_at_utc",
            "audit_date_utc",
            "web_checked_on",
            "inc",
            "employees_as_of",
        }:
            value = BARE_NUMBER.sub("", PHONE.sub("", value)).strip()
        out.append(value)
    return out


def write_ranked(
    db: sqlite3.Connection,
    dest: Path,
    high_score: int,
    total: int,
    metrics: Metrics,
    start: float,
    *,
    reviewed: bool = False,
) -> int:
    """Order across all SQL batches, then apply a score threshold without imposing a LIMIT."""
    email_dest = dest.with_name(dest.stem + "-email-only.csv")
    review = dest.with_name(dest.stem + "-review.csv")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if any(path.is_dir() for path in (dest, email_dest, review)):
        raise Issue("invalid output path", "choose a CSV filename")
    count = high = 0
    positions = {"Phone": 0, "Email only": 0}
    osm = 0
    query = "SELECT payload,osm FROM output_rows ORDER BY score DESC,team_order,id"
    with ExitStack() as cleanup:
        with ExitStack() as files:
            paths = []
            writers = []
            for path in (dest, email_dest, review):
                stream = files.enter_context(
                    tempfile.NamedTemporaryFile(
                        mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False
                    )
                )
                tmp = Path(stream.name)
                cleanup.callback(tmp.unlink, missing_ok=True)
                paths.append((tmp, path))
                writers.append(csv.writer(stream, lineterminator="\r\n"))
            master, email_only, copy = writers
            extras = COMMENTS if reviewed else ()
            mail_fields = email_columns(HEAD + REVIEW + PRIVATE + extras)
            email_only.writerow(mail_fields)
            master.writerow(HEAD + REVIEW + PRIVATE + extras)
            copy.writerow(HEAD + REVIEW + COMMENTS)
            for payload, has_osm in db.execute(query):
                count += 1
                row = json.loads(payload)
                audit = row.get("sources", {}).get("audit")
                if audit:
                    row["audit_date_utc"] = audit[2]
                if row["call_ok"] and row["phone"]:
                    route = "Phone"
                    target = master
                elif row["email_ok"] and row["email"] and not row["phone"]:
                    route = "Email only"
                    target = email_only
                else:
                    raise Issue("missing channel eligibility", "repeat the eligibility check")
                positions[route] += 1
                priority = "High" if row["score"] >= high_score else "Standard"
                high += int(priority == "High")
                shared = [
                    positions[route],
                    priority,
                    row["score"],
                    route,
                    *(cell(row.get(k, "")) for k in REVIEW),
                ]
                if route == "Email only":
                    row.update(rank=positions[route], priority=priority, list=route)
                    target.writerow(email_values(row, mail_fields))
                else:
                    target.writerow([*shared, *(cell(row.get(k, "")) for k in PRIVATE + extras)])
                copy.writerow(shared + [cell(row.get(k, "")) for k in COMMENTS])
                osm |= int(has_osm)
            if count != total:
                raise Issue("incomplete ranked export", "retry the query")
        for tmp, path in paths:
            tmp.replace(path)
    track(db, dest, "ranked", high_score, osm)
    for path in (dest, email_dest, review):
        print(str(path).replace("\n", " ").replace("\r", " "))
    calls = " ".join(
        f"{k}={metrics.calls.get(k, 0)}"
        for k in ("ch", "psi", *sorted(set(metrics.calls) - {"ch", "psi"}))
    )
    note = map_notice(osm)
    if metrics.partial:
        note += " / partial=" + ",".join(sorted(metrics.partial))
    print(
        f"# {count} shown / {total} matched / {high} high / {count - high} standard / "
        f"{positions['Phone']} phone / {positions['Email only']} email-only / {metrics.needs_screening} need screening / {metrics.needs_web_review} need independent website review / "
        f"{metrics.new} new / cache {metrics.cached}% / {time.perf_counter() - start:.2f}s / api {calls}{note}"
    )
    return count
