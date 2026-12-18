import asyncio
import os
import platform
import re
import sqlite3
import sys
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import typer

from . import admin
from .config import Issue, settings
from .db import connect, indexes, log, meta, now
from .engine import Query, run
from .enrich.trade import canonical, taxonomy
from .models import Metrics, Obj
from .net import Net
from .output import Options, emit
from .sources import companies_house_api as ch
from .sources import companies_house_bulk as bulk
from .sources import osm, tps

app = typer.Typer(add_completion=False, pretty_exceptions_enable=False, rich_markup_mode=None)
ing = typer.Typer()
sync_app = typer.Typer()
app.add_typer(ing, name="ingest")
app.add_typer(sync_app, name="sync")
opts = Options()
type Action = Callable[[Net], Awaitable[Obj]]
HELP = """leads · UK trade research · no sending
  doctor | stats | purge --older-than 365d
  ingest overture --region London --latest | coverage [--trade roofing]
  ingest directory --file research.csv --report decisions.csv
  first-pass --manifest pages.csv --folder work/pilot [--workbook Review.xlsx]
  website-links [--backfill pages.csv | --snapshot Queue.xlsx | --batch FILE --size 25 [--inspect] | --apply FILE [--prospects FILE]]
  websites [--trade roofing] [--review-file work/sites.csv] [--include-reviewed | --uncertain-only]
  ingest websites --file work/sites.csv
  web-batches --folder work/checks [--trade roofing] [--size 25] [--apply]
  match-site ID --url URL  (read approved text from standard input)
  match-phones  (compare one published business entry per JSON line, locally)
  match-sites  (read approved JSON lines with id, url and text)
  ingest ch-bulk --file CSV_OR_ZIP | --latest
  ingest osm --region London --latest | ingest osm --region UK --file EXTRACT | ingest geo|tps|team --file FILE
  sync ch-new [--since YYYY-MM-DD] [--trade roofing] [--officers]
  find --trade roofing --near LS1 --radius 15 [--channel email] [--limit 20]
  audit --pending | --ids ID...      next --channel email|phone|post
  show ID [--officers] | explain ID | brief ID
  mark ID OUTCOME --channel phone|email [--follow-up YYYY-MM-DD] [--note TEXT]
  suppress --email X | --phone X | --domain X | --company NUMBER
  export --min-score 60 --format csv --out leads.csv
  prospects --trade roofing --out review.csv [--refresh]  (before TPS/CTPS)
  workbooks --reviewed work/review.csv [--folder work]  (Researched.xlsx and Verified.xlsx)
  workbooks [--contacts work/updates.csv] [--file work/checked.csv]  (update both files using the same database)
  finalize --file checked.csv [--reviewed review.csv] [--out cleared.xlsx]
  ingest tps --file screened.csv
  ranked --out leads.csv [--reviewed review.csv] [--high-score 50]  (cleared channels)
Global options  --dry-run --offline --format jsonl|csv|tsv|ids|table --fields a,b --out FILE --debug
See AGENT_USAGE.md for contact rules and location filters."""


def execute(
    name: str,
    action: Action | None = None,
    q: Query | None = None,
    mode: str = "report",
    apis: tuple[str, ...] = (),
    high_score: int | None = None,
    reviewed: Path | None = None,
) -> None:
    started = time.perf_counter()
    s = settings()
    if opts.offline:
        s.online = False
    m = Metrics()
    if q and (q.limit < 1 or q.limit > 200 and not opts.out):
        raise Issue("choose a limit from 1 to 200", "use --out FILE for larger results")
    prospects = bool(q and q.prospects)
    if opts.dry:
        counts = {
            k: s.limits[k][0] for k in apis if s.online and (k != "psi" or s.psi_key and s.psi_shortlist)
        }
        if q and not q.radius and not q.region and not q.county:
            counts.pop("postcodes", None)
        if name in {"osm-latest", "latest"} and s.online:
            counts = {"bulk": min(4, s.limits["bulk"][0])}
        if name.startswith("sync") and s.online:
            counts["ch"] = s.limits["ch"][0]
        if q and s.online:
            sites = min(s.max_sites, len(q.ids) if q.ids else q.limit if q.pending else s.max_sites)
            for key, upper in {
                "dns": sites * 25,
                "psi": min(sites, s.psi_shortlist),
                "web": sites * 32,
            }.items():
                if key in counts:
                    counts[key] = min(counts[key], upper)
        desc = {
            "plan": name,
            "limit": "all qualified" if high_score is not None else q.limit if q else 0,
            "api_upper_bounds": counts,
            "cost_gbp": 0,
            "writes": False,
        }
        if high_score is not None:
            desc["web_review"] = (
                "current independent review plus automated checks or documented directory research"
            )
            desc["high_score"] = high_score
            desc["exports"] = "phone, email-only and contact-free review CSVs"
            if prospects:
                desc["exports"] = (
                    "private research workbook, phone, email-only and screening CSVs"
                    if reviewed
                    else "contact-free review CSV"
                )
                desc["calling_allowed"] = False
                if not s.ch_key:
                    counts.pop("ch", None)
        if name == "workbooks":
            desc.update(
                exports="Researched.xlsx, Verified.xlsx, screening queue, matching CSVs and Do Not Interact",
                limit="all current reviewed records",
                api_upper_bounds={},
            )
        if name == "finalize":
            desc.update(
                exports="cleared Excel workbook, phone, email-only and name-only Do Not Interact CSVs",
                limit="confirmed batch",
                api_upper_bounds={},
            )
        emit([desc], 1, opts, m, time.perf_counter() - started, "report")
        return
    if high_score is not None and not s.lia_approved and not prospects:
        raise Issue("no channels cleared", "complete the campaign review before ranked export")
    if high_score is not None and q and q.online and not s.online:
        raise Issue("refresh requires online mode", "omit --refresh to rank the local cache")
    if reviewed and q:
        from .prospects import load_review

        q.confirmations = load_review(reviewed, s.ttl["negative"])
    if prospects and q and q.online and not s.ch_key:
        print("Companies House refresh skipped. Checking the existing local records only.")
    db = connect(s)
    if q is not None:
        q.spool = bool(
            high_score is not None
            or (opts.out and q.limit > 200 and not (s.online and q.online) and opts.fmt != "table")
        )

    async def perform() -> tuple[list[Obj], int]:
        net = Net(db, s, m)
        try:
            if action:
                return [await action(net)], 1
            if q:
                if name == "next" and q.qualified:
                    import json

                    from .history import prepare
                    from .workbooks import active, reviewed_now

                    fresh = replace(q, spool=True)
                    if active(db):
                        fresh.confirmations = reviewed_now(net, None)[0]
                        fresh.uncontacted = False
                    _, total = await run(net, fresh)
                    total -= prepare(db, channel=q.channel)["removed"]
                    if q.spool:
                        return [], total
                    rows_out = [
                        json.loads(row[0])
                        for row in db.execute(
                            "SELECT payload FROM output_rows ORDER BY score DESC,team_order,id LIMIT ?",
                            (q.limit,),
                        )
                    ]
                    return rows_out, total
                if high_score is not None and q.online:
                    # Enrich before ranking. The small working set is only for optional
                    # PageSpeed. The next pass reads every qualifying row from SQLite.
                    await run(net, replace(q, spool=False, limit=max(20, s.psi_shortlist)))
                    m.needs_web_review = 0
                    return await run(net, replace(q, online=False))
                return await run(net, q)
            raise Issue("missing action")
        finally:
            await net.client.aclose()

    try:
        rows, count = asyncio.run(perform())
        if mode in ("detail", "brief", "explain", "officers") and not rows:
            raise Issue("lead unavailable", "check local coverage and eligibility")
        shown = len(rows)
        if high_score is not None and opts.out and prospects:
            from .prospects import write_prospects

            shown = write_prospects(db, opts.out, high_score, count, m, bool(reviewed))
        elif high_score is not None and opts.out:
            from .history import prepare
            from .ranked import write_ranked

            count -= prepare(db, channel=q.channel if q else "")["removed"]
            shown = write_ranked(db, opts.out, high_score, count, m, started, reviewed=bool(reviewed))
        elif q and q.spool and opts.out:
            from .output import export_stream

            shown = export_stream(db, opts, m, count, q.limit, mode, started)
        else:
            emit(rows, count, opts, m, time.perf_counter() - started, mode)
        if q and q.confirmations is not None:
            print(
                f"# {len(q.confirmations)} confirmed in review / {count} remain eligible for this export"
            )
        log(s, name, shown=shown, matched=count, new=m.new, api=m.calls, partial=sorted(m.partial))
        if m.partial:
            raise SystemExit(5)
    except Issue as e:
        log(s, name, code=e.code, reason=e.label, api=m.calls)
        raise
    finally:
        db.close()


@app.command()
def doctor() -> None:
    async def check(n: Net) -> Obj:
        s = n.s
        usage = {
            r[0]: r[1]
            for r in n.db.execute(
                "SELECT name,count(*) FROM quota WHERE stamp>=? GROUP BY name", (now() - now() % 86400,)
            )
        }
        return dict(
            version="1.13.0",
            python=platform.python_version(),
            sqlite=sqlite3.sqlite_version,
            wal=n.db.execute("PRAGMA journal_mode").fetchone()[0],
            fts5=bool(n.db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]),
            trades=len(taxonomy(s.trades_file)),
            ch_key="set" if s.ch_key else "required_for_live",
            psi_key=bool(s.psi_key),
            contact_url=s.ready,
            online=s.online,
            lia=s.lia_approved,
            places="disabled",
            daily_remaining={k: max(0, v[1] - usage.get(k, 0)) for k, v in s.limits.items()},
            snapshot=meta(n.db, "snapshot") or "none",
            pending_bulk=bool(meta(n.db, "ingesting")),
        )

    execute("doctor", check)


@app.command()
def stats() -> None:
    async def check(n: Net) -> Obj:
        return {
            "osm": n.db.execute("SELECT count(*) FROM osm WHERE id GLOB 'osm:*'").fetchone()[0],
            "website_reviews": n.db.execute("SELECT count(*) FROM website_reviews").fetchone()[0],
            "overture": n.db.execute("SELECT count(*) FROM overture").fetchone()[0],
            **{
                k: n.db.execute(f"SELECT count(*) FROM {k}").fetchone()[0]
                for k in (
                    "business",
                    "directory",
                    "findings",
                    "geo",
                    "scores",
                    "marks",
                    "suppress",
                    "do_not_interact",
                    "purge_log",
                )
            },
        }

    execute("stats", check)


@ing.command("ch-bulk")
def ch_bulk(file: Path | None = None, latest: bool = False, complete: bool = False) -> None:
    if bool(file) == latest:
        raise Issue("choose exactly one snapshot", "use --latest or --file")

    async def ingest(n: Net) -> Obj:
        path, url = (file, "") if file else await bulk.latest(n)
        result = bulk.ingest(
            n.db,
            path,
            url=url,
            complete=complete or latest or path.name.startswith("BasicCompanyDataAsOneFile-"),
        )
        if not result["cached"]:
            result["linked"] = osm.relink(n.db)
        return result

    execute("latest" if latest else "ch-bulk", ingest, apis=("bulk",) if latest else ())


@ing.command("overture")
def overture_ingest(region: str = typer.Option(...), latest: bool = False) -> None:
    """Fetch the London Overture snapshot using the current Geofabrik boundary."""
    from .sources import geofabrik, overture

    if not latest or not geofabrik.london(region):
        raise Issue("choose the Greater London release", "use --region London --latest")
    execute("overture-latest", overture.latest, apis=("bulk", "overture"))


@app.command()
def coverage(trade: str = "", review_file: Path | None = None) -> None:
    """Count London Overture records and repeated numbers without exposing contacts."""
    from .sources import overture

    async def report(n: Net) -> Obj:
        key = canonical(trade, taxonomy(n.s.trades_file))
        result = overture.coverage(n.db, key)
        if review_file:
            if opts.out:
                raise Issue("choose one output", "use --review-file without --out")
            result["review_rows"] = overture.review(n.db, key, review_file)
        return result

    execute("coverage", report)


@ing.command("osm")
def osm_ingest(region: str = typer.Option(...), file: Path | None = None, latest: bool = False) -> None:
    """Fetch the London extract with --region London --latest or use any licensed local extract."""
    from .sources import geofabrik

    if latest and (file or not geofabrik.london(region)):
        raise Issue(
            "automatic download is for Greater London",
            "use --region London --latest or --region REGION --file EXTRACT",
        )

    async def ingest(n: Net) -> Obj:
        if latest:
            path, url = await geofabrik.latest(n)
            return osm.ingest(n.db, n.s, path, "Greater London", source_url=url)
        return osm.ingest(n.db, n.s, file or n.s.osm_file, region)

    execute("osm-latest" if latest else "osm", ingest, apis=("bulk",) if latest else ())


@app.command("websites")
def websites(
    trade: str = "",
    region: str = "",
    town: str = "",
    review_file: Path | None = None,
    include_reviewed: bool = False,
    uncertain_only: bool = False,
) -> None:
    """Prepare the local website check queue and report review coverage."""
    from .site_review import queue

    if opts.out and review_file:
        raise Issue("choose one destination", "use --review-file without --out")

    async def report(n: Net) -> Obj:
        return queue(n, trade, region, town, review_file, include_reviewed, uncertain_only)

    execute("websites", report)


@app.command("first-pass")
def first_pass(
    manifest: Path = typer.Option(...),
    folder: Path = typer.Option(...),
    limit: int = typer.Option(100, min=1),
    size: int = typer.Option(25, min=1),
    workbook: str = "",
    defer_incomplete: bool = typer.Option(
        False, help="Defer missing initial results when ending discovery."
    ),
    exclude_previous: Path | None = typer.Option(
        None, help="Skip the delivered provisional selection from this folder."
    ),
    name_first: bool = typer.Option(
        False, help="Queue exact-phone checks only after the name-and-area check clears."
    ),
    reuse_results: list[Path] | None = typer.Option(
        None, help="Read current search evidence from a prior first-pass folder."
    ),
) -> None:
    """Defer advertised sites and prepare private checks without importing leads."""
    from .first_pass import run as pilot

    if opts.out:
        raise Issue("use --folder and an optional --workbook filename")
    started = time.perf_counter()
    result = (
        {"plan": "first-pass", "limit": limit, "writes": False}
        if opts.dry
        else pilot(
            settings(),
            manifest,
            folder,
            limit,
            size,
            workbook,
            defer_incomplete=defer_incomplete,
            exclude_previous=exclude_previous,
            name_first=name_first,
            reuse_results=tuple(reuse_results or ()),
        )
    )
    emit([result], 1, opts, Metrics(), time.perf_counter() - started, "report")


@app.command("website-links")
def website_links(
    backfill: Path | None = typer.Option(None, help="Replay only the saved pilot's linked prefilter."),
    backfill_checks: Path | None = typer.Option(
        None, help="Preserve held and pending cases from a saved first-pass folder."
    ),
    snapshot: Path | None = typer.Option(
        None, help="Save a private queue workbook without reviewing links."
    ),
    batch: Path | None = typer.Option(None, help="Start an explicitly requested JSONL review batch."),
    size: int = typer.Option(25, min=1),
    held: bool = typer.Option(False, help="Revisit previously held entries instead of new ones."),
    inspect_links: bool = typer.Option(
        False, "--inspect", help="Inspect permitted sites in this batch only."
    ),
    apply: Path | None = typer.Option(None, help="Save individual outcomes from a completed batch."),
    prospects: Path | None = typer.Option(
        None, help="Write pending individual phone reviews to a fresh CSV."
    ),
) -> None:
    """Website Links to Check Later. With no options, display counts only."""
    from . import website_link_review as review
    from . import website_links as queue

    if (
        opts.out
        or sum(bool(x) for x in (backfill, backfill_checks, snapshot, batch, apply)) > 1
        or ((held or inspect_links) and not batch)
        or (prospects and (backfill or backfill_checks or snapshot or batch))
    ):
        raise Issue("choose one website-links action", "see website-links --help")
    if not settings().database.is_file():
        raise Issue("existing Leaflume database required")

    async def process(n: Net) -> Obj:
        info: Obj = {}
        if backfill:
            return queue.backfill(n.db, n.s, backfill)
        if backfill_checks:
            return queue.backfill_checks(n.db, n.s, backfill_checks)
        if snapshot:
            info["snapshot_rows"] = review.snapshot(n, snapshot)
        if batch:
            info.update(await review.batch(n, batch, size, held, inspect_links))
        if apply:
            info["applied"] = review.apply(n, apply)
        if prospects:
            info["prospects_written"] = await review.prospects(n, prospects)
        return queue.summary(n.db) | info

    execute("website-links", process, apis=("web", "dns") if inspect_links else ())


@app.command("web-batches")
def web_batches(
    folder: Path = typer.Option(...),
    trade: str | None = None,
    region: str | None = None,
    town: str | None = None,
    size: int | None = typer.Option(None, min=1),
    apply: bool = False,
) -> None:
    """Create or resume private website review batches. Use --apply to commit decisions."""
    from .web_batches import run_batches

    if opts.out:
        raise Issue("choose one destination", "use --folder without --out")

    async def report(n: Net) -> Obj:
        return run_batches(n, folder, trade=trade, region=region, town=town, size=size, apply=apply)

    execute("web-batches-apply" if apply else "web-batches", report)


@app.command("match-site")
def match_site(id: str, url: str = typer.Option(...)) -> None:
    """Compare a possible company page with a queued business, without saving the text."""
    from .site_review import compare

    async def match(n: Net) -> Obj:
        if sys.stdin.isatty():
            raise Issue("missing page text", "pipe an approved excerpt through standard input")
        return compare(n, id, url, sys.stdin.read(100001))

    execute("match-site", match)


@app.command("match-phones")
def match_phones() -> None:
    """Read approved JSON lines containing id, url and one business entry in text."""
    from .site_review import MAX_INPUT, compare_many

    async def match(n: Net) -> Obj:
        if sys.stdin.isatty():
            raise Issue("missing listing text", "pipe JSON lines with id, url and text")
        return compare_many(n, sys.stdin.read(MAX_INPUT + 1), phone_links=True)

    execute("match-phones", match)


@app.command("match-sites")
def match_sites() -> None:
    """Compare several first-party excerpts locally, from JSON lines on standard input."""
    from .site_review import MAX_INPUT, compare_many

    async def match(n: Net) -> Obj:
        if sys.stdin.isatty():
            raise Issue("missing page text", "pipe approved JSON lines with id, url and text")
        return compare_many(n, sys.stdin.read(MAX_INPUT + 1))

    execute("match-sites", match)


@ing.command("directory")
def ingest_directory(file: Path = typer.Option(...), report: Path = typer.Option(...)) -> None:
    """Import reviewed directory evidence and write per-row decisions without contacts."""
    from .sources.directory import ingest

    async def save(n: Net) -> Obj:
        return ingest(n, file, report)

    execute("directory", save)


@ing.command("websites")
def ingest_websites(file: Path = typer.Option(...)) -> None:
    """Import dated web decisions recorded by Codex or an authorised reviewer."""
    from .site_review import ingest

    async def save(n: Net) -> Obj:
        return ingest(n, file)

    execute("ingest-websites", save)


@app.command("workbooks")
def workbooks(
    reviewed: Path | None = typer.Option(
        None, help="Completed Codex review to add or update by business ID."
    ),
    file: Path | None = typer.Option(None, help="New dated TPS and CTPS return."),
    contacts: Path | None = typer.Option(None, help="Completed copy of Contact-updates.csv."),
    folder: Path | None = typer.Option(
        None, help="First run output folder. Defaults to the review folder."
    ),
    high_score: int | None = typer.Option(
        None, min=0, max=100, help="Remember this High threshold. Default 50."
    ),
) -> None:
    """Add reviewed leads, import screening results, or refresh the same two Excel files."""
    from .workbooks import update

    if opts.out or opts.fmt or opts.fields:
        raise Issue("workbooks uses fixed files", "use --folder on the first run and omit --out")

    async def process(n: Net) -> Obj:
        return await update(n, folder, reviewed, file, high_score, contacts)

    execute("workbooks", process)


@app.command("finalize")
def finalize(
    file: Path = typer.Option(..., help="Returned CSV with actual TPS and CTPS results."),
    reviewed: Path | None = typer.Option(
        None, help="Completed review. Defaults to review.csv beside the results."
    ),
    out: Path | None = typer.Option(None, help="New Excel file. Defaults to <results>-cleared.xlsx."),
    high_score: int | None = typer.Option(
        None, min=0, max=100, help="Highlight every lead scoring at least this much."
    ),
) -> None:
    """Apply checks, write the two-tab workbook and export the separate Do Not Interact list."""
    from .finalize import finish

    dest = out or file.with_name(file.stem + "-cleared.xlsx")
    if dest.suffix.lower() != ".xlsx" or opts.fmt or opts.fields:
        raise Issue(
            "finalize uses a fixed Excel layout", "use --out FILE.xlsx without --format or --fields"
        )

    async def process(n: Net) -> Obj:
        from .workbooks import active, update

        if active(n.db):
            if out:
                raise Issue("two workbooks already active", "omit --out to update the current pair")
            return await update(n, reviewed=reviewed, file=file, high_score=high_score)
        return await finish(
            n,
            file,
            reviewed or file.with_name("review.csv"),
            dest,
            50 if high_score is None else high_score,
        )

    execute("finalize", process)


@ing.command("tps")
def screening(file: Path = typer.Option(...)) -> None:
    async def ingest(n: Net) -> Obj:
        from .workbooks import active, update

        if active(n.db):
            if opts.out or opts.fields or opts.fmt:
                raise Issue("active workbook update", "omit global output options")
            return await update(n, file=file)
        return {"screened": tps.import_results(n.db, file, screen_days=n.s.screen_days)}

    execute("tps", ingest)


@ing.command("team")
def team_ingest(file: Path = typer.Option(...)) -> None:
    """Import dated employee counts from CSV or a local accounts filing or ZIP."""
    from .sources import team

    async def ingest(n: Net) -> Obj:
        return team.ingest(n.db, file)

    execute("team", ingest)


@ing.command("geo")
def geo(file: Path = typer.Option(...)) -> None:
    async def ingest(n: Net) -> Obj:
        return {"postcodes": admin.load_geo(n.db, n.s, file)}

    execute("geo", ingest)


@sync_app.command("ch-new")
def sync(since: str = "", trade: str = "", location: str = "", officers: bool = False) -> None:
    async def update(n: Net) -> Obj:
        n.check("ch")
        result = await ch.sync(n, since, canonical(trade, taxonomy(n.s.trades_file)), location, officers)
        indexes(n.db)
        if result["changed"]:
            result["linked"] = osm.relink(n.db)
        return result

    execute("sync-ch", update, apis=("ch",))


@app.command()
def find(
    trade: str = "",
    near: str = "",
    radius: float | None = None,
    town: str = "",
    county: str = "",
    region: str = "",
    min_score: int = 0,
    new_only: bool = False,
    since: str = "",
    limit: int = 20,
    channel: str = "",
    site: str = "",
    uncontacted: bool = False,
) -> None:
    """Rank companies. Radius is in miles. Use --near for postcode area, district or full postcode."""
    q = Query(
        trade,
        near,
        radius,
        town,
        county,
        region,
        min_score,
        new_only,
        since,
        channel,
        site,
        uncontacted,
        online=True,
        limit=limit,
    )
    execute("find", q=q, mode="list", apis=("ch", "postcodes", "dns", "web", "psi"))


@app.command("next")
def next_leads(
    channel: str = typer.Option(...),
    limit: int = 20,
    trade: str = "",
    near: str = "",
    town: str = "",
    county: str = "",
    region: str = "",
    radius: float | None = None,
    min_score: int = 0,
    site: str = "",
) -> None:
    execute(
        "next",
        q=Query(
            trade,
            near,
            radius,
            town,
            county,
            region,
            min_score,
            channel=channel,
            site=site,
            uncontacted=True,
            qualified=channel in ("email", "phone"),
            limit=limit,
        ),
        mode="post" if channel == "post" else "list",
    )


@app.command()
def audit(
    pending: bool = False,
    ids: bool = False,
    items: list[str] | None = typer.Argument(None),
    limit: int = 20,
    trade: str = "",
    near: str = "",
) -> None:
    if ids == pending or ids != bool(items):
        raise Issue("choose one audit mode", "use --pending or --ids ID...")
    if not opts.dry and (opts.offline or not settings().online):
        raise Issue("audit requires online mode", "configure credentials and a crawler contact URL")
    execute(
        "audit",
        q=Query(
            trade=trade, near=near, ids=tuple(items or ()), pending=pending, online=True, limit=limit
        ),
        mode="detail" if ids else "list",
        apis=("dns", "web", "psi"),
    )


@app.command()
def export(
    min_score: int = 0,
    limit: int | None = None,
    trade: str = "",
    near: str = "",
    town: str = "",
    county: str = "",
    region: str = "",
    channel: str = "",
    site: str = "",
    radius: float | None = None,
) -> None:
    if not opts.out:
        raise Issue("destination required", "supply --out FILE")
    if not opts.fmt:
        opts.fmt = opts.out.suffix[1:] if opts.out.suffix in (".csv", ".tsv", ".ids") else "jsonl"
    execute(
        "export",
        q=Query(
            trade,
            near,
            radius,
            town,
            county,
            region,
            min_score,
            channel=channel,
            site=site,
            limit=limit if limit is not None else sys.maxsize,
        ),
        mode="post" if channel == "post" else "list",
    )


@app.command(
    "prospects",
    help="Rank before TPS/CTPS. Add --reviewed FILE to export confirmed numbers for screening only.",
)
@app.command(
    "ranked",
    help="Export contacts with current channel clearance. Use --reviewed FILE to stay within a confirmed batch.",
)
def ranked(
    ctx: typer.Context,
    reviewed: Path | None = typer.Option(
        None, help="Completed private Codex review CSV from prospects."
    ),
    high_score: int = typer.Option(
        50, min=0, max=100, help="Minimum score to label High. Includes every qualified lead."
    ),
    trade: str = "",
    near: str = "",
    radius: float | None = None,
    town: str = "",
    county: str = "",
    region: str = "",
    channel: str = "",
    site: str = "",
    since: str = "",
    new_only: bool = False,
    uncontacted: bool = False,
    refresh: bool = typer.Option(
        False, help="Run online discovery and checks first, reusing the cache."
    ),
) -> None:
    """Rank businesses without a site. Write phone, email-only and review CSV files."""
    prospects = ctx.info_name == "prospects"
    if prospects and channel:
        raise Issue("prospects separates phone and email automatically", "omit --channel")
    if prospects and reviewed and not opts.out and not refresh:
        if any((trade, near, radius, town, county, region, site, since, new_only, uncontacted)):
            raise Issue(
                "review scope already set",
                "apply filters when creating the review, then use workbooks --reviewed FILE",
            )
        workbooks(reviewed, None, None, None, high_score if high_score != 50 else None)
        return
    if reviewed and refresh:
        raise Issue("refresh before review", "use a fresh prospects file after refreshing")
    if (
        reviewed
        and opts.out
        and any(
            reviewed.resolve() == opts.out.with_name(opts.out.stem + suffix).resolve()
            for suffix in (opts.out.suffix, "-review.csv", "-email-only.csv", "-screening.csv")
        )
    ):
        raise Issue("keep the review file separate", "choose a fresh destination")
    if channel and channel not in ("email", "phone"):
        raise Issue("ranked requires phone or email", "use phone or email, or omit --channel for both")
    if site and set(site.split(",")) - {"no_site", "social_only"}:
        raise Issue("ranked is for businesses without a website", "use find for other website states")
    if not opts.out or opts.out.suffix.lower() != ".csv" or opts.fmt not in ("", "csv") or opts.fields:
        raise Issue("ranked uses fixed CSV columns", "use ranked --out leads.csv without --fields")
    execute(
        "prospects" if prospects else "ranked",
        reviewed=reviewed,
        q=Query(
            prospects=prospects,
            trade=trade,
            near=near,
            radius=radius,
            town=town,
            county=county,
            region=region,
            channel=channel,
            site=site,
            since=since,
            new_only=new_only,
            uncontacted=uncontacted,
            online=refresh,
            qualified=True,
            limit=sys.maxsize,
        ),
        high_score=high_score,
        apis=("ch", "postcodes", "dns", "web", "psi") if refresh else (),
    )


@app.command()
def show(id: str, officers: bool = False, refresh: bool = False) -> None:
    if refresh and not opts.dry and (opts.offline or not settings().online):
        raise Issue("profile refresh requires online mode")
    execute(
        "show",
        q=Query(ids=(id,), officers=officers, refresh=refresh, online=officers or refresh),
        mode="officers" if officers else "detail",
        apis=("ch",) if officers or refresh else (),
    )


@app.command()
def explain(id: str) -> None:
    execute("explain", q=Query(ids=(id,)), mode="explain")


@app.command()
def brief(id: str) -> None:
    execute("brief", q=Query(ids=(id,)), mode="brief")


@app.command()
def mark(
    id: str, stage: str, channel: str = typer.Option(...), note: str = "", follow_up: str = ""
) -> None:
    from uuid import uuid4

    from .db import tx
    from .history import STAGES, key, log_event
    from .workbooks import active, update

    stage = stage.strip().lower().replace(" ", "_")
    if opts.out:
        raise Issue("mark requires no output file")
    if stage not in STAGES or channel not in ("phone", "email", "post"):
        raise Issue("unknown stage or channel")

    async def change(n: Net) -> Obj:
        if active(n.db) and channel != "post":
            return await update(n, event=(id, channel, stage, follow_up, note.strip()))
        results, _ = await run(n, Query(ids=(id,)))
        if not results:
            raise Issue("lead unavailable")
        r = results[0]
        if stage in {"contacted", "no_answer", "sent", "voicemail", "callback"} and channel not in r[
            "channels"
        ].split("|"):
            raise Issue("channel withheld", "check eligibility before recording outreach")
        with tx(n.db):
            log_event(
                n.db,
                r["id"],
                r["name"],
                channel,
                stage,
                follow_up,
                note.strip(),
                key(channel, r.get(channel, "")),
                uuid4().hex,
            )
        return {"id": r["id"], "stage": stage, "channel": channel}

    execute("mark", change)


@app.command()
def suppress(email: str = "", phone: str = "", domain: str = "", company: str = "") -> None:
    pairs = [
        (k, v)
        for k, v in [("email", email), ("phone", phone), ("domain", domain), ("company", company)]
        if v
    ]
    if len(pairs) != 1:
        raise Issue("choose one suppression value")

    async def change(n: Net) -> Obj:
        admin.block(n.db, *pairs[0])
        return {"suppressed": True, "scope": pairs[0][0]}

    execute("suppress", change)


@app.command()
def purge(older_than: str = "") -> None:
    if older_than and not re.fullmatch(r"[1-9]\d*d", older_than):
        raise Issue("invalid retention", "use 365d")

    async def remove(n: Net) -> Obj:
        return admin.purge(n.db, n.s, int(older_than[:-1]) if older_than else n.s.retention_days)

    execute("purge", remove)


def parse(argv: list[str]) -> list[str]:
    global opts
    opts = Options()
    rest = []
    it = iter(argv)
    for arg in it:
        k, sep, val = arg.partition("=")
        if k in ("--format", "--fields", "--out"):
            value = val if sep else next(it, "")
            if not value:
                raise Issue("missing option value")
            if k == "--format":
                opts.fmt = value
            elif k == "--fields":
                opts.fields = value
            else:
                opts.out = Path(value)
        elif arg == "--dry-run":
            opts.dry = True
        elif arg == "--debug":
            opts.debug = True
        elif arg == "--offline":
            opts.offline = True
        else:
            rest.append(arg)
    # The finalize command owns its workbook option. Keep the generic report on stdout.
    if rest[:1] == ["finalize"] and opts.out is not None:
        rest.append("--out=" + str(opts.out))
        opts.out = None
    opts.validate()
    return rest


def main() -> None:
    os.umask(0o077)
    try:
        args = parse(sys.argv[1:])
        if args in ([], ["--help"], ["-h"]):
            print(HELP)
            return
        app(args=args, prog_name="leads", standalone_mode=False)
        return
    except KeyboardInterrupt:
        print("ERR interrupted: stopped safely → run the same command to resume")
        raise SystemExit(5) from None
    except Exception as err:
        if opts.debug:
            traceback.print_tb(err.__traceback__, limit=8)
        if isinstance(err, Issue):
            problem = err
        elif isinstance(err, FileNotFoundError):
            problem = Issue("input unavailable", "check file paths")
        elif isinstance(err, sqlite3.Error):
            problem = Issue(
                "database unavailable", "check the database path and available space", 4, "database"
            )
        elif isinstance(err, (ValueError, TypeError, OSError)) or type(err).__module__.startswith(
            ("click", "typer")
        ):
            problem = Issue(
                "invalid options, file or configuration", "run leads --help and check the input"
            )
        else:
            problem = Issue("operation failed", "check the input and log", 4, "operation")
        print(f"ERR {problem.label}: {problem} → {problem.fix}")
        raise SystemExit(problem.code) from None


if __name__ == "__main__":
    main()
