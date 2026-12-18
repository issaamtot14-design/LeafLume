"""Pre-call research and a separate, minimal file for TPS/CTPS screening."""

import csv
import json
import sqlite3
import tempfile
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path

from .cache import digest
from .config import Issue
from .db import one
from .delivery import publish, require_fresh, workbook
from .enrich.contacts import phone, safe_text
from .evidence import (
    BASIS,
    GENERAL,
    PHONE_FIELDS,
    REVIEW_INPUT,
    discovery,
    extras,
    reference,
    safe_proofs,
)
from .managed import track
from .models import Metrics, Obj, map_notice
from .net import Net
from .output import cell
from .ranked import COMMENTS, HEAD, REVIEW, email_columns, email_values
from .restrictions import Scope
from .site_review import signature
from .sources.tps import TEMPLATE as TEMPLATE

type Review = dict[str, str]
BASE = (
    HEAD
    + tuple(k for k in REVIEW if k != "channels")
    + ("review_key", "website_evidence", "website_note", "source", "source_credits")
)
DRAFT = BASE + ("published_lines",) + COMMENTS + REVIEW_INPUT
HANDOFF = (
    HEAD
    + ("use_only", "phone", "other_phones", "screening_status", "call_ok", "email", "email_ok")
    + BASE[len(HEAD) :]
    + COMMENTS
    + GENERAL
    + PHONE_FIELDS
    + ("other_phone_sources",)
)


def load_review(file: Path, days: int, *, touched: set[str] | None = None) -> dict[str, Review]:
    """Only explicitly confirmed rows pass. No contact value comes from this file."""
    picked: dict[str, Review] = {}
    seen: set[str] = set()
    current = datetime.now(UTC)
    with file.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f, strict=True)
        if rd.fieldnames != list(DRAFT):
            raise Issue("invalid prospect review header", "use the unmodified columns from prospects")
        for n, r in enumerate(rd, 2):
            if None in r or None in r.values() or not r["id"] or r["id"] in seen:
                raise Issue(f"malformed or duplicate prospect at row {n}")
            seen.add(r["id"])
            if touched is not None:
                touched.add(r["id"])
            decision = r["review_decision"].strip()
            if decision in ("", "Needs check", "Conflict"):
                continue
            if decision != "Confirmed":
                raise Issue(f"invalid decision at row {n}", "use Confirmed, Needs check or Conflict")
            r["identity_basis"] = r["identity_basis"].strip()
            if r["identity_basis"] not in BASIS:
                continue
            extras(r)
            r["phone_proof"] = safe_proofs(r["phone_proof"])
            try:
                stamp = datetime.fromisoformat(r["reviewed_at_utc"].strip())
                valid = (
                    stamp.tzinfo is not None
                    and stamp.utcoffset() == UTC.utcoffset(None)
                    and stamp <= current
                    and (current.date() - stamp.date()).days < days
                    and stamp.date() >= date.fromisoformat(r["web_checked_on"])
                )
            except ValueError:
                valid = False
            if not valid:
                raise Issue(
                    f"missing or stale review at row {n}", "recheck and provide a current UTC timestamp"
                )
            if not reference(r["evidence_url"].strip()) or len(r["review_reason"].strip()) < 12:
                raise Issue(
                    f"missing review evidence at row {n}",
                    "include a public reference and a specific reason",
                )
            for k in ("review_reason", "local_evidence", "next_step"):
                raw = r[k].strip()
                if len(raw) > 500 or safe_text(raw) != raw or "@" in raw or "://" in raw:
                    raise Issue(f"invalid note at row {n}", "keep contact details and URLs out of notes")
            picked[r["id"]] = r
    return picked


def screen_state(n: Net, numbers: list[str], *, retry: bool = False) -> tuple[list[str], list[str], str]:
    """Choose usable published numbers without making any contact decision."""
    pending = []
    clear = []
    expired = False
    for p in sorted({phone(raw) for raw in numbers} - {""}):
        if one(n.db, "SELECT 1 FROM pending_checks WHERE token=?", digest(p)):
            if retry:
                pending.append(p)
                expired = True
            continue
        record = one(n.db, "SELECT screened,clear FROM screened WHERE token=?", digest(p))
        if not record:
            pending.append(p)
            continue
        age = (date.today() - date.fromisoformat(record["screened"])).days
        if age >= n.s.screen_days:
            expired = True
            pending.append(p)
        elif age >= 0 and record["clear"]:
            clear.append(p)
        # A current listed or unknown result is withheld, even in the private file.
    status = "screen_required" if pending else "current_clear" if clear else "withheld"
    if expired:
        status = "rescreen_required"
    return clear + pending, pending, status


def review_key(b: Obj) -> str:
    # Deliberately independent of TPS, CTPS and contact approval. Re-check both on every export.
    fields = (
        "trade",
        "employees",
        "employees_as_of",
        "employees_basis",
        "site_status",
        "audited",
        "web_date",
        "web_match",
        "web_note",
        "web_ref",
        "web_decision",
        "district",
        "county",
    )
    return digest(json.dumps([signature(b), *[b.get(k) for k in fields]], ensure_ascii=True))


def apply_review(
    n: Net,
    b: Obj,
    row: Obj,
    prospects: bool,
    confirmed: dict[str, Review] | None,
    *,
    private: bool,
    evidence: dict[str, str],
    screening_scope: Scope | None = None,
    split_books: bool = False,
) -> bool:
    key = review_key(b)
    if confirmed is not None:
        item = confirmed.get(row["id"])
        if not item or item["review_key"] != key or item["name"] != cell(row["name"]):
            return False
        if item.get("identity_basis") not in BASIS:
            return False
        row.update({k: item[k].strip() for k in COMMENTS + GENERAL})
        if row["call_ok"]:
            if row["phone"] not in evidence:
                return False
            row.update(phone_match="Confirmed", phone_source=evidence[row["phone"]])
    else:
        row["published_lines"] = len(set(b["phones"])) if row["phone_status"] != "restricted" else 0
    if not prospects:
        return True
    eligible_lines = [raw for raw in b["phones"] if confirmed is None or phone(raw) in evidence]
    if confirmed is not None and screening_scope is not None:
        screening_scope.capture(b | {"phones": eligible_lines}, row)
        screening_scope.unlinked += len(set(b["phones"])) - len(set(eligible_lines))
    if split_books:
        from .history import previous

        events = previous(n.db, row)
        if events and events[-1]["channel"] == "email":
            # A requested email follow-up does not become a call if a number is later published.
            row.update(phone="", call_ok=False)
            return bool(row["email_ok"] and row["email"])
    if split_books and row["call_ok"] and row["phone"]:
        # A cleared business, including one with another pending line, has one verified row.
        return True
    numbers, pending, status = screen_state(
        n, [] if row["phone_status"] == "restricted" else eligible_lines, retry=split_books
    )
    if split_books:
        if not pending:
            return bool(row["email_ok"] and row["email"])
        numbers = pending
        row.update(email="", email_ok=False, next_step="Check TPS and CTPS")
    if not numbers and not row["email_ok"]:
        return False
    if numbers:
        from .score import score

        row.update(score(b, n.s.weights, published_phone=True))
    sources = row["sources"]
    row.update(
        review_key=key,
        website_evidence=b["web_ref"],
        website_note=safe_text(b["web_note"]),
        source=discovery(sources),
        source_credits=" | ".join(dict.fromkeys(o["credits"] for o in b.get("map_evidence", []))),
        audit_date_utc=sources["audit"][2] if sources.get("audit") else "",
        list="Phone research" if numbers else "Email only",
        screening_status=status if numbers else "no_usable_phone",
        call_ok=False,
        phone="",
        address="",
        channels="",
        post_ok=False,
        use_only="DO NOT CALL - screening only" if numbers else "Email only",
    )

    if not private or confirmed is None:
        row["email"] = ""
        row.pop("sources", None)
    elif numbers:
        # Private SQLite spool and dedicated files only. Never put these in public() or logs.
        national = ["0" + p[3:] for p in numbers]
        row.update(
            phone=national[0],
            phone_match="Confirmed",
            phone_source=evidence[numbers[0]],
            other_phone_sources=" | ".join(evidence[p] for p in numbers[1:]),
            other_phones="|".join(national[1:]),
            pending_numbers=["0" + p[3:] for p in pending],
        )
    return True


def write_prospects(
    db: sqlite3.Connection, dest: Path, cutoff: int, total: int, m: Metrics, final: bool
) -> int:
    """Create a private batch under a fresh filename. Finalization may remove restricted rows."""
    paths = [dest]
    if final:
        paths.extend(
            dest.with_name(dest.stem + suffix) for suffix in ("-email-only.csv", "-screening.csv")
        )
    dest.parent.mkdir(exist_ok=True, parents=True)
    require_fresh(paths + ([dest.with_suffix(".xlsx")] if final else []))
    seen: set[str] = set()
    counts = {"Phone research": 0, "Email only": 0}
    high = flags = 0
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        files = [Path(tmp) / p.name for p in paths]
        with ExitStack() as streams:
            writers = [
                csv.writer(streams.enter_context(f.open("x", encoding="utf-8-sig", newline="")))
                for f in files
            ]
            mail_fields = email_columns(HANDOFF)
            for writer, fields in zip(
                writers, (HANDOFF, mail_fields, TEMPLATE) if final else (DRAFT,), strict=True
            ):
                writer.writerow(fields)
            for payload, mask in db.execute(
                "SELECT payload,osm FROM output_rows ORDER BY score DESC,team_order,id"
            ):
                row = json.loads(payload)
                flags |= mask
                route = row["list"]
                counts[route] += 1
                row.update(priority="High" if row["score"] >= cutoff else "Standard", rank=counts[route])
                high += int(row["priority"] == "High")
                if final and route == "Email only":
                    writers[1].writerow(email_values(row, mail_fields))
                else:
                    writers[0].writerow(cell(row.get(k, "")) for k in (HANDOFF if final else DRAFT))
                if final:
                    for p in row.get("pending_numbers", []):
                        if p not in seen:
                            seen.add(p)
                            writers[2].writerow([p, "", "", "", ""])
        if sum(counts.values()) != total:
            raise Issue("incomplete prospect export", "retry the local query")
        if final:
            paths.append(dest.with_suffix(".xlsx"))
            files.append(Path(tmp) / paths[-1].name)
            workbook(files[-1], files[:2], counts, cutoff, flags)
        publish(files, paths)
        if final:
            track(db, dest, "research", cutoff, flags)
    for target in paths:
        print(str(target).replace("\r", " ").replace("\n", " "))
    label = f"{len(seen)} unique numbers to screen" if final else "review only, contacts withheld"
    print(
        f"# {total} prospects / {counts['Phone research']} phone / {counts['Email only']} email-only / "
        f"{high} high / {total - high} standard / {label} / {m.needs_web_review} need website review / "
        f"{m.missing_audit} reviewed but awaiting automated check / DO NOT CALL{map_notice(flags)}"
    )
    return total
