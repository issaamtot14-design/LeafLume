"""Private directory pilot. Only the deferred links queue persists in Leaflume."""

import csv
import json
import os
import re
import sqlite3
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from .cache import digest
from .compliance import keys
from .config import Issue, Settings, load
from .db import connect, one, tx
from .enrich.contacts import hostname, phone, phones, safe_text
from .london import BOUNDARY, OUTSIDE, UNKNOWN
from .models import Obj, compact
from .restrictions import no_calls
from .site_review import today
from .sources.listing_cards import Listing, conflicts, extract, identity


def save(path: Path, rows: list[Obj]) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=stream)
    os.replace(stream.name, path)


def read(path: Path) -> list[Obj]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def current(stamp: str, days: int) -> bool:
    try:
        return 0 <= (today() - date.fromisoformat(stamp)).days < days
    except (TypeError, ValueError):
        return False


class Existing:
    def __init__(self, db: sqlite3.Connection):
        self.names: dict[str, set[str]] = defaultdict(set)
        self.lines: dict[str, set[str]] = defaultdict(set)
        self.urls = {}
        self.suppressed = {r[0] for r in db.execute("SELECT token FROM suppress")}
        self.history = {r[0] for r in db.execute("SELECT token FROM contact_events WHERE token<>''")}
        self.contacted = {r[0] for r in db.execute("SELECT DISTINCT id FROM contact_events")}
        self.contacted.update(r[0] for r in db.execute("SELECT id FROM marks"))
        self.denied = {r[0] for r in db.execute("SELECT id FROM do_not_interact")}
        for ident, name in db.execute("SELECT id,name FROM business"):
            self.names[identity(name)].add(ident)
        for ident, listing, lines, evidence in db.execute(
            "SELECT id,listing,phones,evidence FROM directory"
        ):
            self.urls[listing] = ident
            for alias in json.loads(evidence).get("trading_names", []):
                self.names[identity(alias)].add(ident)
            for line in json.loads(lines):
                self.lines[digest(phone(line))].add(ident)
        for ident, raw in db.execute("SELECT id,phone FROM osm WHERE phone<>''"):
            for line in phones(raw):
                self.lines[digest(line)].add(ident)
        for ident, payload in db.execute("SELECT id,payload FROM findings"):
            for line in json.loads(payload).get("phones", []):
                self.lines[digest(phone(line))].add(ident)
        for token, ident in db.execute("SELECT token,id FROM review_lines"):
            self.lines[token].add(ident)

    def check(self, db: sqlite3.Connection, row: Listing) -> tuple[str, str]:
        same_name = self.names.get(identity(row.name), set())
        token = digest(row.number)
        same_line = self.lines.get(token, set())
        known = same_name | same_line
        if row.profile in self.urls:
            known.add(self.urls[row.profile])
        record = dict(
            id="dir:" + digest(row.profile),
            aliases=list(known),
            phones=[row.number],
            websites=list(row.sites),
        )
        if (
            keys(record) & self.suppressed
            or no_calls(db, record)
            or known & self.denied
            or known & self.contacted
            or token in self.history
        ):
            return "withheld", ""
        if same_line and same_name != same_line:
            return "review", "Existing database number with a different or ambiguous business identity"
        if row.profile in self.urls and self.urls[row.profile] not in same_line:
            return "review", "Existing profile has different contact details"
        if same_line:
            return "duplicate", "Existing name and phone"
        if same_name:
            return "review", "Existing name with a different or missing number"
        return "", ""


def saved_search(row: Listing, prior: list[Obj]) -> bool:
    for item in prior:
        if not item.get("hits") or item.get("note", "").startswith("Website search unresolved."):
            continue
        for query in item.get("queries", []):
            normalized = re.sub(r"\W", "", query.casefold())
            name = re.sub(r"\W", "", row.name.casefold())
            if not name or not normalized.startswith(name):
                continue
            if any(
                part and re.sub(r"\W", "", part.casefold()) in normalized[len(name) :]
                for part in (row.postcode, row.town)
            ):
                return True
    return False


def jobs(row: Listing, prior: list[Obj]) -> list[Obj]:
    location = row.postcode or row.town
    queries = [("name", f'"{row.name}" "{location}"'), ("phone", '"0' + row.number[3:] + '"')]
    if saved_search(row, prior):
        queries = queries[1:]
    if row.sites or any(item.get("website") for item in prior):
        return []
    if hostname(row.profile).endswith("trustatrader.com") and not any(
        p.get("line_checked") for p in prior
    ):
        queries.append(("profile", row.profile))
    return [{"id": digest(kind + "\n" + query), "kind": kind, "query": query} for kind, query in queries]


def safe_link(url: str) -> bool:
    if not hostname(url) or not url.startswith(("https://", "http://")) or len(url) > 1000:
        return False
    return not urlsplit(url).query and safe_text(url) == url and "@" not in url


def collect(manifest: Path) -> tuple[int, list[Listing], set[str]]:
    scanned = 0
    rows = []
    filtered: set[str] = set()
    with manifest.open(encoding="utf-8-sig", newline="") as stream:
        for item in csv.DictReader(stream):
            path = manifest.parent / item["file"]
            if path.suffix.lower() not in {".html", ".htm"}:
                raise Issue("expected a saved HTML page")
            count, entries = extract(path.read_text(encoding="utf8"), item["url"], item["captured"])
            scanned += count
            rows.extend(entries)
            if item.get("unlinked_only") == "1":
                filtered.update(r.key for r in entries if r.sites)
    return scanned, rows, filtered


def saved_batch_rows(folder: Path) -> list[Obj]:
    report = read(folder / "summary.jsonl")
    if not report:
        raise Issue("saved first-pass summary required")
    return [
        row
        for batch in range(1, report[0]["batches"] + 1)
        for row in read(folder / f"batch-{batch:04}.jsonl")
    ]


def prepare(
    db: sqlite3.Connection,
    s: Settings,
    folder: Path,
    manifest: Path,
    answers: dict[str, Obj] | None = None,
) -> tuple[list[Obj], Obj]:
    from .first_pass_review import results
    from .website_links import Queue

    scanned, rows, _ = collect(manifest)
    days = s.ttl["negative"]
    if answers is None:
        answers = results(folder, days)
    prior: dict[tuple[str, str, str], list[Obj]] = defaultdict(list)
    for check in read(folder / "saved.jsonl"):
        if current(check["checked"], days):
            prior[check["profile"], phone(check["number"]), identity(check["name"])].append(check)
    problems = conflicts(rows)
    excluded = load(s.exclusions_file)["names"]
    counts: Counter[str] = Counter(scanned=scanned, extracted_lines=len(rows))
    selected = []
    seen: dict[tuple[str, str], Obj] = {}
    # Index every advertised link before considering any unlinked cards. A later
    # capture or a profile response can supply a previously missing URL.
    linked, unlinked = [], []
    for row in rows:
        saved = prior.get((row.profile, row.number, identity(row.name)), [])
        urls = list(row.sites) + [p["website"] for p in saved if p.get("website")]
        profile = answers.get(digest("profile\n" + row.profile), {})
        if isinstance(profile.get("links"), list):
            urls.extend(u for u in profile["links"] if isinstance(u, str) and u)
        if urls:
            linked.append(
                replace(
                    row,
                    sites=tuple(dict.fromkeys(urls)),
                    problem=". ".join(filter(None, [row.problem, *sorted(problems[row.key])])),
                )
            )
        else:
            unlinked.append(row)
    with tx(db):
        original = Existing(db)
        queue = Queue(db, s, original)
        for row in linked:
            queue.add(row)
        remaining = [row for row in unlinked if not queue.add(row)]
        counts.update(queue.counts)
    for row in remaining:
        area = row.london_status(region(db, row.postcode))
        if area in (OUTSIDE, UNKNOWN):
            counts["area_outside" if area == OUTSIDE else "area_unconfirmed"] += 1
            continue
        if any(word in row.name.casefold() for word in excluded):
            counts["excluded_name"] += 1
            continue
        state, reason = original.check(db, row)
        if state in ("duplicate", "withheld"):
            counts[state] += 1
            continue
        name = identity(row.name)
        key = (name, row.number)
        flags = problems[row.key].copy()
        if reason:
            flags.add(reason)
        if row.problem:
            flags.add(row.problem)
        if area == BOUNDARY:
            counts["area_boundary"] += 1
            flags.add("Confirm Greater London: postcode district crosses the boundary")
        if not current(row.captured, days):
            flags.add("Refresh the dated directory entry")
        if not name or not row.town and not row.postcode:
            flags.add("Incomplete name or area")
        checks = prior[row.profile, row.number, name]
        if key in seen:
            first = seen[key]
            first["flags"] = sorted(set(first["flags"]) | flags)
            first["other_sources"].append(dict(profile=row.profile, source=row.source))
            first["prior"].extend(item for item in checks if item not in first["prior"])
            counts["repeat"] += 1
            continue
        data = dict(
            **asdict(row),
            id=row.key,
            flags=sorted(flags),
            prior=list(checks),
            other_sources=[],
            requests=[],
        )
        seen[key] = data
        selected.append(data)
    for item in selected:
        if item["prior"]:
            counts["saved_businesses"] += 1
        if any(p.get("outcome") == "Excluded" for p in item["prior"]):
            item["flags"].append("Previously excluded. Check saved evidence")
        if item["flags"]:
            continue
        listing = Listing(**{k: item[k] for k in Listing.__dataclass_fields__})
        requested = jobs(listing, item["prior"])
        if any(not safe_link(job["query"]) for job in requested if job["kind"] in ("link", "profile")):
            item["flags"].append("Linked URL requires manual inspection")
            continue
        item["requests"] = requested
        if not any(job["kind"] == "name" for job in requested):
            counts["name_searches_reused"] += 1
    return selected, dict(counts)


def region(db: sqlite3.Connection, postcode: str) -> str:
    """ONS region from stored postcode geography, if a full postcode was looked up."""
    if not postcode:
        return ""
    return (one(db, "SELECT region FROM geo WHERE pc=?", compact(postcode)).get("region") or "").strip()


def run(
    s: Settings,
    manifest: Path,
    folder: Path,
    limit: int,
    size: int,
    workbook: str = "",
    *,
    defer_incomplete: bool = False,
    exclude_previous: Path | None = None,
    name_first: bool = False,
    reuse_results: tuple[Path, ...] = (),
) -> Obj:
    from .first_pass_review import decide, export, name_stage, results
    from .website_links import Queue, defer

    if s.workbook_folder and folder.resolve().is_relative_to(s.workbook_folder.resolve()):
        raise Issue("choose a separate private pilot folder")
    if not s.database.is_file():
        raise Issue("existing Leaflume database required")
    if workbook and (Path(workbook).name != workbook or not workbook.lower().endswith(".xlsx")):
        raise Issue("use a standalone .xlsx filename")
    started = time.perf_counter()
    previous_names: set[str] = set()
    previous_phones: set[str] = set()
    if exclude_previous:
        if exclude_previous.resolve() == folder.resolve():
            raise Issue("use a fresh folder for the next selection")
        count = read(exclude_previous / "summary.jsonl")[0]["selected"]
        selected_before = [
            r for r in saved_batch_rows(exclude_previous) if r["status"] == "provisional"
        ][:count]
        previous_names.update(identity(r["name"]) for r in selected_before)
        previous_phones.update(r["number"] for r in selected_before)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    answers: dict[str, Obj] = {}
    for source in (*reuse_results, folder):
        for key, answer in results(source, s.ttl["negative"]).items():
            if key not in answers or answers[key]["checked"] <= answer["checked"]:
                answers[key] = answer
    db = connect(s)
    outstanding: dict[str, Obj] = {}
    deferred_jobs: set[str] = set()
    deferred_searches: set[str] = set()
    deferred_site_checks: set[str] = set()
    stops = {entry["id"]: entry for entry in read(folder / "search-stops.jsonl")} if name_first else {}
    try:
        entries, counts = prepare(db, s, folder, manifest, answers)
        entries = [
            row
            for row in entries
            if identity(row["name"]) not in previous_names and row["number"] not in previous_phones
        ]
        with tx(db):
            queue = Queue(db, s, Existing(db))
            for row in entries:
                missing: dict[str, Obj] = {}
                if name_first:
                    if stops.get(row["id"], {}).get("status") == "excluded":
                        row.update(stops[row["id"]])
                        continue
                    stop, skipped = name_stage(row, answers, missing)
                    if stop and row["status"] == "excluded":
                        stops[row["id"]] = row | {"phone_skipped": skipped}
                        continue
                else:
                    decide(row, answers, missing)
                    stop, skipped = False, False
                attempted = any(check["id"] in answers for check in row["evidence"])
                if (
                    row["status"] in {"review", "pending"}
                    and (
                        stop
                        or defer_incomplete
                        or (not name_first and (row["needs_review"] or attempted))
                    )
                    and defer(queue, row, missing)
                ):
                    row["status"] = "deferred"
                    if name_first:
                        stops[row["id"]] = row | {"phone_skipped": skipped}
                    deferred_jobs.update(missing)
                    deferred_searches.update(
                        key for key, job in missing.items() if job["kind"] in {"name", "phone"}
                    )
                    deferred_site_checks.update(row["possible_sites"])
                else:
                    outstanding.update(missing)
    finally:
        db.close()
    for index in range(0, len(entries), size):
        save(folder / f"batch-{index // size + 1:04}.jsonl", entries[index : index + size])
    save(folder / "requests.jsonl", list(outstanding.values()))
    if name_first:
        save(folder / "search-stops.jsonl", list(stops.values()))
        counts["phone_searches_skipped_after_name"] = sum(
            bool(r["phone_skipped"]) for r in stops.values()
        )
        counts["jobs_reused"] = len(
            {
                check["id"]
                for r in entries
                for check in r["evidence"]
                if check["id"] in answers and check["status"] == "ok"
            }
        )
    clean = [r for r in entries if r["status"] == "provisional"]
    pending = [r for r in entries if r["status"] in ("review", "pending")]
    if workbook:
        export(folder / workbook, clean[:limit], pending)
    counts.update(
        provisional=len(clean),
        selected=min(len(clean), limit),
        review=len(pending),
        saved_decisions=sum(len(row["prior"]) for row in entries),
        flagged_before_search=sum(1 for row in pending if row["flags"]),
        requests_pending=len(outstanding),
        followup_checks_deferred=len(deferred_jobs - outstanding.keys()),
        followup_searches_deferred=len(deferred_searches - outstanding.keys()),
        ambiguous_urls_deferred=len(deferred_site_checks),
        statuses=dict(Counter(r["status"] for r in entries)),
        batches=(len(entries) + size - 1) // size,
        seconds=round(time.perf_counter() - started, 3),
    )
    save(folder / "summary.jsonl", [counts])
    return counts
