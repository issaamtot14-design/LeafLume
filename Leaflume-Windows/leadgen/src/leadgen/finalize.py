"""Reconcile one operator return with independently reviewed, current local records."""

import csv
import json
import sys
import tempfile
from contextlib import ExitStack
from datetime import date
from pathlib import Path

from .cache import digest
from .config import Issue
from .db import one
from .delivery import publish, require_fresh, workbook
from .engine import Query, run
from .enrich.contacts import phone, safe_text
from .evidence import GENERAL, PHONE_FIELDS, discovery
from .history import HISTORY, prepare
from .managed import clean_lists, track
from .models import Obj, map_notice
from .net import Net
from .output import cell
from .prospects import load_review
from .ranked import COMMENTS, HEAD, REVIEW, email_columns, email_values
from .restrictions import Scope, no_calls, write_exclusions
from .sources.tps import Batch, import_results

FIELDS = (
    HEAD
    + (
        "phone",
        "email",
        "screened_at",
        "tps",
        "ctps",
        "provider",
        "call_ok",
        "email_ok",
        "phone_status",
        "email_kind",
        "subscriber_type",
    )
    + tuple(k for k in REVIEW if k != "channels")
    + ("website_evidence", "website_note", "source", "source_credits", "team_source")
    + COMMENTS
    + GENERAL
    + PHONE_FIELDS
    + HISTORY
)


def deliver(
    n: Net, paths: list[Path], total: int, cutoff: int, pool: set[str], *, register: bool = True
) -> Obj:
    """Use the selected number's evidence. Never copy contact values from a returned spreadsheet."""
    counts = {"Phone": 0, "Email only": 0}
    high = {"Phone": 0, "Email only": 0}
    flags = 0
    with tempfile.TemporaryDirectory(dir=paths[0].parent) as folder:
        files = [Path(folder) / path.name for path in paths]
        with ExitStack() as streams:
            writers = [
                csv.writer(streams.enter_context(f.open("x", encoding="utf-8-sig", newline="")))
                for f in files[:2]
            ]
            mail_fields = email_columns(FIELDS)
            writers[0].writerow(FIELDS)
            writers[1].writerow(mail_fields)
            for payload, mask in n.db.execute(
                "SELECT payload,osm FROM output_rows ORDER BY score DESC,team_order,id"
            ):
                row = json.loads(payload)
                sources = row["sources"]
                flags |= mask
                if row["call_ok"] and row["phone"] in pool:
                    route = "Phone"
                    rec = one(
                        n.db,
                        "SELECT screened,clear,src FROM screened WHERE token=?",
                        digest(row["phone"]),
                    )
                    if (
                        no_calls(
                            n.db,
                            {
                                "id": row["id"],
                                "aliases": row.get("aliases", []),
                                "phones": [row["phone"]],
                            },
                        )
                        or not rec.get("clear")
                        or not 0
                        <= (date.today() - date.fromisoformat(rec["screened"])).days
                        < n.s.screen_days
                    ):
                        raise Issue("screening changed during export", "rerun with fresh records")
                    row.update(
                        phone="0" + row["phone"][3:],
                        screened_at=rec["screened"],
                        tps="clear",
                        ctps="clear",
                        provider=safe_text(rec["src"].partition("#")[2]),
                    )
                elif not row["phone"] and not row["call_ok"] and row["email_ok"] and row["email"]:
                    route = "Email only"
                else:
                    raise Issue("inconsistent route", "repeat the eligibility check")
                if row["review_decision"] != "Confirmed" or bool(row["email"]) != row["email_ok"]:
                    raise Issue("incomplete contact review")
                counts[route] += 1
                priority = "High" if row["score"] >= cutoff else "Standard"
                high[route] += int(priority == "High")
                web = sources["web_review"]
                row.update(
                    list=route,
                    rank=counts[route],
                    priority=priority,
                    source=discovery(sources),
                    source_credits=" | ".join(
                        dict.fromkeys(o["credits"] for o in sources.get("map_evidence", []))
                    )
                    or map_notice(mask).removeprefix(" / "),
                    team_source=sources["team"][1] if sources.get("team") else "",
                    website_evidence=web[1],
                    website_note=web[4],
                    audit_date_utc=sources["audit"][2] if sources.get("audit") else "",
                )
                if route == "Email only":
                    writers[1].writerow(email_values(row, mail_fields))
                else:
                    writers[0].writerow(cell(row.get(k, "")) for k in FIELDS)
        if sum(counts.values()) != total:
            raise Issue("incomplete final export")
        retired = write_exclusions(n.db, files[3])
        workbook(files[2], files[:2], counts, cutoff, flags)
        publish(files, paths)
        if register:
            track(n.db, paths[0], "final", cutoff, flags)
    return dict(
        workbook=str(paths[2]),
        do_not_interact_csv=str(paths[3]),
        do_not_interact_total=retired,
        phone_csv=str(paths[0]),
        email_csv=str(paths[1]),
        phone=counts["Phone"],
        email_only=counts["Email only"],
        high_phone=high["Phone"],
        high_email=high["Email only"],
        standard=total - sum(high.values()),
        credits=map_notice(flags).removeprefix(" / "),
    )


async def finish(n: Net, file: Path, reviewed: Path, dest: Path, cutoff: int) -> Obj:
    if not n.s.lia_approved:
        raise Issue("no channels cleared", "complete the campaign review before final export")
    paths = [
        dest.with_suffix(".csv"),
        dest.with_name(dest.stem + "-email-only.csv"),
        dest,
        dest.with_name(dest.stem + "-do-not-interact.csv"),
    ]
    require_fresh(paths)
    confirmed = load_review(reviewed, n.s.ttl["negative"])
    if not confirmed:
        raise Issue("no confirmed reviews", "use the completed review for this batch")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # A returned file cannot add contacts or approve unrelated entries in the persistent database.
    scope = Scope()
    q = Query(
        qualified=True,
        spool=True,
        confirmations=confirmed,
        prospects=True,
        limit=sys.maxsize,
        screening_scope=scope,
    )
    await run(n, q)
    available: set[str] = set()
    pending: set[str] = set()
    for (payload,) in n.db.execute("SELECT payload FROM output_rows"):
        row = json.loads(payload)
        if row["phone"]:
            available.add(phone(row["phone"]))
            available.update(phone(p) for p in row.get("other_phones", "").split("|") if p)
            pending.update(phone(p) for p in row.get("pending_numbers", []))
    n.db.execute("DROP TABLE temp.output_rows")
    batch = Batch(scope, n.s.screen_days)
    imported = import_results(n.db, file, batch)
    # Existing current checks were not due for rescreening. Any explicit return takes precedence
    # in this export, then the normal channel gate also enforces the latest stored decision.
    pool = (available - pending - batch.returned) | batch.passed
    q.screening_scope = None
    q.prospects = False
    q.call_pool = pool
    _, total = await run(n, q)
    # Strip all numbers belonging to a restricted firm, including an otherwise clear alternate.
    barred = {r[0] for r in n.db.execute("SELECT id FROM call_restrictions")}
    unusable = (batch.returned - pool - batch.incomplete) | {
        p for item in scope.reviewed if item.identifier in barred for p in item.numbers
    }
    queues = prepare(n.db)
    total -= queues.pop("removed")
    transferred = {r[0] for r in n.db.execute("SELECT id FROM output_rows")}
    moved_numbers = {
        p for item in scope.reviewed if item.identifier in transferred for p in item.numbers
    }
    result = deliver(n, paths, total, cutoff, pool)
    result.update(queues)
    cleanup = clean_lists(
        n.db, {file, reviewed}, unusable, transferred=transferred, moved_numbers=moved_numbers
    )
    result.update(cleanup)
    result.update(
        confirmed=len(confirmed),
        unlinked_numbers=scope.unlinked,
        withheld_businesses=len(confirmed) - total,
        imported_rows=imported,
        new_do_not_interact=scope.excluded,
        new_email_only_restrictions=scope.email_only,
        outside_batch_rows=batch.outside,
        expired_numbers=batch.expired,
        listed_or_unknown_numbers=batch.blocked,
        incomplete_numbers=len(batch.incomplete),
        missing_numbers=len(pending - batch.returned),
    )
    return result
