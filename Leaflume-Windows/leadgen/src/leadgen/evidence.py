"""Evidence for a reviewed business and each of its individual public phone lines."""

import json
import re
from datetime import UTC, date, datetime
from urllib.parse import unquote

from .cache import digest
from .config import Issue
from .enrich.contacts import phone, phones, root, safe_text
from .models import Obj
from .site_review import valid_url

# No personal details or contact values belong in the opaque matching codes.
BASIS = {"registration", "business_profile", "corroborated"}
DETAILS = (
    "owner",
    "director",
    "staff",
    "decision_maker",
    "enquiries_contact",
    "reputation",
    "activity",
    "location_detail",
)
EXTRA = tuple(k + suffix for k in DETAILS for suffix in ("", "_source", "_confidence"))
GENERAL = ("identity_basis", *EXTRA, "suggested_opener")
REVIEW_INPUT = (*GENERAL, "phone_proof")
PHONE_FIELDS = ("phone_match", "phone_source")
# Phone-related notes and contacts never transfer to the email-only sheet.
EMAIL_GENERAL = tuple(
    k for k in GENERAL if not k.startswith("enquiries_contact") and k != "suggested_opener"
)
BARE = re.compile(r"(?<!\d)(?:44[ ().-]*)?[12378](?:[ ().-]*\d){8,9}(?!\d)")


def discovery(sources: Obj) -> str:
    """Keep all public map references as well as the original register/dataset reference."""
    refs = sources.get("osm", []) + sources.get("overture", []) + [sources["company"]]
    usable = [item[1] for item in sources.get("directory", []) if listing_reference(item[1])]
    usable += [
        ref[1]
        for ref in refs
        if ref[1].startswith(("https://", "http://"))
        and safe_text(ref[1]) == ref[1]
        and "?" not in ref[1]
        and "@" not in ref[1]
    ]
    return " | ".join(dict.fromkeys(usable)) or str(sources["company"][0])


def reference(url: str) -> bool:
    return (
        "|" not in url
        and not BARE.search(unquote(url))
        and not any(ord(c) < 32 for c in url)
        and valid_url(url, False)
    )


def listing_reference(url: str) -> bool:
    """Preserve canonical public firm and map references with their identifiers."""
    if reference(url):
        return True
    if re.fullmatch(
        r"https://stac\.overturemaps\.org/[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+"
        r"/places/place/collection\.json#[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
        url,
    ):
        return True
    match = re.fullmatch(
        r"(https://www\.trustmark\.org\.uk/firms/(?:[\w.-]|%20|%26)+)"
        r"\?id=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
        url,
    )
    return bool(match and len(url) <= 380 and reference(match[1].replace("%20", "-")))


def clean(value: str, size: int = 210) -> bool:
    return bool(
        value
        and len(value) <= size
        and safe_text(value) == value
        and "@" not in value
        and "://" not in value
        and not BARE.search(value)
        and not any(ord(c) < 32 for c in value)
        and value[0] not in "=+-"
    )


def extras(r: dict[str, str]) -> None:
    """An unsafe, unattributed or incomplete extra is omitted without changing eligibility."""
    for key in DETAILS:
        value, url, level = (r[key + suffix].strip() for suffix in ("", "_source", "_confidence"))
        if not (clean(value) and reference(url) and level in {"High", "Medium"}):
            value = url = level = ""
        r[key], r[key + "_source"], r[key + "_confidence"] = value, url, level
    line = r["suggested_opener"].strip()
    r["suggested_opener"] = line if clean(line, 300) else ""


def code(key: str, line: str, url: str, day: str) -> str:
    return digest(json.dumps(["published-line-v1", key, line, url, day]))


def phone_source_allowed(b: Obj, url: str) -> bool:
    directory = b.get("directory")
    return (
        not directory
        or url == directory.get("phone_listing")
        or root(url) != root(directory["links"][0])
    )


def compare_listing(b: Obj, url: str, text: str) -> Obj:
    """Check a single, authorised listing locally. Codex must separately assess identity and recency."""
    if not reference(url) or not text.strip() or len(text) > 2500:
        raise Issue("invalid listing evidence", "use a public reference and one short business entry")

    def words_only(value: str) -> str:
        return " ".join(re.sub(r"[^\w]+", " ", value.casefold().replace("&", " and ")).split())

    # Retain meaningful trade terms such as Services and Sons when matching similar firms.
    words = " " + words_only(text) + " "
    names = [
        re.sub(r" (limited|llp|ltd|plc)$", "", words_only(label))
        for label in (b["name"], *b.get("trading_names", []))
    ]
    name = any(len(label) >= 3 and " " + label + " " in words for label in names)
    ident = str(b["id"])
    reg = bool(ident.startswith("ch:") and re.search(r"\b" + re.escape(ident[3:]) + r"\b", text, re.I))
    found = phones(text)
    known = {phone(p) for p in b["phones"]}
    reason = "matched"
    if not phone_source_allowed(b, url):
        reason = "independent_source_required"
    elif not (name or reg):
        reason = "identity_mismatch"
    elif len(found) > 1:
        reason = "split_per_line"
    elif not found or found[0] not in known:
        reason = "number_mismatch"
    proof = ""
    if reason == "matched":
        day = datetime.now(UTC).date().isoformat()
        proof = day + ":" + code(ident, found[0], url, day) + ":" + url
    return dict(id=ident, result=reason, phone_proof=proof, requires_review=True)


def links(b: Obj, review: dict[str, str], days: int, *, history_only: bool = False) -> dict[str, str]:
    """Re-match codes by business and normalized line, never by the order of a CSV or phone list."""
    mapped: dict[str, str] = {}
    if review.get("identity_basis") not in BASIS:
        return mapped
    now = datetime.now(UTC).date()
    reviewed = datetime.fromisoformat(review["reviewed_at_utc"]).date()
    lines = {phone(raw) for raw in b["phones"]} - {""}
    for proof in review.get("phone_proof", "").split("|"):
        try:
            day, token, url = proof.strip().split(":", 2)
            checked = date.fromisoformat(day)
        except ValueError:
            continue
        if (
            checked > now
            or (not history_only and ((now - checked).days >= days or checked > reviewed))
            or not reference(url)
        ):
            continue
        for p in lines:
            if not phone_source_allowed(b, url):
                continue
            if code(b["id"], p, url, day) == token:
                mapped.setdefault(p, url)
    return mapped


def safe_proofs(value: str) -> str:
    # Never persist a pasted number or page text in the review cache.
    out = []
    for proof in value.split("|"):
        parts = proof.strip().split(":", 2)
        if (
            len(parts) == 3
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parts[0])
            and re.fullmatch(r"[a-f0-9]{64}", parts[1])
            and reference(parts[2])
        ):
            out.append(proof.strip())
    return "|".join(dict.fromkeys(out))
