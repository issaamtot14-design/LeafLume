"""Retire numbers in the program's own, unchanged spreadsheets and CSVs after a return."""

import csv
import json
import os
import sqlite3
import tempfile
from datetime import date
from pathlib import Path

from .cache import digest
from .db import fileid
from .delivery import workbook
from .enrich.contacts import phone
from .models import Obj


def files(master: Path, kind: str) -> dict[str, Path]:
    paths = {"phone": master, "email": master.with_name(master.stem + "-email-only.csv")}
    if kind != "ranked":
        paths["book"] = master.with_suffix(".xlsx")
    if kind == "research":
        paths["screen"] = master.with_name(master.stem + "-screening.csv")
    return paths


def track(db: sqlite3.Connection, master: Path, kind: str, cutoff: int, flags: int) -> None:
    """Track ownership by absolute path and SHA-256. Store no contact values."""
    master = master.absolute()
    hashes = {k: fileid(p) for k, p in files(master, kind).items()}
    info = dict(kind=kind, cutoff=cutoff, flags=flags, issued=str(date.today()), hashes=hashes)
    db.execute("INSERT OR REPLACE INTO managed_lists VALUES(?,?)", (str(master), json.dumps(info)))


def trim(
    src: Path, dest: Path, route: str, blocked: set[str], excluded: set[str], tokens: set[str]
) -> tuple[int, bool]:
    count = 0
    changed = False
    with (
        src.open(encoding="utf-8-sig", newline="") as f,
        dest.open("x", encoding="utf-8-sig", newline="") as out,
    ):
        rows = csv.DictReader(f, strict=True)
        writer = csv.DictWriter(out, fieldnames=rows.fieldnames or [])
        writer.writeheader()
        for row in rows:
            numbers = {
                phone(v) for v in [row.get("phone", ""), *row.get("other_phones", "").split("|")]
            } - {""}
            denied = row.get("id") in (excluded if route == "email" else blocked)
            if denied or any(digest(p) in tokens for p in numbers):
                changed = True
                continue
            count += 1
            if "rank" in row:
                row["rank"] = str(count)
            writer.writerow(row)
    return count, changed


def clean_lists(
    db: sqlite3.Connection,
    protected: set[Path],
    unusable: set[str],
    *,
    transferred: set[str] | None = None,
    moved_numbers: set[str] | None = None,
) -> Obj:
    """Only replace a previously recorded file when it is still exactly as issued."""
    blocked = {r[0] for r in db.execute("SELECT id FROM call_restrictions")}
    excluded = {r[0] for r in db.execute("SELECT id FROM call_restrictions WHERE inactive=1")}
    tokens = {r[0] for r in db.execute("SELECT token FROM listed_numbers")}
    tokens.update(digest(p) for p in unusable)
    protected = {p.resolve() for p in protected}
    updated = 0
    unresolved: set[str] = set()
    moved = transferred or set()
    retired = {digest(p) for p in (moved_numbers or set())}
    if blocked or tokens or moved:
        for master, raw in db.execute("SELECT master,info FROM managed_lists").fetchall():
            info = json.loads(raw)
            hashes = info["hashes"]
            paths = files(Path(master), info["kind"])
            research = info["kind"] == "research"
            if not research and not blocked and not tokens:
                continue

            def unchanged(
                key: str, paths: dict[str, Path] = paths, hashes: dict[str, str] = hashes
            ) -> bool:
                p = paths[key]
                return (
                    p.is_file()
                    and not p.is_symlink()
                    and p.resolve() not in protected
                    and p.stat().st_nlink == 1
                    and fileid(p) == hashes[key]
                )

            try:
                if not any(p.exists() for p in paths.values()):
                    unresolved.add(master)
                    continue
                with tempfile.TemporaryDirectory(dir=Path(master).parent) as tmp:
                    staged = {k: Path(tmp) / p.name for k, p in paths.items()}
                    counts = {}
                    replace: list[str] = []
                    for key in ("screen", "phone", "email"):
                        if key not in paths:
                            continue
                        if not unchanged(key):
                            unresolved.add(str(paths[key]))
                            continue
                        counts[key], changed = trim(
                            paths[key],
                            staged[key],
                            key,
                            blocked | moved if research else blocked,
                            excluded | moved if research else excluded,
                            tokens | retired if research and key == "screen" else tokens,
                        )
                        if changed:
                            replace.append(key)
                    if "book" in paths:
                        if "email" not in counts or "phone" not in counts or not unchanged("book"):
                            unresolved.add(str(paths["book"]))
                        elif "email" in replace or "phone" in replace:
                            title = "Phone research" if info["kind"] == "research" else "Phone"
                            workbook(
                                staged["book"],
                                [staged["phone"], staged["email"]],
                                {title: counts["phone"], "Email only": counts["email"]},
                                info["cutoff"],
                                info["flags"],
                                issued=date.fromisoformat(info["issued"]),
                            )
                            replace.insert(0, "book")
                    for key in replace:
                        if not unchanged(key):
                            unresolved.add(str(paths[key]))
                            continue
                        new_hash = fileid(staged[key])
                        os.replace(staged[key], paths[key])
                        hashes[key] = new_hash
                        updated += 1
                        db.execute(
                            "UPDATE managed_lists SET info=? WHERE master=?", (json.dumps(info), master)
                        )
            except (OSError, csv.Error, ValueError):
                # Never claim a partial cleanup succeeded. This includes files open in Excel on Windows.
                unresolved.update(str(p) for p in paths.values())
    return dict(earlier_files_cleaned=updated, earlier_files_to_check=sorted(unresolved))
