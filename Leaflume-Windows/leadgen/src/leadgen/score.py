from datetime import date

from .models import Obj


def score(b: Obj, weights: dict[str, int], *, published_phone: bool = False) -> Obj:
    state = b.get("site_status", "unchecked")
    features = b.get("features", {})
    reasons: list[str] = []
    if state in ("no_site", "social_only"):
        reasons.append(state)
    if state in ("broken", "unconfirmed", "expired_ssl", "parked", "retired"):
        reasons.append("broken_site")
    if state == "confirmed":
        if not features.get("mobile", True):
            reasons.append("not_mobile")
        if not features.get("https", True):
            reasons.append("no_https")
        if features.get("ms", 0) > 2500 or b.get("psi", 100) < 50:
            reasons.append("slow")
        if features.get("age"):
            reasons.append("outdated")
    today = date.today()
    try:
        last_year = today.replace(year=today.year - 1)
    except ValueError:
        last_year = today.replace(year=today.year - 1, day=28)
    if b.get("inc") and str(last_year) < b["inc"] <= str(today):
        reasons.append("new_business")
    if b.get("channels") or published_phone:
        reasons.append("reachable")
    points = 0
    parts = []
    for k in reasons:
        gain = min(weights[k], 100 - points)
        if gain:
            parts.append(f"{k}+{gain}")
        points += gain
    angle = next(
        ("broken_site" if r == "no_https" else r for r in reasons if r != "reachable"),
        "review",
    )
    return dict(score=points, reasons="|".join(parts), angle=angle)
