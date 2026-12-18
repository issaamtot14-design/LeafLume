"""Keep one pair of current workbooks and a single screening queue per database."""

import csv
import json
import os
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from .config import Issue
from .db import fileid, meta, putmeta, tx
from .delivery import workbook
from .engine import Query, run
from .evidence import BASIS, REVIEW_INPUT
from .finalize import deliver
from .history import REPORTS, import_contacts, prepare, record, upgrade_lines
from .managed import clean_lists
from .models import Obj
from .net import Net
from .output import cell
from .prospects import HANDOFF, TEMPLATE, Review, load_review
from .ranked import COMMENTS
from .restrictions import Scope
from .sources.tps import Batch, import_results

KEY = "current_workbooks"
PENDING = ("Researched.xlsx", "Researched.csv", "Screening.csv")
READY = ("Verified-Phone.csv", "Verified-Email-only.csv", "Verified.xlsx", "Do-Not-Interact.csv")
OUTPUTS = PENDING + READY + REPORTS
RESEARCH_FIELDS = tuple(k for k in HANDOFF if k not in {"email", "email_ok"})


def active(db: sqlite3.Connection) -> bool:
    return bool(meta(db, KEY))


def reviewed_now(n: Net, source: Path | None) -> tuple[dict[str, Review], int, int]:
    """New evidence replaces the same ID. Explicit holds withdraw it, missing rows retain earlier batches."""
    db = n.db
    days = n.s.ttl["negative"]
    held = 0
    if source:
        touched: set[str] = set()
        decisions = load_review(source, days, touched=touched)
        held = len(touched) - len(decisions)
        for ident in touched:
            if ident not in decisions:
                db.execute("DELETE FROM workbook_reviews WHERE id=?", (ident,))
                continue
            row = decisions[ident]
            # The cache contains no phone or email fields. Rebuild every contact from current local evidence.
            record = {k: row[k] for k in ("id", "name", "review_key", *COMMENTS, *REVIEW_INPUT)}
            db.execute(
                "INSERT OR REPLACE INTO workbook_reviews VALUES(?,?)", (ident, json.dumps(record))
            )
    now = datetime.now(UTC)
    confirmed: dict[str, Review] = {}
    stale = 0
    for ident, payload in db.execute("SELECT id,decision FROM workbook_reviews"):
        item: Review = json.loads(payload)
        reviewed = datetime.fromisoformat(item["reviewed_at_utc"].strip())
        if (
            item.get("identity_basis") not in BASIS
            or reviewed > now
            or (now.date() - reviewed.date()).days >= days
        ):
            stale += 1
            continue
        confirmed[ident] = item
    return confirmed, stale, held


def pending_export(db: sqlite3.Connection, stage: Path, cutoff: int) -> Obj:
    """Write only the pending partition and leave the verified partition in the SQL spool."""
    count = high = flags = 0
    seen: set[str] = set()
    research, master, screen = [stage / name for name in PENDING]
    predicate = "json_extract(payload,'$.list')='Phone research'"
    with (
        master.open("x", encoding="utf-8-sig", newline="") as f,
        screen.open("x", encoding="utf-8-sig", newline="") as s,
    ):
        rows = csv.writer(f)
        template = csv.writer(s)
        rows.writerow(RESEARCH_FIELDS)
        template.writerow(TEMPLATE)
        for payload, mask in db.execute(
            "SELECT payload,osm FROM output_rows WHERE "
            + predicate
            + " ORDER BY score DESC,team_order,id"
        ):
            r = json.loads(payload)
            if r["call_ok"] or not r["pending_numbers"] or r["phone"] not in r["pending_numbers"]:
                raise Issue("invalid screening queue")
            count += 1
            flags |= mask
            top = r["score"] >= cutoff
            high += int(top)
            r.update(rank=count, priority="High" if top else "Standard")
            rows.writerow(cell(r.get(k, "")) for k in RESEARCH_FIELDS)
            for p in r["pending_numbers"]:
                if p not in seen:
                    template.writerow((p, "", "", "", ""))
                    seen.add(p)
    db.execute("DELETE FROM output_rows WHERE " + predicate)
    workbook(research, [master], {"Phone research": count}, cutoff, flags)
    return dict(researched=count, high_researched=high, numbers_to_screen=len(seen))


def guard(folder: Path, previous: dict[str, str], inputs: set[Path]) -> None:
    # Never replace a returned CSV, an original review, a user's edits, or another installation's files.
    for name in OUTPUTS:
        path = folder / name
        if path.resolve() in inputs:
            raise Issue(
                "input is a managed output",
                "save your actual results separately, for example as checked.csv",
            )
        if (folder / ("~$" + name)).exists():
            raise Issue("workbook open in Excel", "close both workbooks and retry the upload")
        if path.is_symlink() or (
            path.exists()
            and (
                not path.is_file()
                or path.stat().st_nlink != 1
                or name not in previous
                or fileid(path) != previous[name]
            )
        ):
            raise Issue(
                "edited or unrelated output: " + name,
                "preserve your changes elsewhere and move this file out of the output folder before retrying",
            )


def check_partition(stage: Path, total: int) -> tuple[set[str], set[str]]:
    pending: set[str] = set()
    verified: set[str] = set()
    seen_contacts: set[str] = set()
    for name in (PENDING[1], READY[0], READY[1]):
        with (stage / name).open(encoding="utf-8-sig", newline="") as stream:
            for rank, r in enumerate(csv.DictReader(stream, strict=True), 1):
                ident = r["id"]
                if not ident or ident in pending or ident in verified or int(r["rank"]) != rank:
                    raise Issue("duplicate or invalid workbook record")
                if name == PENDING[1]:
                    pending.add(ident)
                else:
                    for k in ("phone", "email"):
                        if value := r.get(k, "").casefold():
                            if value in seen_contacts:
                                raise Issue("duplicate verified destination")
                            seen_contacts.add(value)
                    verified.add(ident)
    if len(pending) + len(verified) != total:
        raise Issue("workbook totals disagree")
    return pending, verified


def install(stage: Path, root: Path, old: Path, changed: list[Path]) -> None:
    # Withdraw the previous books first. Backups exist only in the temporary directory.
    for name in OUTPUTS:
        target = root / name
        if target.exists():
            os.replace(target, old / name)
            changed.append(target)
    for name in OUTPUTS:
        target = root / name
        os.replace(stage / name, target)
        if target not in changed:
            changed.append(target)


async def update(
    n: Net,
    folder: Path | None = None,
    reviewed: Path | None = None,
    file: Path | None = None,
    high_score: int | None = None,
    contacts: Path | None = None,
    event: tuple[str, str, str, str, str] | None = None,
) -> Obj:
    db = n.db
    state: Obj = json.loads(meta(db, KEY) or "{}")
    if not state and reviewed is None:
        raise Issue("no reviewed batch", "start with workbooks --reviewed work/review.csv")
    if file and not n.s.lia_approved:
        raise Issue(
            "no channels cleared", "complete campaign review before importing a screening return"
        )
    if state:
        root = Path(state["path"])
        if folder and folder.resolve() != root:
            raise Issue(
                "this database already has an active pair", "omit --folder to update the original files"
            )
    else:
        root = (folder or n.s.workbook_folder or (reviewed.parent if reviewed else Path.cwd())).resolve()
    cutoff = high_score if high_score is not None else int(state.get("high_score", 50))
    inputs = {p.resolve() for p in (reviewed, file, contacts) if p}
    old_hashes = state.get("hashes", {})
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard(root, old_hashes, inputs)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        stage = Path(temp)
        backup = stage / "prior"
        backup.mkdir()
        changed: list[Path] = []
        try:
            with tx(db):
                if json.loads(meta(db, KEY) or "{}") != state:
                    raise Issue("another update just completed", "retry using the latest pair")
                upgrade_lines(n)
                logged = import_contacts(db, contacts) if contacts else 0
                if event:
                    logged += int(record(db, *event))
                confirmed, stale, held = reviewed_now(n, reviewed)
                scope = Scope()
                batch = Batch(scope, n.s.screen_days, live=True)
                q = Query(
                    qualified=True,
                    prospects=True,
                    spool=True,
                    confirmations=confirmed,
                    limit=sys.maxsize,
                    screening_scope=scope,
                )
                count = 0
                if file:
                    await run(n, q)
                    db.execute("DROP TABLE temp.output_rows")
                    scope.remember_lines(db)
                    count = import_results(db, file, batch)
                # Re-read everything, including previously cleared companies and independent emails.
                released = Scope()
                q.screening_scope = released
                q.split_books = True
                _, total = await run(n, q)
                released.remember_lines(db)
                queues = prepare(db, stage)
                total -= queues.pop("removed")
                result = pending_export(db, stage, cutoff)
                result.update(queues)
                result.update(
                    contacts_recorded=logged,
                    contact_history=str(root / REPORTS[0]),
                    contact_template=str(root / REPORTS[1]),
                    shared_report=str(root / REPORTS[2]),
                )
                final = deliver(
                    n,
                    [stage / name for name in READY],
                    total - result["researched"],
                    cutoff,
                    released.numbers,
                    register=False,
                )
                pending, verified = check_partition(stage, total)
                from .website_links import mark_exported

                result["website_links_exported"] = mark_exported(db, pending, stage)
                previous = set(state.get("pending", []))
                result.update(
                    {
                        k: v
                        for k, v in final.items()
                        if k not in {"workbook", "phone_csv", "email_csv", "do_not_interact_csv"}
                    }
                )
                result.update(
                    researched_workbook=str(root / PENDING[0]),
                    verified_workbook=str(root / READY[2]),
                    screening_csv=str(root / PENDING[2]),
                    phone_csv=str(root / READY[0]),
                    email_csv=str(root / READY[1]),
                    do_not_interact_csv=str(root / READY[3]),
                    moved_to_verified=len(previous & verified),
                    verified=len(verified),
                    unlinked_numbers=released.unlinked,
                    confirmed=len(confirmed),
                    stale_reviews=stale,
                    held_reviews=held,
                    withheld=len(confirmed) - total,
                    uploaded_rows=count,
                    historical_rows=batch.late,
                    outside_batch_rows=batch.outside,
                    new_do_not_interact=scope.excluded,
                    incomplete_numbers=len(batch.incomplete),
                    new_email_only_restrictions=scope.email_only,
                    high_score=cutoff,
                    approval=n.s.lia_approved,
                )
                hashes = {name: fileid(stage / name) for name in OUTPUTS}
                guard(root, old_hashes, inputs)
                putmeta(
                    db,
                    KEY,
                    json.dumps(
                        dict(path=str(root), hashes=hashes, high_score=cutoff, pending=sorted(pending))
                    ),
                )
                install(stage, root, backup, changed)
        except BaseException:
            for target in reversed(changed):
                prior = backup / target.name
                if prior.exists():
                    os.replace(prior, target)
                else:
                    target.unlink(missing_ok=True)
            raise
    # Remove stale numbers from tracked v1.10 exports as well. The two current books are independently managed.
    restricted = {r[0] for r in db.execute("SELECT id FROM call_restrictions")}
    withheld = {p for item in scope.reviewed if item.identifier in restricted for p in item.numbers}
    moved_numbers = {
        p for item in released.reviewed if item.identifier in verified for p in item.numbers
    }
    result.update(
        clean_lists(
            db,
            inputs | {root / k for k in OUTPUTS},
            withheld,
            transferred=verified,
            moved_numbers=moved_numbers,
        )
    )
    return result
