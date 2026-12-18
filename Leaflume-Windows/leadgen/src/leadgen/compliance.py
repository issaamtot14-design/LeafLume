import re
import sqlite3
from datetime import date

from .cache import digest
from .config import Issue, Settings
from .db import now, one
from .enrich.contacts import emails, kind, phone, root, safe_text
from .models import Obj
from .restrictions import no_calls

COMPANY = {
    "ltd",
    "community interest company",
    "cic",
    "private-limited-guarant-nsc-limited-exemption",
    "priv-ltd-sect-60",
    "private-unlimited-nsc",
    "private unlimited company without share capital",
    "plc",
    "llp",
    "scottish-partnership",
    "scottish-limited-partnership",
    "scottish-qualifying-partnership",
    "private limited company",
    "public limited company",
    "limited liability partnership",
    "scottish partnership",
    "scottish limited partnership",
    "scottish qualifying partnership",
    "private limited company by guarantee without share capital",
    "private limited company by guarantee without share capital use of 'limited' exemption",
    "private limited company by guarantee without share capital use of ‘limited’ exemption",
    "private unlimited company",
    "private-unlimited",
    "private-limited-guarant-nsc",
    "private-limited-shares-section-30-exemption",
    "pri/ltd by guar/nsc (private, limited by guarantee, no share capital)",
    "private limited company by guarantee without share capital, use of 'limited' exemption",
    "private limited company by guarantee without share capital, use of ‘limited’ exemption",
    "private limited company use of 'limited' exemption",
}
FREE = {
    "gmail.com",
    "googlemail.com",
    "hotmail.co.uk",
    "hotmail.com",
    "icloud.com",
    "live.co.uk",
    "outlook.com",
    "yahoo.co.uk",
    "yahoo.com",
    "btinternet.com",
    "aol.com",
    "proton.me",
    "mail.com",
}


def subscriber(b: Obj) -> str:
    k = b["kind"].lower().strip()
    if b["id"].startswith("ch:") and (
        k in COMPANY
        or (k == "limited partnership" or k == "limited-partnership")
        and b["id"].lower().startswith("ch:sl")
    ):
        return "corporate"
    return "individual"


def keys(b: Obj) -> set[str]:
    out = {"id:" + b["id"].lower(), *("id:" + x.lower() for x in b.get("aliases", []))}
    for addr in b.get("emails", []) + b.get("historical", {}).get("emails", []):
        out.add("email:" + addr.lower())
        out.add("domain:" + root(addr.split("@")[-1]))
    for n in b.get("phones", []) + b.get("historical", {}).get("phones", []):
        out.add("phone:" + phone(n))
    for w in b.get("websites", []):
        if root(w):
            out.add("domain:" + root(w))
    return {digest(k) for k in out if not k.endswith(":")}


def suppressed(db: sqlite3.Connection, b: Obj, blocked: set[str] | None = None) -> bool:
    if blocked is None:
        blocked = {r[0] for r in db.execute("SELECT token FROM suppress")}
    if not blocked:
        return False
    if not keys(b) & blocked:
        return False
    remember(db, b)
    return True


def remember(db: sqlite3.Connection, b: Obj) -> None:
    db.executemany(
        "INSERT OR IGNORE INTO suppress VALUES(?,?)",
        [(digest("id:" + k.lower()), now()) for k in [b["id"], *b.get("aliases", [])]],
    )


def suppress(db: sqlite3.Connection, typ: str, value: str) -> None:
    v = value.strip().lower()
    if typ == "company":
        v = v.removeprefix("ch:")
        if not re.fullmatch(r"[a-z0-9]{8}", v):
            raise Issue("invalid company number")
        typ, v = "id", "ch:" + v
    if typ == "phone":
        v = phone(v)
    if typ == "domain":
        v = root(v)
    if not v or (typ == "email" and v not in emails(v)):
        raise Issue("invalid suppression value")
    db.execute("INSERT OR IGNORE INTO suppress VALUES(?,?)", (digest(typ + ":" + v), now()))


def channels(
    db: sqlite3.Connection, b: Obj, s: Settings, agents: list[str], *, call_pool: set[str] | None = None
) -> Obj:
    corp = subscriber(b) == "corporate"
    live = s.lia_approved
    email = tel = ""
    status = "screen_required" if b.get("phones") else "unavailable"
    restricted = no_calls(db, b)
    if restricted:
        status = "restricted"
    for n in [] if restricted else b.get("phones", []):
        if call_pool is not None and n not in call_pool:
            continue
        if one(db, "SELECT 1 FROM pending_checks WHERE token=?", digest(n)):
            status = "screen_required"
            continue
        screen = one(db, "SELECT * FROM screened WHERE token=?", digest(n))
        if screen and 0 <= (date.today() - date.fromisoformat(screen["screened"])).days < s.screen_days:
            if not screen["clear"]:
                status = "listed_or_unknown"
                continue
            if live:
                tel = n
                status = "clear"
                break
            status = "review_required"
    for a in sorted(b.get("emails", []), key=lambda x: (kind(x) != "role", x)):
        if (
            live
            and corp
            and a in b.get("mx", [])
            and root(a.split("@")[-1]) not in FREE
            and (kind(a) == "role" or s.allow_named)
        ):
            email = a
            break
    raw = b.get("address", "")
    agent = any(k in raw.lower() for k in agents)
    post = bool(live and not restricted and raw and b.get("pc") and b.get("town") and b.get("id"))
    address = ", ".join(safe_text(v) for v in [raw, b["town"], b["pc"]]) if post else ""
    return {
        "subscriber_type": "corporate" if corp else "individual",
        "email": email,
        "email_kind": kind(email),
        "email_ok": bool(email),
        "phone": tel,
        "phone_status": status,
        "call_ok": bool(tel),
        "post_ok": post,
        "address": address,
        "address_kind": "agent_likely"
        if agent
        else "registered"
        if b["id"].startswith("ch:")
        else "business",
        "channels": "|".join(k for k, v in [("email", email), ("phone", tel), ("post", post)] if v),
    }
