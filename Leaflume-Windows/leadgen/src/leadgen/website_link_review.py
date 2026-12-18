"""Explicit, resumable website-link review. No automatic ownership or phone approval."""

import json
import sqlite3
from collections import Counter
from pathlib import Path

from .compliance import remember
from .config import Issue
from .db import indexes, meta, tx
from .engine import Query, run
from .enrich import website_finder
from .enrich.contacts import phone, root
from .evidence import clean
from .first_pass import Existing, current, read, save
from .first_pass_review import DIRECTORIES
from .models import Obj, compact
from .net import Net
from .prospects import write_prospects
from .site_review import Clues, compare_text, today, valid_url
from .sources import directory
from .sources.listing_cards import identity
from .website_links import entries, evidence, listing, restricted, review_urls, urls


def private_path(n: Net, path: Path, suffix: str) -> None:
    live = json.loads(meta(n.db, "current_workbooks") or "{}").get("path")
    if path.suffix.lower() != suffix or path.exists() or path.is_symlink():
        raise Issue("choose a fresh private " + suffix + " filename")
    if any(
        folder and path.resolve().is_relative_to(Path(folder).resolve())
        for folder in (live, n.s.workbook_folder)
    ):
        raise Issue("keep website review files outside the live exports")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)


def template(item: Obj, old: Existing, db: sqlite3.Connection) -> Obj:
    src = item["sources"][0]
    draft = dict.fromkeys((*directory.COLUMNS, "map_id"), "")
    draft.update(
        business=src["name"],
        listing_url=src["profile"],
        town=src["town"],
        postcode=src["postcode"],
        trade=src["trade"],
        phones="0" + src["number"][3:],
    )
    notes = set()
    for source in item["sources"]:
        state, reason = old.check(db, listing(source))
        if state:
            notes.add(reason)
        if source["problem"]:
            notes.add(source["problem"])
    if len({s["number"] for s in item["sources"]}) > 1:
        notes.add("Multiple published numbers. Verify each line independently.")
    return dict(
        id=item["id"],
        revision=item["revision"],
        use="DO NOT CALL",
        sources=item["sources"],
        warnings=sorted(notes),
        previous_reason=item["reason"],
        saved_evidence=evidence(db, item["id"]),
        other_website=None,
        outcome="",
        reason="",
        checked_on="",
        checks=[
            dict(advertised=url, destination="", access="", ownership="", reason="")
            for url in review_urls(db, item)
        ],
        directory=draft,
    )


async def inspect(n: Net, row: Obj, check: Obj) -> None:
    """Record signals only. Existing network policy checks DNS, redirects, robots and permitted hosts."""
    url = check["advertised"]
    if not n.s.online or not n.s.ready or not valid_url(url, True) or root(url) in DIRECTORIES:
        check["access"] = "manual_check_needed"
        return
    try:
        page = await website_finder.readpage(n, url)
        dest = page["url"]
        if not valid_url(dest, True):
            raise PermissionError
        check.update(
            destination=dest,
            access="parked" if page["parked"] else "opened",
            inspected_on=today().isoformat(),
        )
        if not page["parked"]:
            signals = set()
            for src in row["sources"]:
                b = dict(
                    id=row["id"],
                    name=src["name"],
                    trading_names=[],
                    phones=[src["number"]],
                    pc=compact(src["postcode"]),
                    address="",
                )
                evidence = compare_text(b, dest, page["text"][:100000])
                signals.update(evidence["identity_matches"])
            check["identity_matches"] = sorted(signals)
    except (Issue, LookupError, OSError, ValueError, PermissionError):
        check["access"] = "unresolved"


async def batch(n: Net, path: Path, size: int, held: bool, inspect_links: bool) -> Obj:
    private_path(n, path, ".jsonl")
    rows = []
    old = Existing(n.db)
    for item in entries(n.db):
        if item["state"] != ("held" if held else "deferred") or restricted(n.db, old, item):
            continue
        rows.append(template(item, old, n.db))
        if len(rows) >= size:
            break
    with path.open("x", encoding="utf-8") as f:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=f)
    if inspect_links:
        for row in rows:
            for check in row["checks"]:
                await inspect(n, row, check)
            save(path, rows)
    return dict(
        batch_rows=len(rows),
        links=sum(len(r["checks"]) for r in rows),
        opened=sum(c["access"] == "opened" for r in rows for c in r["checks"]),
    )


def validate_links(row: Obj, days: int, expected: list[str]) -> list[Obj]:
    checks = row.get("checks")
    if (
        not isinstance(checks, list)
        or not all(isinstance(c, dict) and isinstance(c.get("advertised"), str) for c in checks)
        or sorted(c["advertised"] for c in checks) != expected
    ):
        raise Issue("advertised links missing or changed")
    if not current(row.get("checked_on", ""), days):
        raise Issue("current link review date required")
    if (
        not isinstance(row.get("reason"), str)
        or len(row["reason"]) < 12
        or not clean(row["reason"], 500)
    ):
        raise Issue("specific outcome reason required")
    evidence = []
    for check in checks:
        record = {
            k: check.get(k, "") for k in ("advertised", "destination", "access", "ownership", "reason")
        }
        if not all(isinstance(value, str) for value in record.values()):
            raise Issue("invalid link result")
        if record["destination"] and not valid_url(record["destination"], False):
            raise Issue("clean public destination URL required")
        if record["reason"] and not clean(record["reason"], 500):
            raise Issue("keep personal details outside link notes")
        if record["access"] not in {
            "",
            "manual_check_needed",
            "unresolved",
            "parked",
            "opened",
            "blocked",
            "failed",
        }:
            raise Issue("invalid access result")
        if record["ownership"] not in {"", "business", "other", "directory", "social", "uncertain"}:
            raise Issue("invalid ownership result")
        evidence.append(record)
    return evidence


def resolved(check: Obj) -> bool:
    return bool(check["destination"] and check["access"] == "opened" and len(check["reason"]) >= 12)


def reviewed_directory(item: Obj, row: Obj, checks: list[Obj]) -> dict[str, str]:
    for check in checks:
        if not resolved(check) or check["ownership"] not in {"other", "directory", "social"}:
            raise directory.Decision(
                "held", "Unresolved advertised link. Check destination and ownership"
            )
        domain = root(check["destination"])
        if check["ownership"] == "social" and domain not in website_finder.SOCIAL:
            raise directory.Decision(
                "held", "Social profile destination does not match a supported platform"
            )
        if check["ownership"] == "directory" and domain not in DIRECTORIES:
            raise directory.Decision("held", "Verify the directory destination independently")
    raw = row.get("directory")
    if not isinstance(raw, dict) or not all(
        isinstance(raw.get(k, ""), str) for k in (*directory.COLUMNS, "map_id")
    ):
        raise Issue("invalid directory evidence")
    data = {k: raw.get(k, "").strip() for k in (*directory.COLUMNS, "map_id")}
    sources = [
        s
        for s in item["sources"]
        if s["profile"] == data["listing_url"]
        and identity(s["name"]) == identity(data["business"])
        and s["trade"] == data["trade"]
    ]
    lines = {phone(line) for line in directory.parts(data["phones"])}
    if not sources or not lines or not lines.issubset({s["number"] for s in sources}) or data["emails"]:
        raise directory.Decision(
            "held", "Reconcile the business, listing, trade and published phone with the queue"
        )
    if data["region"].casefold() not in {"greater london", "london"}:
        raise directory.Decision("held", "Verify Greater London coverage")
    data.update(checked_on=row["checked_on"], decision="no_site_found")
    return data


def apply(n: Net, path: Path) -> Obj:
    if not path.is_file() or path.suffix.lower() != ".jsonl":
        raise Issue("expected a saved website-links review batch")
    if meta(n.db, "ingesting"):
        raise Issue("finish the active register import first")
    rows = read(path)
    counts: Counter[str] = Counter()
    if any(r.get("outcome") == "no_site_found" for r in rows):
        indexes(n.db)
    with tx(n.db):
        old = Existing(n.db)
        clues = Clues(n.db)
        for row in rows:
            outcome = row.get("outcome")
            if not outcome:
                counts["untouched"] += 1
                continue
            if outcome not in ("held", "found", "no_site_found"):
                raise Issue("choose held, found or no_site_found")
            saved = n.db.execute("SELECT * FROM website_links WHERE id=?", (row["id"],)).fetchone()
            if (
                not saved
                or saved["revision"] != row["revision"]
                or saved["state"] not in ("deferred", "held")
            ):
                counts["stale_or_completed"] += 1
                continue
            item = dict(saved) | {"sources": json.loads(saved["sources"])}
            if restricted(n.db, old, item):
                n.db.execute("DELETE FROM website_links WHERE id=?", (row["id"],))
                counts["withheld"] += 1
                continue
            checks = validate_links(row, n.s.ttl["negative"], review_urls(n.db, item))
            state, reason, ident = "held", row["reason"], ""
            if outcome == "found":
                other = row.get("other_website")
                if (
                    isinstance(other, dict)
                    and isinstance(other.get("destination"), str)
                    and (isinstance(other.get("reason"), str) and clean(other["reason"], 500))
                ):
                    checks.append(other | {"advertised": ""})
                if any(
                    resolved(c)
                    and c["ownership"] == "business"
                    and valid_url(c["destination"], True)
                    and root(c["destination"]) not in DIRECTORIES
                    for c in checks
                ):
                    state = "excluded"
                else:
                    reason = "A currently accessible site and specific business ownership evidence are required"
            if outcome == "no_site_found":
                try:
                    data = reviewed_directory(item, row, checks)
                    with tx(n.db):
                        directory.import_row(n, data, clues)
                    state, ident = "awaiting_review", directory.identifier(data)
                except directory.Decision as d:
                    if d.blocked:
                        remember(n.db, d.blocked)
                    state, reason = ("excluded" if d.outcome == "excluded" else "held"), d.reason
                except Issue as err:
                    reason = str(err)
            history = dict(checks=checks, reason=row["reason"], decision=outcome, result=reason)
            n.db.execute(
                "INSERT INTO website_link_reviews VALUES(?,?,?,?,?)",
                (item["id"], item["revision"], row["checked_on"], state, json.dumps(history)),
            )
            n.db.execute(
                "UPDATE website_links SET state=?,reason=?,lead_id=?,revision=revision+1 WHERE id=?",
                (state, reason, ident, item["id"]),
            )
            counts[state] += 1
    return dict(counts)


async def prospects(n: Net, path: Path) -> int:
    """Resume the normal individual review and match-phones workflow for these IDs only."""
    private_path(n, path, ".csv")
    ids = tuple(
        r[0]
        for r in n.db.execute("SELECT DISTINCT lead_id FROM website_links WHERE state='awaiting_review'")
    )
    if not ids:
        return 0
    _, total = await run(n, Query(qualified=True, prospects=True, ids=ids, spool=True, limit=len(ids)))
    return write_prospects(n.db, path, 50, total, n.m, False)


def snapshot(n: Net, path: Path) -> int:
    """A private view, never a source of review decisions or screening data."""
    import tempfile

    import xlsxwriter

    from .delivery import publish

    private_path(n, path, ".xlsx")
    old = Existing(n.db)
    items = [
        r
        for r in entries(n.db)
        if r["state"] in {"deferred", "held", "awaiting_review"} and not restricted(n.db, old, r)
    ]
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with xlsxwriter.Workbook(
            str(staged), {"strings_to_formulas": False, "strings_to_urls": False, "tmpdir": tmp}
        ) as book:
            head = book.add_format(
                {"bold": True, "font_color": "white", "bg_color": "#193A51", "valign": "vcenter"}
            )
            warn = book.add_format(
                {"bold": True, "font_color": "#902815", "bg_color": "#FFF1E7", "valign": "vcenter"}
            )
            text = book.add_format({"valign": "vcenter", "text_wrap": True, "num_format": "@"})
            jump = book.add_format({"font_color": "#006A73", "underline": 1, "valign": "vcenter"})
            main = book.add_worksheet("Website Links to Check Later")
            source = book.add_worksheet("Sources")
            for sheet, labels, widths in (
                (
                    main,
                    [
                        "Use",
                        "Business",
                        "Trade",
                        "Area",
                        "Published phone",
                        "Status",
                        "Date found",
                        "Advertised website",
                        "All sources",
                        "Reason",
                        "Queue ID",
                    ],
                    [18, 36, 16, 42, 18, 19, 15, 48, 17, 42, 32],
                ),
                (
                    source,
                    [
                        "Use",
                        "Business",
                        "Trade",
                        "Area",
                        "Published phone",
                        "Directory page",
                        "Profile",
                        "Advertised website",
                        "Date found",
                        "Last seen",
                        "Queue ID",
                    ],
                    [18, 36, 16, 42, 18, 24, 18, 48, 15, 15, 32],
                ),
            ):
                sheet.write_row(0, 0, labels, head)
                for col, width in enumerate(widths):
                    sheet.set_column(col, col, width)
                sheet.set_row(0, 28)
                sheet.freeze_panes(1, 2)
                sheet.hide_gridlines(2)
                sheet.set_zoom(85)
            offset = 1
            for i, item in enumerate(items, 1):
                main.set_row(i, 54)
                main.write_string(i, 0, "DO NOT CALL", warn)
                sources = item["sources"]
                first = sources[0]
                lines = list(dict.fromkeys("0" + s["number"][3:] for s in sources))
                main.write_row(
                    i,
                    1,
                    [
                        first["name"],
                        first["trade"],
                        first["area"],
                        "\n".join(lines),
                        item["state"],
                        item["found_on"],
                        "\n".join(urls(item)),
                    ],
                    text,
                )
                main.write_url(i, 8, f"internal:Sources!A{offset + 1}", jump, f"View {len(sources)}")
                main.write_row(i, 9, [item["reason"], item["id"]], text)
                for src in sources:
                    source.set_row(offset, 52)
                    source.write_string(offset, 0, "DO NOT CALL", warn)
                    source.write_row(
                        offset,
                        1,
                        [src["name"], src["trade"], src["area"], "0" + src["number"][3:]],
                        text,
                    )
                    source.write_url(offset, 5, src["source"], jump, root(src["source"]))
                    source.write_url(offset, 6, src["profile"], jump, "View profile")
                    source.write_row(
                        offset,
                        7,
                        ["\n".join(src["sites"]), src["captured"], src["last_seen"], item["id"]],
                        text,
                    )
                    offset += 1
            main.autofilter(0, 0, max(1, len(items)), 10)
            source.autofilter(0, 0, max(1, offset - 1), 10)
        publish([staged], [path])
    return len(items)
