"""Website Links to Check Later. Collection and reconciliation never open a URL."""

import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from .cache import digest
from .config import Settings, load
from .db import meta, tx
from .enrich.contacts import hostname, root, safe_text
from .first_pass import Existing, collect, read, saved_batch_rows
from .first_pass_review import DIRECTORIES, plausible
from .models import Obj
from .site_review import today
from .sources.listing_cards import Listing, identity


def public_link(url: str) -> bool:
    return bool(
        isinstance(url, str)
        and url.startswith(("http://", "https://"))
        and hostname(url)
        and len(url) <= 2048
        and safe_text(url) == url
        and "@" not in url
        and "\\" not in url
        and not re.search(r"(?i)(?:^|[?&])(?:[^=&]*token|signature|x-amz-[^=&]+|key|password)=", url)
    )


def entries(db: sqlite3.Connection) -> list[Obj]:
    return [
        dict(r) | {"sources": json.loads(r["sources"])}
        for r in db.execute("SELECT * FROM website_links ORDER BY found_on,rowid")
    ]


def urls(item: Obj) -> list[str]:
    return sorted({url for source in item["sources"] for url in source["sites"]})


def summary(db: sqlite3.Connection) -> Obj:
    counts = Counter(
        {r[0]: r[1] for r in db.execute("SELECT state,count(*) FROM website_links GROUP BY state")}
    )
    return dict(
        businesses=sum(counts.values()),
        deferred=counts["deferred"],
        held=counts["held"],
        awaiting_review=counts["awaiting_review"],
        exported=counts["exported"],
        existing=counts["existing"],
        excluded=counts["excluded"],
        sources=db.execute(
            "SELECT coalesce(sum(json_array_length(sources)),0) FROM website_links"
        ).fetchone()[0],
    )


def listing(source: Obj) -> Listing:
    return Listing(**{key: source[key] for key in Listing.__dataclass_fields__})


def restricted(db: sqlite3.Connection, old: Existing, item: Obj) -> bool:
    return bool(
        item["lead_id"] in old.denied | old.contacted
        or any(old.check(db, listing(s))[0] == "withheld" for s in item["sources"])
    )


def redact(db: sqlite3.Connection) -> int:
    """Remove records that must no longer be presented, including their review history."""
    items = entries(db)
    if not items:
        return 0
    old = Existing(db)
    hidden = [(item["id"],) for item in items if restricted(db, old, item)]
    db.executemany("DELETE FROM website_links WHERE id=?", hidden)
    return len(hidden)


def tokens(row: Listing) -> list[tuple[str, str, str]]:
    # A shared number, a brand name or a directory host alone is not a business identity.
    name = identity(row.name)
    keys = [("phone", name, row.number), ("profile", name, row.profile)]
    for url in row.sites:
        domain = root(url)
        if domain and domain not in DIRECTORIES:
            keys.append(("site", name, domain))
    return keys


class PendingLinks:
    """A second directory or map import must not turn unresolved links into a contact route."""

    def __init__(self, db: sqlite3.Connection):
        self.lines: set[tuple[str, str]] = set()
        self.profiles: set[str] = set()
        self.ids: set[str] = set()
        for record in db.execute(
            "SELECT lead_id,sources FROM website_links WHERE state IN ('deferred','held','excluded')"
        ):
            if record["lead_id"]:
                self.ids.add(record["lead_id"])
            for source in json.loads(record["sources"]):
                self.lines.add((identity(source["name"]), source["number"]))
                self.profiles.add(source["profile"])

    def contains(self, b: Obj) -> bool:
        if b["id"] in self.ids or (b.get("directory") and b["directory"]["links"][0] in self.profiles):
            return True
        return bool(
            self.lines
            and any(
                (identity(name), line) in self.lines
                for line in b["phones"]
                for name in [b["name"], *b["trading_names"]]
            )
        )


class Queue:
    """Index a run once. Call inside one write transaction for concurrent run safety."""

    def __init__(self, db: sqlite3.Connection, s: Settings, old: Existing):
        self.db = db
        self.old = old
        self.exclusions = load(s.exclusions_file)["names"]
        self.published = set(json.loads(meta(db, "current_workbooks") or "{}").get("pending", []))
        self.items: dict[str, Obj] = {}
        self.index: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        self.counts: Counter[str] = Counter()
        for item in entries(db):
            if restricted(db, old, item):
                db.execute("DELETE FROM website_links WHERE id=?", (item["id"],))
                continue
            self.items[item["id"]] = item
            for src in item["sources"]:
                self.remember(item["id"], listing(src))

    def remember(self, key: str, row: Listing) -> None:
        for value in tokens(row):
            self.index[value].add(key)

    def find(self, row: Listing) -> set[str]:
        return {k for value in tokens(row) for k in self.index.get(value, ())}

    def matching_key(self, row: Listing) -> str:
        matches = self.find(row)
        if len(matches) > 1:
            matches = next((self.index[t] for t in tokens(row) if len(self.index[t]) == 1), matches)
        return min(matches) if matches else "link:" + digest(identity(row.name) + "\n" + row.number)

    def add(self, row: Listing, *, unresolved: bool = False) -> bool:
        """Also attach later *unlinked* listings to a business with a deferred site."""
        matches = self.find(row)
        if not row.sites and not matches and not unresolved:
            return False
        self.counts[
            "unresolved_inputs"
            if unresolved
            else "linked_prefilter"
            if row.sites
            else "linked_elsewhere"
        ] += 1
        if self.old.check(self.db, row)[0] == "withheld":
            self.counts["withheld"] += 1
            return True
        try:
            valid = date.fromisoformat(row.captured) <= today()
        except ValueError:
            valid = False
        if not valid or not all(public_link(u) for u in row.sites):
            self.counts["invalid_link_or_date"] += 1
            return True
        if len(matches) > 1:
            # Preserve the evidence without collapsing two inconsistent earlier identities.
            row = replace(row, problem="Conflicting queue identities. Reconcile all related sources.")
        key = self.matching_key(row)
        prior = self.items.get(key)
        item = prior or dict(
            id=key,
            state="deferred",
            found_on=row.captured,
            last_seen=row.captured,
            sources=[],
            revision=0,
            reason="",
            lead_id="",
        )
        source = asdict(row) | {"sites": list(row.sites)}
        same = next(
            (
                src
                for src in item["sources"]
                if all(src[k] == v for k, v in source.items() if k not in ("captured", "problem"))
            ),
            None,
        )
        if same:
            self.counts["replayed_sources"] += 1
            first = min(row.captured, same["captured"])
            last = max(row.captured, same["last_seen"])
            new_problem = bool(row.problem and row.problem not in same["problem"])
            if first == same["captured"] and last == same["last_seen"] and not new_problem:
                return True
            same.update(captured=first, last_seen=last)
            if new_problem:
                same["problem"] = ". ".join(filter(None, [same["problem"], row.problem]))
        else:
            self.counts["sources_added"] += 1
            if prior is None:
                self.counts["businesses_added"] += 1
            elif set(row.sites) - set(urls(item)) and item["state"] in {"held", "awaiting_review"}:
                item.update(state="deferred", reason="Additional advertised URL needs review")
            item["sources"].append(source | {"last_seen": row.captured})
            self.remember(key, row)
        item.update(
            found_on=min(item["found_on"], row.captured),
            last_seen=max(item["last_seen"], row.captured),
            revision=item["revision"] + 1,
        )
        live = self.published & (
            self.old.names.get(identity(row.name), set()) & self.old.lines.get(digest(row.number), set())
        )
        if live and item["state"] != "exported":
            item.update(state="existing", reason="Already in the research workbook", lead_id=min(live))
        elif any(w in row.name.casefold() for w in self.exclusions):
            item.update(state="excluded", reason="Configured business exclusion")
        self.db.execute(
            """INSERT INTO website_links VALUES(:id,:state,:found_on,:last_seen,:sources,:revision,:reason,:lead_id)
             ON CONFLICT(id) DO UPDATE SET state=excluded.state,found_on=excluded.found_on,
             last_seen=excluded.last_seen,sources=excluded.sources,revision=excluded.revision,
             reason=excluded.reason,lead_id=excluded.lead_id""",
            item | {"sources": json.dumps(item["sources"])},
        )
        self.items[key] = item
        return True


def evidence(db: sqlite3.Connection, key: str) -> list[Obj]:
    return [
        json.loads(row[0])
        for row in db.execute(
            "SELECT payload FROM website_link_evidence WHERE queue_id=? ORDER BY rowid", (key,)
        )
    ]


def review_urls(db: sqlite3.Connection, item: Obj) -> list[str]:
    return sorted(
        set(urls(item)) | {url for entry in evidence(db, item["id"]) for url in entry["possible_sites"]}
    )


def defer(queue: Queue, row: Obj, followups: dict[str, Obj]) -> bool:
    source = listing(row)
    if not source.london:
        return False
    # Keep ambiguous URLs distinct from links actually advertised by a directory.
    observed = row.get("evidence", [])
    previous = row.get("prior", [])
    hits = [
        hit
        for entry in observed + previous
        for hit in entry.get("hits", [])
        if public_link(hit.get("url", "")) and plausible(row, hit)
    ]
    suspects = sorted({hit["url"] for hit in hits})
    payload = dict(
        reason=row["decision"],
        source=source.source,
        profile=source.profile,
        captured=source.captured,
        checks=observed,
        prior=previous,
        followups=list(followups.values()),
        possible_sites=suspects,
    )
    for extra in row.get("other_sources", []):
        queue.add(
            replace(source, source=extra["source"], profile=extra["profile"], sites=()), unresolved=True
        )
    queue.add(source, unresolved=True)
    ids = queue.find(source)
    if not ids:
        return False
    key = queue.matching_key(source)
    legacy = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    data = json.dumps(payload | {"case_id": row["id"]}, ensure_ascii=False, sort_keys=True)
    cursor = queue.db.execute(
        "INSERT OR IGNORE INTO website_link_evidence VALUES(?,?,?)", (key, digest(data), data)
    )
    if cursor.rowcount:
        queue.db.execute(
            "DELETE FROM website_link_evidence WHERE queue_id=? AND fingerprint=?", (key, digest(legacy))
        )
        queue.db.execute(
            """UPDATE website_links SET revision=revision+1,
             reason=CASE WHEN state='deferred' THEN ? ELSE reason END WHERE id=?""",
            (row["decision"], key),
        )
        queue.items[key]["revision"] += 1
    queue.counts["reconciled_cases"] += 1
    return True


def backfill_checks(db: sqlite3.Connection, s: Settings, folder: Path) -> Obj:
    rows = [row for row in saved_batch_rows(folder) if row["status"] in ("pending", "review")]
    pending = {job["id"]: job for job in read(folder / "requests.jsonl")}
    with tx(db):
        queue = Queue(db, s, Existing(db))
        for row in rows:
            defer(
                queue,
                row,
                {
                    check["id"]: pending[check["id"]]
                    for check in row["evidence"]
                    if check["id"] in pending
                },
            )
        return summary(db) | dict(queue.counts) | {"archived_cases": len(rows)}


def backfill(db: sqlite3.Connection, s: Settings, manifest: Path) -> Obj:
    # Only the cards actually bypassed by the old unlinked_only branch. No pilot outputs are overwritten.
    _, rows, filtered = collect(manifest)
    with tx(db):
        queue = Queue(db, s, Existing(db))
        for row in rows:
            if row.key in filtered:
                queue.add(row)
        return (
            summary(db)
            | dict.fromkeys(["businesses_added", "sources_added", "replayed_sources"], 0)
            | dict(queue.counts)
        )


def mark_exported(db: sqlite3.Connection, pending: set[str], stage: Path) -> int:
    """A standard review must actually have placed the queued line into both staged files."""
    import csv

    from .enrich.contacts import phone

    waiting = [
        item for item in entries(db) if item["state"] == "awaiting_review" and item["lead_id"] in pending
    ]
    if not waiting:
        return 0
    with (stage / "Screening.csv").open(encoding="utf-8-sig", newline="") as f:
        due = {
            phone(r["phone"])
            for r in csv.DictReader(f)
            if not any(r[k] for k in ("screened_at", "tps", "ctps", "provider"))
        }
    with (stage / "Researched.csv").open(encoding="utf-8-sig", newline="") as f:
        numbers = {
            r["id"]: {phone(p) for p in [r["phone"], *r["other_phones"].split("|")]}
            for r in csv.DictReader(f)
            if r["use_only"].startswith("DO NOT CALL")
            and r["call_ok"].lower() in {"false", "0", "no", ""}
        }
    done = 0
    for item in waiting:
        if {src["number"] for src in item["sources"]} & due & numbers.get(item["lead_id"], set()):
            db.execute(
                """UPDATE website_links SET state='exported',revision=revision+1,
                       reason='Research and screening exports verified. DO NOT CALL' WHERE id=?""",
                (item["id"],),
            )
            done += 1
    return done
