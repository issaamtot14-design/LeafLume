import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel

type Obj = dict[str, Any]


def map_flags(row: Obj) -> int:
    ids = [str(row.get("id", "")), *row.get("aliases", [])]
    return int(any(k.startswith("osm:") for k in ids)) | (
        2 if any(k.startswith("ov:") for k in ids) else 0
    )


def map_notice(flags: int) -> str:
    notice = " / © OpenStreetMap contributors, ODbL" if flags else ""
    if flags & 2:
        notice += " / Overture Maps Places, https://docs.overturemaps.org/attribution/"
    return notice


class Trade(BaseModel):
    sic: list[str]
    keywords: list[str]
    tags: list[str]


@dataclass
class Metrics:
    needs_screening: int = 0
    needs_web_review: int = 0
    missing_audit: int = 0
    hits: int = 0
    misses: int = 0
    new: int = 0
    calls: dict[str, int] = field(default_factory=dict)
    partial: set[str] = field(default_factory=set)

    @property
    def cached(self) -> int:
        return round(100 * self.hits / max(1, self.misses + self.hits))


def compact(s: str) -> str:
    return re.sub("[^A-Z0-9]", "", s.upper())


def district(s: str) -> str:
    v = compact(s)
    return v[:-3] if re.fullmatch(r"[A-Z]{1,2}\d[A-Z0-9]?\d[A-Z]{2}", v) else v


def clean(v: Any) -> str:
    return " ".join(str(v or "").split())


def parsedate(v: str) -> str:
    if not v:
        return ""
    try:
        return date.fromisoformat("-".join(v.split("/")[::-1]) if "/" in v else v[:10]).isoformat()
    except ValueError:
        return ""
