import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .config import Issue
from .models import Metrics, Obj, map_flags, map_notice

DEFAULT = "id,name,trade,town,score,angle,channels,website,phone,email"
ALLOWED = set(
    (
        DEFAULT
        + ",web_review,web_checked_on,web_identity_match,district,county,region,address,kind,subscriber_type,inc,email_kind,phone_status,call_ok,email_ok,post_ok,address_kind,employees,team_status,employees_as_of,employees_basis,sources,aliases,sic,site_status,stage,confidence,match_confidence,miles,features,problems,psi,reasons,accounts,status,officers"
    ).split(",")
)


@dataclass
class Options:
    fmt: str = ""
    fields: str = ""
    out: Path | None = None
    dry: bool = False
    debug: bool = False
    offline: bool = False

    def validate(self) -> None:
        if self.fmt and self.fmt not in ("jsonl", "csv", "tsv", "ids", "table"):
            raise Issue("unknown format")
        if self.fields and set(self.fields.split(",")) - ALLOWED:
            raise Issue("unknown output field", "see AGENT_USAGE.md")
        if self.out and self.out.suffix.lower() not in (".csv", ".jsonl", ".tsv", ".txt", ".ids"):
            raise Issue("unsafe destination", "choose a new CSV, TSV, JSONL, IDS or TXT file")


def flat(v: object) -> str:
    return (
        json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if isinstance(v, (dict, list))
        else str(v)
    )


def cell(v: object) -> str:
    value = flat(v).replace("\r", " ").replace("\n", " ")
    # International numbers are exported as text. Spreadsheet formulas never run.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def render(rows: list[Obj], fmt: str, fields: list[str]) -> str:
    if fmt == "ids":
        return "\n".join(str(r.get("id", "")) for r in rows)
    if fmt == "jsonl":
        return "\n".join(
            json.dumps(
                {k: r.get(k, "") for k in fields},
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            for r in rows
        )
    buffer = io.StringIO()
    if fmt == "table":
        from rich.console import Console
        from rich.table import Table

        t = Table(*fields, box=None, padding=(0, 1), show_edge=False)
        for r in rows:
            t.add_row(*(flat(r.get(k, "")) for k in fields))
        Console(
            file=buffer,
            width=max(120, os.get_terminal_size().columns if sys.stdout.isatty() else 140),
            markup=False,
            highlight=False,
            color_system=None,
        ).print(t)
    else:
        w = csv.writer(buffer, delimiter="," if fmt == "csv" else "\t", lineterminator="\n")
        w.writerow(fields)
        for row in rows:
            w.writerow(cell(row.get(k, "")) for k in fields)
    return buffer.getvalue().rstrip("\n")


def brief(r: Obj) -> str:
    age = ""
    if r["inc"]:
        d = date.fromisoformat(r["inc"])
        today = date.today()
        age = f" · incorporated {d} ({today.year - d.year - ((today.month, today.day) < (d.month, d.day))}y)"
    notes = []
    if r["email"]:
        notes.append("identify sender + free opt-out")
    if r["phone"]:
        notes.append("live call only, identify caller + display number")
    if r["post_ok"]:
        notes.append("post with privacy notice")
    return "\n".join(
        [
            f"{r['id']} {r['name']} · {r['trade']} · {r['town']}{age}",
            f"{r['score']} {r['angle']} · {r['site_status']} · {r['problems'] or 'no specific defects verified'}",
            f"{r['channels'] or 'no cleared channel'} · {r['subscriber_type']} · {r['email'] or r['phone'] or r['address']}",
            ", ".join(notes) or "Withhold details until cleared.",
        ]
    )


def emit(
    rows: list[Obj], total: int, opts: Options, m: Metrics, elapsed: float, mode: str = "list"
) -> None:
    fmt = opts.fmt or ("table" if sys.stdout.isatty() and not opts.out else "jsonl")
    if len(rows) > 200 and not opts.out:
        raise Issue("more than 200 rows", "supply --out FILE or reduce --limit")
    fields = opts.fields or DEFAULT
    if mode == "detail" and not opts.fields:
        fields = (
            DEFAULT
            + ",web_review,web_checked_on,web_identity_match,site_status,problems,inc,subscriber_type,email_kind,phone_status,address_kind,confidence,match_confidence,stage"
        )
    if mode == "explain" and not opts.fields:
        fields = "id,score,reasons,site_status,problems,features,confidence,match_confidence,sources"
    if mode == "post" and not opts.fields:
        fields += ",address,address_kind"
    if mode == "officers" and not opts.fields:
        fields += ",officers"
    if mode == "report" and rows:
        fields = ",".join(rows[0])
    if mode == "brief" and rows:
        content = brief(rows[0])
    else:
        content = render(rows, fmt if mode != "report" or fmt != "ids" else "jsonl", fields.split(","))
    if opts.out and not opts.dry:
        opts.out.parent.mkdir(parents=True, exist_ok=True)
        temp = opts.out.with_suffix(opts.out.suffix + ".part")
        with temp.open("x", encoding="utf-8", newline="") as stream:
            stream.write(content + "\n" if content else "")
        temp.replace(opts.out)
        print(str(opts.out).replace("\n", " "))
    elif content:
        print(content)
    parts = " ".join(
        f"{k}={m.calls.get(k, 0)}" for k in ["ch", "psi", *sorted(set(m.calls) - {"ch", "psi"})]
    )
    flags = (" / partial=" + ",".join(sorted(m.partial))) if m.partial else ""
    mask = 0
    for row in rows:
        mask |= map_flags(row)
    flags += map_notice(mask)
    print(
        f"# {len(rows)} shown / {total} matched / {m.new} new / cache {m.cached}% / {elapsed:.2f}s / api {parts}{flags}"
    )


def export_stream(
    db: sqlite3.Connection, opts: Options, m: Metrics, total: int, limit: int, mode: str, started: float
) -> int:
    assert opts.out
    fmt = opts.fmt or "jsonl"
    fields = (opts.fields or DEFAULT + (",address,address_kind" if mode == "post" else "")).split(",")
    dest = opts.out
    dest.parent.mkdir(parents=True, exist_ok=True)
    flag = 0
    count = 0
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf8", newline="", dir=dest.parent, delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            writer = csv.writer(f, delimiter="," if fmt == "csv" else "\t", lineterminator="\n")
            if fmt in ("csv", "tsv"):
                writer.writerow(fields)
            for r in db.execute(
                "SELECT payload,osm FROM output_rows ORDER BY score DESC,team_order,id LIMIT ?", (limit,)
            ):
                data = json.loads(r[0])
                if fmt in ("csv", "tsv"):
                    writer.writerow(cell(data.get(k, "")) for k in fields)
                else:
                    f.write(render([data], fmt, fields) + "\n")
                flag |= int(r[1])
                count += 1
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    tmp.replace(dest)
    print(str(dest).replace("\n", " "))
    notice = map_notice(flag)
    if m.partial:
        notice += " / partial=" + ",".join(sorted(m.partial))
    print(
        f"# {count} shown / {total} matched / 0 new / cache {m.cached}% / {time.perf_counter() - started:.2f}s / api ch=0 psi=0{notice}"
    )
    return count
