import re
from functools import lru_cache
from pathlib import Path

from ..config import Issue, load
from ..models import Obj, Trade


@lru_cache
def taxonomy(path: Path) -> dict[str, Trade]:
    return {k: Trade.model_validate(v) for k, v in load(path).items()}


ALIASES = {
    "roofers": "roofing",
    "plumbers": "plumbing",
    "heating": "plumbing",
    "plumbing-heating": "plumbing",
    "electricians": "electrical",
    "joiners": "joinery",
    "carpenters": "joinery",
    "plasterers": "plastering",
    "decorators": "painting",
    "painters": "painting",
    "kitchen-bathroom": "kitchens",
    "tilers": "tiling",
    "glaziers": "glazing",
    "landscapers": "landscaping",
    "driveways": "fencing",
    "scaffolders": "scaffolding",
    "loft-conversions": "lofts",
    "handymen": "handyman",
}


def canonical(key: str, trades: dict[str, Trade]) -> str:
    k = ALIASES.get(key.lower(), key.lower())
    if k and k not in trades:
        raise Issue("unknown trade", "choose a key from trades.toml")
    return k


@lru_cache
def pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.I)


def infer(b: Obj, trades: dict[str, Trade], site: str = "") -> tuple[str, float]:
    codes = {b.get("s" + str(i), "") for i in range(1, 5)}
    best = ("unknown", 0.0)
    for key, t in trades.items():
        keyword = pattern(tuple(t.keywords))
        score = 0.0
        shared = key in {"kitchens", "lofts", "fencing", "handyman"}
        if codes.intersection(t.sic):
            score = (
                0.18
                if shared or (key == "builders" and "43999" in codes)
                else 0.56
                if codes.intersection({"41202", "43330", "43320"})
                else 0.72
            )
        if t.keywords and keyword.search(b["name"]):
            score += 0.82 if shared else 0.65
        if "overture=" + key in b.get("tags", "").split("|") or any(
            k in b.get("tags", "").split("|") for k in t.tags
        ):
            score += 0.82
        if key in b.get("site_trades", []) or (site and t.keywords and keyword.search(site)):
            score += 0.38
        if score > best[1]:
            best = (key, round(score, 2))
    return (best[0], min(1.0, best[1])) if best[1] >= 0.36 else ("unknown", 0.0)


def eligible(b: Obj, ex: Obj) -> bool:
    return (
        b["status"] == "active"
        and b["accounts"].lower() not in ex["accounts"]
        and not ({b["s1"], b["s2"], b["s3"], b["s4"]} & {"99999", "74990"})
        and not any(w in b["name"].casefold() for w in ex["names"])
    )
