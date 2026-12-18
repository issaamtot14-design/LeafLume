"""Dated employee evidence from local files. Never infer size from officer count."""

import csv
import re
import sqlite3
import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

from ..config import Issue
from ..db import fileid, now, tx
from ..enrich.contacts import safe_text
from ..jobs import checkpoint, progress
from ..models import Obj

type Fact = tuple[str, int, str, str, str]
LIMIT = 8_000_000
TAGS = {"AverageNumberEmployeesDuringPeriod", "AverageNumberOfEmployeesDuringPeriod"}


def _tag(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1].lower()


def accounts(data: bytes, source: str) -> Fact | None:
    """Read unambiguous, unscaled, whole employee counts for a CH entity and duration."""
    if len(data) > LIMIT or b"\x00" in data or b"<!ENTITY" in data.upper():
        return None
    try:
        doc = ET.fromstring(data)
    except (ET.ParseError, ValueError, LookupError):
        return None
    contexts: dict[str, tuple[str, str]] = {}
    for e in doc.iter():
        if _tag(e) != "context" or not e.get("id"):
            continue
        bits = {_tag(k): k for k in e.iter()}
        identifier = bits.get("identifier")
        if identifier is None or identifier.get("scheme", "").rstrip("/").lower() not in (
            "http://www.companieshouse.gov.uk",
            "https://www.companieshouse.gov.uk",
        ):
            continue
        num = (identifier.text or "").strip().upper()
        if not re.fullmatch("[A-Z0-9]{8}", num) or "enddate" not in bits or "startdate" not in bits:
            continue
        # Avoid mistaking group, geographic or employee subgroup facts for headcount.
        if any(
            _tag(t) == "typedmember"
            or (
                _tag(t) == "explicitmember"
                and (t.text or "").strip().split(":")[-1]
                not in {"Company", "CompanyOnly", "SeparateFinancialStatements"}
            )
            for t in e.iter()
        ):
            continue
        try:
            end = date.fromisoformat((bits["enddate"].text or "").strip())
            start = date.fromisoformat((bits["startdate"].text or "").strip())
        except ValueError:
            continue
        if start > end or end > date.today():
            continue
        contexts[e.attrib["id"]] = ("ch:" + num, str(end))
    facts: set[tuple[str, str, int]] = set()
    for e in doc.iter():
        tag = (e.get("name") or e.tag.rsplit("}", 1)[-1]).split(":")[-1]
        if tag not in TAGS or e.get("scale", "0") != "0" or e.get("sign"):
            continue
        ctx = e.get("contextRef") or e.get("contextref") or ""
        if ctx not in contexts:
            continue
        v = "".join(e.itertext()).strip()
        if re.fullmatch(r"(?:[0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{3}){1,2})(?:\.0+)?", v):
            facts.add((*contexts[ctx], int(v.split(".")[0].replace(",", ""))))
    if len({a for a, _, _ in facts}) != 1:
        return None
    latest = max(d for _, d, _ in facts)
    current = [(a, n) for a, d, n in facts if d == latest]
    if len(current) != 1:
        return None
    key, count = current[0]
    return key, count, latest, "accounts average", source


def records(path: Path, start: int) -> Iterator[tuple[int, Fact | None]]:
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            rd = csv.DictReader(f)
            if not {"id", "employees", "as_of", "source"}.issubset(rd.fieldnames or []):
                raise Issue("invalid team columns", "use id,employees,as_of,source")
            for i, row in enumerate(rd, 1):
                if i <= start:
                    continue
                key = (row["id"] or "").strip()
                src = (row["source"] or "").strip()
                n = (row["employees"] or "").strip()
                day = date.fromisoformat((row["as_of"] or "").strip())
                if (
                    not re.fullmatch(
                        r"ch:[A-Z0-9]{8}|osm:[nwr][0-9]+|ov:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
                        key,
                    )
                    or not re.fullmatch(r"[0-9]{1,8}", n)
                    or day > date.today()
                    or not src
                    or len(src) > 512
                    or "@" in src
                    or "?" in src
                    or safe_text(src) != src
                ):
                    raise Issue(
                        "invalid team evidence",
                        "supply a stable ID, whole count, date and public source reference",
                    )
                yield i, (key, int(n), str(day), "reported", src)
        return
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for i, entry in enumerate(z.infolist(), 1):
                if i <= start:
                    continue
                if entry.file_size > LIMIT or Path(entry.filename).suffix.lower() not in {
                    ".html",
                    ".xhtml",
                    ".xml",
                    ".htm",
                }:
                    yield i, None
                    continue
                with z.open(entry) as member:
                    yield (
                        i,
                        accounts(
                            member.read(LIMIT + 1),
                            path.resolve().as_uri() + "#" + Path(entry.filename).name,
                        ),
                    )
    elif path.suffix.lower() in {".html", ".htm", ".xml", ".xhtml"}:
        with path.open("rb") as f:
            yield 1, accounts(f.read(LIMIT + 1), path.resolve().as_uri())
    else:
        raise Issue(
            "invalid team input", "use a CSV, a local accounts filing or a Companies House accounts ZIP"
        )


def ingest(db: sqlite3.Connection, path: Path) -> Obj:
    key = "team:" + fileid(path)
    start, done = progress(db, key)
    if done:
        return {"processed": start, "changed": 0, "cached": True}
    pos = start
    changed = skipped = 0
    batch: list[Fact] = []

    def commit(final: bool) -> None:
        nonlocal changed, skipped
        with tx(db):
            for lead, n, day, basis, src in batch:
                if not db.execute("SELECT 1 FROM business WHERE id=?", (lead,)).fetchone():
                    skipped += 1
                    continue
                change = db.execute(
                    """INSERT INTO workforce VALUES(?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET employees=excluded.employees,as_of=excluded.as_of,
                  basis=excluded.basis,src=excluded.src,stamp=excluded.stamp
                  WHERE excluded.as_of>workforce.as_of OR (excluded.as_of=workforce.as_of AND
                  (excluded.basis='reported' OR workforce.basis<>'reported'))""",
                    (lead, n, day, basis, src, now()),
                )
                changed += change.rowcount
            # Only cache a complete file when all IDs existed. Unmatched records
            # can be reconsidered after an additional register or OSM import.
            if final and skipped:
                db.execute("DELETE FROM jobs WHERE k=?", (key,))
            else:
                checkpoint(db, key, pos, final)
        batch.clear()

    try:
        for pos, fact in records(path, start):
            if fact:
                batch.append(fact)
            else:
                skipped += 1
            if pos % 500 == 0 and path.suffix.lower() == ".zip":
                commit(False)
        commit(True)
    except (zipfile.BadZipFile, RuntimeError, csv.Error, ValueError):
        raise Issue("invalid team file", "check the source archive, IDs and dates") from None
    return {"processed": pos, "changed": changed, "unmatched_or_unsupported": skipped, "cached": False}
