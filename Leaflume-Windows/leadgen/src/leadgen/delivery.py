"""Publish private Excel and CSV snapshots without replacing the operator's files."""

import csv
import shutil
from datetime import date
from pathlib import Path

import xlsxwriter

from .config import Issue
from .models import map_notice

FIRST = (
    "rank",
    "priority",
    "score",
    "name",
    "employees",
    "review_decision",
    "phone",
    "email",
    "queue",
    "follow_up",
    "contact_count",
    "last_contact_utc",
    "last_outcome",
    "contact_history",
    "trade",
    "town",
    "identity_basis",
    "evidence_url",
    "phone_match",
    "phone_source",
    "source",
    "owner",
    "enquiries_contact",
    "screened_at",
    "tps",
    "ctps",
    "provider",
    "screening_status",
    "other_phones",
    "call_ok",
    "email_ok",
    "id",
)
LABEL = {
    "rank": "Rank",
    "queue": "Contact queue",
    "follow_up": "Follow-up date",
    "contact_count": "Logged events",
    "last_contact_utc": "Last activity (UTC)",
    "last_outcome": "Last outcome",
    "contact_history": "Recent contact history",
    "priority": "Priority",
    "score": "Score",
    "name": "Business",
    "employees": "Employees",
    "review_decision": "Review",
    "tps": "TPS",
    "ctps": "CTPS",
    "id": "Business ID",
    "sic": "SIC",
    "reviewed_at_utc": "Reviewed (UTC)",
    "audit_date_utc": "Audit (UTC)",
    "evidence_url": "Identity evidence URL",
    "identity_basis": "Identity match",
    "phone_source": "Phone evidence URL",
    "phone_match": "Business phone match",
    "source": "Discovery source",
    "enquiries_contact": "Published enquiries contact",
    "staff": "Public team details",
    "call_ok": "Call eligible",
    "email_ok": "Email eligible",
    "inc": "Incorporated",
    "use_only": "Permitted use",
    "psi": "PageSpeed",
    "web_identity_match": "Web identity match",
}
WIDTH = {
    "rank": 8,
    "last_contact_utc": 28,
    "contact_history": 66,
    "last_outcome": 22,
    "queue": 20,
    "priority": 13,
    "score": 9,
    "name": 36,
    "employees": 14,
    "review_decision": 16,
    "phone": 18,
    "email": 35,
    "trade": 19,
    "town": 20,
    "id": 22,
    "tps": 11,
    "ctps": 11,
    "provider": 22,
    "screened_at": 17,
    "other_phones": 32,
    "use_only": 34,
    "reasons": 40,
    "review_reason": 62,
    "address": 44,
    "local_evidence": 48,
    "next_step": 42,
    "website_note": 58,
    "source_credits": 52,
    "evidence_url": 50,
    "source": 48,
    "phone_source": 48,
    "other_phone_sources": 48,
    "identity_basis": 24,
    "staff": 46,
    "owner": 28,
    "suggested_opener": 56,
    "decision_maker": 32,
    "reputation": 36,
    "activity": 36,
    "location_detail": 36,
    "website_evidence": 50,
    "reviewed_at_utc": 34,
    "audit_date_utc": 29,
    "review_key": 67,
    "team_source": 48,
}
NUMERIC = {
    "contact_count",
    "rank",
    "score",
    "employees",
    "miles",
    "confidence",
    "match_confidence",
    "psi",
}


def require_fresh(paths: list[Path]) -> None:
    if any(p.exists() or p.is_symlink() for p in paths):
        raise Issue("destination exists", "choose a fresh filename to preserve the previous files")


def publish(files: list[Path], paths: list[Path]) -> None:
    written: list[Path] = []
    try:
        for src, target in zip(files, paths, strict=True):
            try:
                target.hardlink_to(src)
            except FileExistsError:
                raise
            except OSError:
                # External drives and cloud folders may not support hard links.
                with target.open("xb") as stream, src.open("rb") as input_file:
                    written.append(target)
                    shutil.copyfileobj(input_file, stream)
            else:
                written.append(target)
    except BaseException:
        for f in written:
            f.unlink(missing_ok=True)
        raise


def workbook(
    dest: Path,
    csvs: list[Path],
    counts: dict[str, int],
    cutoff: int,
    flags: int,
    *,
    issued: date | None = None,
) -> None:
    """Stream the actual exported rows into Excel. Keep identifiers and phone numbers as text."""
    config = {
        "constant_memory": True,
        "tmpdir": str(dest.parent),
        "strings_to_urls": False,
        "strings_to_formulas": False,
    }
    with xlsxwriter.Workbook(str(dest), config) as book:
        title = book.add_format(
            {
                "font_name": "Calibri",
                "font_size": 16,
                "bold": True,
                "font_color": "#FFFFFF",
                "bg_color": "#122F49",
                "valign": "vcenter",
                "indent": 1,
            }
        )
        header = book.add_format(
            {
                "font_size": 10,
                "font_color": "white",
                "bold": True,
                "bg_color": "#155F68",
                "valign": "vcenter",
                "indent": 1,
            }
        )
        bands = {}
        for key, bg, fg in (
            ("high", "#DCF5E7", "#104D35"),
            ("odd", "#FFFFFF", "#19334A"),
            ("even", "#F0F5F9", "#19334A"),
            ("warning", "#FFE6C9", "#8A370B"),
        ):
            for numeric in (False, True):
                bands[key, numeric] = book.add_format(
                    {
                        "font_size": 10,
                        "bold": key in ("high", "warning"),
                        "font_color": fg,
                        "bg_color": bg,
                        "valign": "vcenter",
                        "indent": 1,
                        "num_format": "General" if numeric else "@",
                        "align": "right" if numeric else "left",
                    }
                )
        for (route, count), path in zip(counts.items(), csvs, strict=True):
            if count > 1_048_572:
                raise Issue("too many rows for a sheet", "split the review into smaller batches")
            research = route == "Phone research"
            label = route
            if dest.name == "Researched.xlsx":
                label = "Researched    /    Pending checks"
            elif dest.name == "Verified.xlsx":
                label = "Verified    /    " + route
            sheet = book.add_worksheet(route)
            sheet.hide_gridlines(2)
            sheet.set_tab_color("#CD692D" if research else "#155F68" if route == "Phone" else "#49699B")
            sheet.freeze_panes(4, 4)
            sheet.set_zoom(90)
            sheet.set_landscape()
            sheet.repeat_rows(0, 3)
            sheet.set_row(0, 32)
            sheet.set_row(1, 23)
            sheet.set_row(2, 20)
            sheet.set_row(3, 25)
            sheet.merge_range(
                0,
                0,
                0,
                7,
                f"{label}    |    {count:,} {'business' if count == 1 else 'businesses'}    |    {issued or date.today():%d %b %Y}",
                title,
            )
            note = {
                "Phone research": "SCREENING ONLY  •  DO NOT CALL",
                "Phone": "Both TPS and CTPS clear on the recorded date. Recheck before use.",
                "Email only": "Email contacts  •  Ranked by business fit",
            }[route]
            sheet.merge_range(1, 0, 1, 7, note, bands["warning" if research else "even", False])
            sheet.merge_range(
                2,
                0,
                2,
                11,
                f"High priority starts at {cutoff} points. Green rows meet the threshold.{map_notice(flags)}",
                bands["odd", False],
            )
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = csv.DictReader(f, strict=True)
                fields = rows.fieldnames or []
                keys = [k for k in FIRST if k in fields] + [k for k in fields if k not in FIRST]
                for col, k in enumerate(keys):
                    name = LABEL.get(k, k.replace("_", " ").capitalize())
                    sheet.set_column(
                        col, col, max(len(name) + 5, WIDTH.get(k, 45 if k.endswith("_source") else 19))
                    )
                    sheet.write_string(3, col, name, header)
                sheet.autofilter(3, 0, 3 + max(count, 1), len(keys) - 1)
                actual = 0
                for actual, row in enumerate(rows, 1):
                    r = actual + 3
                    if row["list"] != route or int(row["rank"]) != actual:
                        raise Issue("inconsistent export order")
                    key = "high" if row["priority"] == "High" else "odd" if actual % 2 else "even"
                    sheet.set_row(r, 19)
                    for col, k in enumerate(keys):
                        text = row[k]
                        if len(text) > 32767:
                            raise Issue(
                                "cell exceeds Excel limit", "shorten long notes before exporting"
                            )
                        if k in NUMERIC and text and text.replace(".", "", 1).isdecimal():
                            sheet.write_number(r, col, float(text), bands[key, True])
                        elif text:
                            sheet.write_string(r, col, text, bands[key, False])
                        else:
                            sheet.write_blank(r, col, None, bands[key, False])
                if actual != count:
                    raise Issue("incomplete workbook", "retry the private export")
