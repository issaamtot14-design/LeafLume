"""Private review folders. SQLite remains the authority on eligibility and evidence."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from . import site_review as web
from .cache import digest
from .config import Issue
from .db import indexes, tx
from .models import Obj
from .net import Net

type Row = dict[str, str]
LOCKED = web.FIELDS[: -len(web.INPUT)]
REBUILD = "preserve any edits and use a new private folder for a fresh queue"


@dataclass
class Entry:
    file: str
    record: int
    row: Row

    def entered(self) -> bool:
        return any(self.row[k].strip() for k in web.INPUT)


def fingerprint(rows: list[Row]) -> str:
    # Reviewers may sort the file. Membership and read-only columns may not change.
    return digest(json.dumps(sorted([r[k] for k in LOCKED] for r in rows)))


def filename(number: int) -> str:
    return f"batch-{number:04d}.csv"


def publish(folder: Path, settings: Obj, rows: list[Row], attribution: str) -> None:
    folder.parent.mkdir(parents=True, exist_ok=True)
    size = settings["size"]
    with TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp) / "queue"
        stage.mkdir(mode=0o700)
        checks: list[str] = []
        for i in range(0, len(rows), size):
            part = rows[i : i + size]
            web.write_rows(stage / filename(len(checks) + 1), part)
            checks.append(fingerprint(part))
        payload = dict(
            version=1,
            settings=settings,
            checks=checks,
            total=len(rows),
            created_on=web.today().isoformat(),
            attribution=attribution,
        )
        payload["checksum"] = digest(json.dumps(payload, sort_keys=True))
        (stage / "manifest.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf8")
        if folder.exists() or folder.is_symlink():
            raise Issue("batch folder already exists", REBUILD)
        stage.rename(folder)


def read_folder(folder: Path) -> tuple[Obj, dict[str, Entry]]:
    manifest = folder / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise Issue("missing batch manifest", REBUILD)
    try:
        data = json.loads(manifest.read_text(encoding="utf8"))
        if (
            not isinstance(data, dict)
            or data.pop("checksum", None) != digest(json.dumps(data, sort_keys=True))
            or data["version"] != 1
            or not isinstance(data["checks"], list)
            or set(data["settings"]) != {"trade", "town", "region", "size"}
        ):
            raise ValueError
        settings = data["settings"]
        checks = data["checks"]
    except (ValueError, KeyError, TypeError) as err:
        raise Issue("invalid batch manifest", REBUILD) from err
    entries: dict[str, Entry] = {}
    if {p.name for p in folder.glob("*.csv")} != {filename(i + 1) for i in range(len(checks))}:
        raise Issue(
            "missing or unexpected batch CSV", "restore the original batch files before resuming"
        )
    for i, expected in enumerate(checks, 1):
        name = filename(i)
        path = folder / name
        if path.is_symlink() or not path.is_file():
            raise Issue(f"invalid batch file {name}", REBUILD)
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f, strict=True)
                if reader.fieldnames != list(web.FIELDS):
                    raise Issue(
                        f"invalid header in {name}", "restore the original column names and order"
                    )
                rows = list(reader)
        except (csv.Error, UnicodeError) as err:
            raise Issue(f"invalid CSV in {name}", "restore a UTF-8 CSV") from err
        for number, row in enumerate(rows, 2):
            if None in row or None in row.values() or not row["id"] or row["id"] in entries:
                raise Issue(f"malformed or duplicate record in {name} row {number}", REBUILD)
            entries[row["id"]] = Entry(name, number, row)
        if fingerprint(rows) != expected:
            raise Issue(
                f"source rows changed in {name}",
                "restore the original rows and edit only the eight review fields",
            )
    if len(entries) != data["total"]:
        raise Issue("incorrect batch size", REBUILD)
    return settings, entries


def same_decision(b: Obj, row: Row) -> bool:
    fields = ("decision", "identity_match", "evidence_url", "checked_on", "review_note")
    stored = ("web_decision", "web_match", "web_ref", "web_date", "web_note")
    return row["identity_key"] == b["web_key"] and all(
        row[k].strip() == b[v] for k, v in zip(fields, stored, strict=True)
    )


def run_batches(
    n: Net,
    folder: Path,
    *,
    trade: str | None = None,
    region: str | None = None,
    town: str | None = None,
    size: int | None = None,
    apply: bool = False,
) -> Obj:
    """A single scan per run, including when importing decisions from many files."""
    if folder.is_symlink() or (size is not None and size < 1):
        raise Issue("use a private folder and positive batch size")
    requested = dict(trade=trade, region=region, town=town, size=size)
    create = not folder.exists()
    if create:
        if apply:
            raise Issue("batch folder does not exist", "create a queue without --apply first")
        scope: Obj = dict(trade=trade or "", region=region or "", town=town or "", size=size or 25)
        entries: dict[str, Entry] = {}
    else:
        scope, entries = read_folder(folder)
        if any(v is not None and v != scope[k] for k, v in requested.items()):
            raise Issue("batch filters or size differ", "omit filters to resume or use a new folder")

    rows: list[Row] = []
    stats: Obj = {}
    counters: Obj = dict(saved=0, ready=0, applied=0, changed=0, new_pending=0, conflicts=0)
    attention: dict[str, list[int]] = {}
    todo: dict[str, list[int]] = {}
    days = n.s.ttl["negative"]
    total = len(entries)
    indexes(n.db)
    with tx(n.db):
        for b, state, live in web.review_rows(n, scope["trade"], scope["region"], scope["town"], stats):
            entry = entries.pop(b["id"], None)
            if state in web.DECISIONS:
                if entry:
                    counters["saved"] += 1
                    if entry.entered() and not same_decision(b, entry.row):
                        counters["conflicts"] += 1
                        attention.setdefault(entry.file, []).append(entry.record)
                continue
            if create:
                i = len(rows)
                rows.append(live)
                todo.setdefault(filename(i // scope["size"] + 1), []).append(i % scope["size"] + 2)
                continue
            if not entry:
                counters["new_pending"] += 1
                continue
            if any(entry.row[k] != live[k] for k in LOCKED):
                counters["changed"] += 1
                attention.setdefault(entry.file, []).append(entry.record)
                continue
            if not entry.entered():
                todo.setdefault(entry.file, []).append(entry.record)
                continue
            try:
                values = web.check(entry.row, b, days)
            except Issue as err:
                raise Issue(f"{entry.file} row {entry.record} - {err}", err.fix) from err
            if apply:
                n.db.execute("REPLACE INTO website_reviews VALUES(?,?,?,?,?,?,?)", values)
                counters["applied"] += 1
                counters["saved"] += 1
                stats[values[2]] += 1
            else:
                counters["ready"] += 1

    if create:
        publish(folder, scope, rows, stats["attribution"])
        total = len(rows)
    for residual in entries.values():
        attention.setdefault(residual.file, []).append(residual.record)
    first = next(iter(todo), "")
    warning = next(iter(attention), "")
    decisions = {k: stats[k] for k in web.DECISIONS}
    remaining = stats["candidates"] - sum(decisions.values())
    return dict(
        scope=scope,
        candidates=stats["candidates"],
        decisions=decisions,
        remaining=remaining,
        folder_total=total,
        batches=(total + scope["size"] - 1) // scope["size"],
        **counters,
        removed=len(entries),
        unfinished=sum(map(len, todo.values())),
        next_file=first,
        next_rows=sorted(todo.get(first, [])),
        attention_file=warning,
        attention_rows=sorted(attention.get(warning, [])),
        new_folder_needed=bool(counters["changed"] or counters["new_pending"]),
        attribution=stats["attribution"],
    )
