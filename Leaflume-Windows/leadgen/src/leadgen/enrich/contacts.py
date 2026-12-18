import ipaddress
import re
from urllib.parse import urlsplit

import tldextract

EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)
EMAIL = re.compile(
    r"(?i)(?<![\w+.-])[a-z0-9][a-z0-9._%+\-]{0,63}@[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)*\.[a-z]{2,24}\b"
)
PHONE = re.compile(r"(?<!\d)(?:\+44\s*(?:\(0\)\s*)?|0044|0)[12378](?:[ ().-]*\d){8,9}(?!\d)")
ROLE = {
    "admin",
    "ask",
    "info",
    "sales",
    "hello",
    "office",
    "enquiries",
    "inquiries",
    "contact",
    "team",
    "quotes",
    "quote",
    "reception",
    "service",
    "support",
    "mail",
    "bookings",
    "orders",
}


def emails(text: str) -> list[str]:
    return sorted(
        {x.lower() for x in EMAIL.findall(text) if ".." not in x and ".@" not in x and len(x) <= 254},
        key=lambda x: (kind(x) != "role", x),
    )


def kind(addr: str) -> str:
    return ("role" if addr.split("@")[0].lower() in ROLE else "named") if addr else ""


def phone(value: str) -> str:
    s = re.sub(r"\D", "", value.replace("(0)", ""))
    if s.startswith("0044"):
        s = s[2:]
    if s.startswith("44"):
        s = "0" + s[2:]
    return "+44" + s[1:] if re.fullmatch(r"0[12378]\d{8,9}", s) else ""


def phones(text: str) -> list[str]:
    return sorted({n for raw in PHONE.findall(text) if (n := phone(raw))})


def hostname(url: str) -> str:
    try:
        u = urlsplit(url if "://" in url else "https://" + url)
        host = (u.hostname or "").rstrip(".").lower().encode("idna").decode()
        if (
            u.scheme not in ("https", "http")
            or u.username
            or u.password
            or u.port
            or "." not in host
            or not re.fullmatch(r"[a-z0-9.-]+", host)
        ):
            return ""
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return host
    except (ValueError, UnicodeError):
        pass
    return ""


def root(url: str) -> str:
    h = hostname(url)
    return EXTRACT(h).top_domain_under_public_suffix or h.removeprefix("www.")


def safe_text(s: str) -> str:
    return PHONE.sub("[withheld]", EMAIL.sub("[withheld]", " ".join(s.split())))
