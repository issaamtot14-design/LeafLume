"""Import actual screening evidence without retaining raw phone numbers in the screening table."""

import csv
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ..cache import digest
from ..config import Issue
from ..db import now, tx
from ..enrich.contacts import phone
from ..restrictions import Scope

TEMPLATE = ("phone", "screened_at", "tps", "ctps", "provider")


@dataclass
class Batch:
    # Numbers were obtained from the current, independently confirmed local records.
    scope: Scope
    screen_days: int
    live: bool = False
    outside: int = 0
    late: int = 0
    incomplete: set[str] = field(default_factory=set)
    returned: set[str] = field(default_factory=set)
    passed: set[str] = field(default_factory=set)
    expired: int = 0
    blocked: int = 0


def number(raw: str, scope: set[str] | None) -> str:
    value = raw.strip().removeprefix("'").strip()
    if not re.fullmatch(r"\+?[0-9 ().-]+", value):
        return ""
    if value.startswith("+") and not value.startswith("+44"):
        return ""
    n = phone(value)
    # Spreadsheets may drop a leading zero. Restore it only on an exact in-batch match.
    if not n and scope is not None and re.fullmatch(r"[12378][0-9]{8,9}", value):
        recovered = phone("0" + value)
        if recovered in scope:
            return recovered
    return n


def import_results(
    db: sqlite3.Connection, file: Path, batch: Batch | None = None, *, screen_days: int = 28
) -> int:
    count = 0
    today = date.today()
    newest: dict[str, tuple[date, bool]] = {}
    listed: dict[str, date] = {}
    days = batch.screen_days if batch else screen_days
    with file.open(encoding="utf-8-sig", newline="") as f, tx(db):
        rd = csv.DictReader(f, strict=True)
        if (
            not rd.fieldnames
            or len(rd.fieldnames) != len(set(rd.fieldnames))
            or not set(TEMPLATE).issubset(rd.fieldnames)
        ):
            raise Issue("incomplete screening file", "use phone,screened_at,tps,ctps,provider")
        for pos, r in enumerate(rd, 2):
            if None in r or None in r.values():
                raise Issue(f"malformed screening row {pos}", "use the original five screening columns")
            if not any(r[k].strip() for k in TEMPLATE):
                continue
            p = number(r["phone"], batch.scope.numbers if batch else None)
            if not p and batch and batch.live:
                raw = r["phone"].strip().removeprefix("'")
                if re.fullmatch(r"[12378][0-9]{8,9}", raw):
                    candidate = phone("0" + raw)
                    if (
                        candidate
                        and db.execute(
                            "SELECT 1 FROM review_lines WHERE token=?", (digest(candidate),)
                        ).fetchone()
                    ):
                        p = candidate
            if not p:
                raise Issue(
                    f"invalid phone at screening row {pos}", "keep the original UK number as text"
                )
            when_text = r["screened_at"].strip()
            provider = r["provider"].strip()
            states = {r["tps"].strip().lower(), r["ctps"].strip().lower()}
            if batch:
                prior = batch.live and batch.scope.restore(db, p)
                if p not in batch.scope.numbers and not prior:
                    batch.outside += 1
                    continue
                # Empty template rows carry no new evidence in a partial or repeated upload.
                if batch.live and not when_text and not provider and states == {""}:
                    continue
                if p not in batch.scope.numbers:
                    batch.late += 1
                batch.returned.add(p)
                if not when_text or not provider or "" in states:
                    batch.incomplete.add(p)
                    # Keep a dated adverse result even if the other register is blank.
                    if not when_text or not provider or not (states & {"listed", "unknown"}):
                        continue
                    states.discard("")
            try:
                when = (
                    datetime.strptime(when_text, "%d/%m/%Y").date()
                    if "/" in when_text
                    else date.fromisoformat(when_text)
                )
            except ValueError as exc:
                raise Issue(
                    f"missing or invalid date at screening row {pos}",
                    "obtain actual results first, then use YYYY-MM-DD",
                ) from exc
            if when > today or not provider or not states <= {"clear", "listed", "unknown"}:
                raise Issue(
                    f"invalid screening row {pos}",
                    "use a provider, an actual date and clear, listed or unknown for each register",
                )
            clear = states == {"clear"}
            if "listed" in states and (today - when).days < days:
                listed[p] = max(when, listed.get(p, when))
            if batch:
                old = newest.get(p)
                if old is None or when > old[0] or (when == old[0] and not clear):
                    newest[p] = (when, clear)
            db.execute(
                """INSERT INTO screened VALUES(?,?,?,?,?) ON CONFLICT(token) DO UPDATE SET screened=excluded.screened,clear=excluded.clear,src=excluded.src,stamp=excluded.stamp WHERE excluded.screened>screened.screened OR (excluded.screened=screened.screened AND excluded.clear<screened.clear)""",
                (
                    digest(p),
                    str(when),
                    int(clear),
                    file.resolve().as_uri() + "#" + provider,
                    now(),
                ),
            )
            count += 1
        # Wait for all rows so an obsolete entry cannot cause an irreversible decision.
        # "unknown" is also stored as clear=0 in older databases. Never treat that flag as a listing.
        for p, when in listed.items():
            token = digest(p)
            db.execute(
                """INSERT OR IGNORE INTO listed_numbers(token)
                        SELECT token FROM screened WHERE token=? AND screened=? AND clear=0""",
                (token, str(when)),
            )
        if batch and batch.live:
            for p in batch.returned:
                token = digest(p)
                stored = db.execute(
                    "SELECT screened,clear FROM screened WHERE token=?", (token,)
                ).fetchone()
                if db.execute("SELECT 1 FROM listed_numbers WHERE token=?", (token,)).fetchone():
                    db.execute("DELETE FROM pending_checks WHERE token=?", (token,))
                    continue
                if p in batch.incomplete:
                    db.execute(
                        "INSERT OR REPLACE INTO pending_checks VALUES(?,?)", (token, "incomplete")
                    )
                elif p in newest and stored and str(newest[p][0]) == stored["screened"]:
                    if stored["clear"]:
                        db.execute("DELETE FROM pending_checks WHERE token=?", (token,))
                    elif not newest[p][1]:
                        db.execute(
                            "INSERT OR REPLACE INTO pending_checks VALUES(?,?)", (token, "recheck")
                        )
        if batch:
            batch.scope.apply(db)
    if batch:
        for p, (when, clear) in newest.items():
            if (today - when).days >= batch.screen_days:
                batch.expired += 1
            elif not clear:
                batch.blocked += 1
            elif p not in batch.incomplete:
                batch.passed.add(p)
    return count
