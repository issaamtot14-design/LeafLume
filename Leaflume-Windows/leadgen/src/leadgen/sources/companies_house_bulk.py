import re
import shutil
import sqlite3
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import httpx

from ..config import Issue
from ..db import UPSERT, indexes, meta, now, putmeta, source, tx
from ..jobs import checkpoint, progress
from ..models import Obj
from ..net import Net

ROOT = "https://download.companieshouse.gov.uk/"


@contextmanager
def csvfile(p: Path) -> Iterator[Path]:
    if p.suffix.lower() != ".zip":
        yield p
        return
    with zipfile.ZipFile(p) as z, tempfile.TemporaryDirectory() as out:
        entries = [f for f in z.infolist() if f.filename.lower().endswith(".csv")]
        if len(entries) != 1 or entries[0].file_size > 7_000_000_000:
            raise Issue("unexpected bulk archive", "supply one official CSV or one-file ZIP")
        target = Path(out) / "bulk.csv"
        with z.open(entries[0]) as r, target.open("wb") as w:
            shutil.copyfileobj(r, w, 1024 * 1024)
        yield target


def ingest(db: sqlite3.Connection, p: Path, *, url: str = "", complete: bool = False) -> Obj:
    import polars as pl

    from ..db import fileid

    key = "ch-bulk:" + fileid(p) + ":" + str(complete)
    start, done = progress(db, key)
    if done:
        indexes(db)
        return {"rows": start - int(meta(db, key + "-skips") or 0), "changed": 0, "cached": True}
    stamp = now()
    match = re.search(r"(\d{4}-\d\d-\d\d)", p.name)
    day = match.group(1) if match else date.today().isoformat()
    if complete and meta(db, "snapshot") > day:
        raise Issue("older snapshot", "use a more recent file")
    if complete and not url and p.name.startswith("BasicCompanyDataAsOneFile-"):
        url = ROOT + p.name
    origin = source(db, "ch-bulk", url or p.resolve().as_uri(), key)
    count = changed = 0
    skipped = int(meta(db, key + "-skips") or 0)
    if not meta(db, "ingesting"):
        putmeta(
            db,
            "refresh",
            str(int(bool(db.execute("SELECT 1 FROM business WHERE id GLOB 'ch:*' LIMIT 1").fetchone()))),
        )
    if meta(db, "ingesting") not in ("", key):
        raise Issue("another snapshot is incomplete", "resume the previous file first")
    refresh = complete and meta(db, "refresh") == "1"
    with csvfile(p) as path:
        frame = pl.scan_csv(
            path,
            infer_schema=False,
            truncate_ragged_lines=True,
            encoding="utf8-lossy",
            low_memory=True,
            with_column_names=lambda cols: [k.lower().strip() for k in cols],
        )
        cols = set(frame.collect_schema().names())
        required = {
            "companyname",
            "companynumber",
            "companycategory",
            "companystatus",
            "regaddress.postcode",
            "siccode.sictext_1",
        }
        if required - cols:
            raise Issue("unexpected Companies House columns", "use the official company data CSV")

        def val(k: str) -> pl.Expr:
            return pl.col(k).fill_null("").str.strip_chars() if k in cols else pl.lit("")

        def addr(k: str) -> pl.Expr:
            return val("regaddress." + k)

        pc = addr("postcode").str.to_uppercase().str.replace_all(r"[^A-Z0-9]", "")
        address = (
            pl.concat_str(
                [addr(k) for k in ("careof", "pobox", "addressline1", "addressline2")], separator=" "
            )
            .str.replace_all(r"\s+", " ")
            .str.strip_chars()
        )
        fields = [
            pl.lit("ch:") + val("companynumber").str.to_uppercase(),
            val("companyname"),
            val("companycategory"),
            val("companystatus").str.to_lowercase(),
            pc,
            pc.str.replace(r"\d[A-Z]{2}$", ""),
            addr("posttown").str.to_uppercase(),
            addr("county").str.to_uppercase(),
            address,
            val("incorporationdate").str.replace(r"^(\d\d)/(\d\d)/(\d{4})$", "$3-$2-$1"),
            val("accounts.accountcategory").str.to_lowercase(),
            *[
                val(f"siccode.sictext_{j}").str.extract(r"^(\d{5})", 1).fill_null("")
                for j in range(1, 5)
            ],
            pl.lit(origin),
            pl.lit(stamp),
        ]
        stream = frame.select([e.alias(str(j)) for j, e in enumerate(fields)]).collect_batches(
            chunk_size=40000
        )
        for part in stream:
            count += part.height
            if count <= start:
                continue
            if start > count - part.height:
                part = part.slice(start - (count - part.height))
            size = part.height
            part = part.filter(pl.col("0").str.contains("^ch:[A-Z0-9]{8}$") & (pl.col("1") != ""))
            skipped += size - part.height
            with tx(db):
                putmeta(db, "ingesting", key)
                cursor = db.executemany(UPSERT, part.iter_rows())
                changed += cursor.rowcount
                if refresh:
                    db.executemany(
                        "INSERT OR IGNORE INTO seen VALUES (?,?)", ((key, k) for k in part["0"])
                    )
                putmeta(db, key + "-skips", str(skipped))
                checkpoint(db, key, count)
    if count <= skipped:
        raise Issue("empty snapshot")
    with tx(db):
        if refresh:
            db.execute(
                "UPDATE business SET status='absent' WHERE id GLOB 'ch:*' AND inc<=? AND status='active' AND NOT EXISTS(SELECT 1 FROM seen WHERE job=? AND seen.id=business.id)",
                (day, key),
            )
            db.execute("DELETE FROM seen WHERE job=?", (key,))
        if complete:
            putmeta(db, "snapshot", day)
        putmeta(db, "ingesting", "")
        checkpoint(db, key, count, True)
    indexes(db)
    return {"rows": count - skipped, "skipped": skipped, "changed": changed, "cached": False}


async def latest(net: Net) -> tuple[Path, str]:
    net.check("bulk")
    today = date.today()
    from datetime import timedelta

    days = list(
        dict.fromkeys(
            [
                today,
                today - timedelta(days=1),
                today.replace(day=1),
                today.replace(day=1) - timedelta(days=1),
            ]
        )
    )
    for day in days:
        name = f"BasicCompanyDataAsOneFile-{day}.zip"
        path = net.s.database.parent / name
        url = ROOT + name
        if path.exists() and zipfile.is_zipfile(path):
            return path, url
        if net.cache.get("bulk", url):
            continue
        await net.limit.take("bulk")
        try:
            async with net.client.stream("GET", url, timeout=90) as r:
                net.limit.observe("bulk", r.headers, r.status_code)
                if r.status_code == 404:
                    net.cache.put("bulk", url, {"missing": True}, 1)
                    continue
                r.raise_for_status()
                tmp = path.with_suffix(".part")
                with tmp.open("wb") as f:
                    async for chunk in r.aiter_bytes(262144):
                        f.write(chunk)
                        if f.tell() > 1200000000:
                            raise Issue("oversized snapshot", "check source", 4, "bulk")
                if not zipfile.is_zipfile(tmp):
                    break
                tmp.replace(path)
                return path, url
        except httpx.HTTPError:
            break
    raise Issue("no current bulk ZIP available", "download the official file and use --file", 4, "bulk")
