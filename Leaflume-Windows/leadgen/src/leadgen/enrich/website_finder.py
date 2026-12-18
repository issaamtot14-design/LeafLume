import asyncio
import ipaddress
import re
import ssl
import time
from urllib.parse import urljoin, urlsplit

import dns.asyncresolver
import dns.exception
import dns.resolver
import httpx
from protego import Protego

from ..models import Obj
from ..net import Net
from .audit import owns, page
from .contacts import hostname, root
from .match import normal
from .trade import pattern, taxonomy

SOCIAL = {
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "x.com",
    "twitter.com",
    "tiktok.com",
    "youtube.com",
    "pinterest.com",
    "fb.me",
}
BLOCK = SOCIAL | {
    "google.com",
    "google.co.uk",
    "yell.com",
    "checkatrade.com",
    "trustatrader.com",
    "mybuilder.com",
    "ratedpeople.com",
    "bark.com",
    "companieshouse.gov.uk",
    "company-information.service.gov.uk",
    "business.site",
    "googleusercontent.com",
    "goo.gl",
    "maps.app.goo.gl",
    "openstreetmap.org",
    "thomsonlocal.com",
    "bing.com",
    "yelp.co.uk",
    "yelp.com",
    "trustpilot.com",
    "wikipedia.org",
}


def blocked(host: str) -> bool:
    return not hostname(host) or any(host == d or host.endswith("." + d) for d in BLOCK)


def candidates(name: str) -> list[str]:
    base = normal(name)
    short = re.sub(
        r"\b(?:roofing|roofers|builders|plumbers|plumbing|decorators|heating|construction|electrical|landscaping|joinery|tiling|flooring|glazing|scaffolding|kitchens|bathrooms|handyman|plastering|fencing|lofts)\b",
        "",
        base,
    )
    stems = [k.replace(" ", "") for k in (base, short)]
    return list(
        dict.fromkeys(
            z + ending + "." + suf
            for z in stems
            if 3 <= len(z) <= 58
            for ending in ("", "ltd")
            for suf in ("co.uk", "com", "uk")
        )
    )


async def dns_lookup(net: Net, domain: str, q: str) -> list[str]:
    key = q + ":" + domain
    async with net.lock(key):
        hit = net.cache.get("dns", key)
        if hit is not None:
            return list(hit["answers"])
        net.check("dns")
        await net.limit.take("dns")
        try:
            results = await dns.asyncresolver.resolve(domain + ".", q, lifetime=3, search=False)
            values = [str(v) for v in results if str(v).split()[-1] != "."]
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            values = []
        except (dns.exception.DNSException, UnicodeError, ValueError):
            net.m.partial.add("dns")
            raise LookupError("temporary DNS failure") from None
        net.cache.put("dns", key, {"answers": values}, net.s.ttl["dns"])
        return values


async def public_ip(net: Net, host: str) -> str:
    ips = await dns_lookup(net, host, "A") or await dns_lookup(net, host, "AAAA")
    if not ips:
        return ""
    for ip in ips:
        val = ipaddress.ip_address(ip)
        if (
            not val.is_global
            or val.is_multicast
            or val.is_reserved
            or val.is_loopback
            or val.is_link_local
            or val.is_private
            or val.is_unspecified
            or getattr(val, "ipv4_mapped", None)
        ):
            raise PermissionError
    return ips[0]


def allowed(net: Net, h: str) -> bool:
    return bool(
        not blocked(h)
        and h.removeprefix("www.") in {x.lower().removeprefix("www.") for x in net.s.permitted_domains}
    )


async def fetch(net: Net, url: str, ip: str, cap: int) -> tuple[int, bytes, str]:
    # Keep the verified public address pinned while retaining the actual host for TLS and HTTP.
    h = hostname(url)
    if not allowed(net, h):
        raise PermissionError
    public = ipaddress.ip_address(ip)
    if not public.is_global or public.is_multicast:
        raise PermissionError
    target = httpx.URL(url).copy_with(host=ip)
    for attempt in range(2):
        await net.limit.take("web")
        try:
            async with asyncio.timeout(10):
                async with net.client.stream(
                    "GET",
                    target,
                    headers={"Host": h, "Accept": "text/html,text/plain", "Accept-Encoding": "identity"},
                    extensions={"sni_hostname": h},
                ) as r:
                    if r.status_code in (401, 403, 429):
                        raise PermissionError
                    if 300 <= r.status_code < 400:
                        return r.status_code, b"", r.headers.get("location", "")
                    if r.status_code >= 500 and not attempt:
                        continue
                    if r.status_code != 200:
                        return r.status_code, b"", ""
                    typ = r.headers.get("content-type", "text/html").lower()
                    if (
                        not typ.startswith(("text/", "application/xhtml"))
                        or r.headers.get("content-encoding", "identity") != "identity"
                    ):
                        raise PermissionError
                    buf = bytearray()
                    async for data in r.aiter_bytes(65536):
                        if len(buf) + len(data) > cap:
                            raise PermissionError
                        buf.extend(data)
                    return r.status_code, bytes(buf), ""
        except (httpx.HTTPError, TimeoutError) as e:
            if "certificate" in str(e).lower():
                if "expired" in str(e).lower():
                    raise ssl.CertificateError("expired") from None
                raise ssl.CertificateError("invalid") from None
            if attempt:
                raise ConnectionError from None
    raise ConnectionError


async def robots(net: Net, url: str, ip: str) -> None:
    u = urlsplit(url)
    key = u.scheme + "://" + u.netloc + "/robots.txt"
    data = net.cache.get("robots", key)
    if data is None:
        status, body, _ = await fetch(net, key, ip, 512000)
        if status not in (200, 404, 410):
            raise PermissionError
        data = net.cache.put(
            "robots", key, {"rules": body.decode("utf8", "replace")}, net.s.ttl["robots"]
        )
    rules = Protego.parse(data["rules"])
    if not rules.can_fetch(url, net.s.agent):
        raise PermissionError
    delay = rules.crawl_delay(net.s.agent)
    rate = rules.request_rate(net.s.agent)
    wait = max(float(delay or 0), float(rate.seconds) / max(1, rate.requests) if rate else 0.0)
    if wait > 10:
        raise PermissionError
    if wait:
        await asyncio.sleep(wait)


async def readpage(net: Net, url: str) -> Obj:
    base = hostname(url).removeprefix("www.")
    elapsed = 0.0
    for hop in range(4):
        h = hostname(url)
        if not allowed(net, h) or h.removeprefix("www.") != base:
            raise PermissionError
        ip = await public_ip(net, h)
        if not ip:
            raise ConnectionError
        await robots(net, url, ip)
        start = time.perf_counter()
        status, body, location = await fetch(net, url, ip, 2_000_000)
        elapsed += time.perf_counter() - start
        if status == 200:
            return page(body, url, round(1000 * elapsed), hop) | {"url": url}
        if not location:
            raise ConnectionError
        dest = urlsplit(urljoin(url, location))
        if (
            dest.scheme not in ("http", "https")
            or dest.query
            or dest.username
            or "@" in dest.path
            or (url.startswith("https:") and dest.scheme != "https")
        ):
            raise PermissionError
        url = dest._replace(fragment="").geturl()
    raise ConnectionError


async def inspect(net: Net, b: Obj, url: str) -> Obj:
    h = hostname(url)
    async with net.lock("website:" + root(h)):
        domain = root(h)
        if domain in net.site_pages:
            pages = net.site_pages[domain]
            home = pages[0]
        else:
            if domain in net.domains:
                raise PermissionError
            home = await readpage(net, url)
            net.domains.add(domain)
            pages = [home]
            if home["contact"] and not home["parked"]:
                try:
                    pages.append(await readpage(net, home["contact"]))
                except (PermissionError, ConnectionError, LookupError, ssl.CertificateError):
                    pass
            net.site_pages[domain] = pages
        if home["parked"]:
            return {"site_status": "parked"}
        words = " ".join(p["text"] for p in pages)
        if not owns(b, words):
            return {"site_status": "unconfirmed"}
        features = home["features"]
        for k in ("form", "tel", "schema"):
            features[k] = any(p["features"][k] for p in pages)
        signals = [
            k
            for k, t in taxonomy(net.s.trades_file).items()
            if t.keywords and pattern(tuple(t.keywords)).search(words)
        ]
        return {
            "site_status": "confirmed",
            "website": home["url"],
            "features": features,
            "site_trades": signals,
            "emails": sorted({a for p in pages for a in p["emails"]}),
            "phones": sorted({a for p in pages for a in p["phones"]}),
            "published": {k: {v: p["url"] for p in pages for v in p[k]} for k in ("emails", "phones")},
        }


def qualifies_without_site(b: Obj) -> bool:
    if b.get("website") or any(root(w) not in SOCIAL for w in b.get("websites", [])):
        return False
    return b.get("site_status") == "no_site" or (
        b.get("site_status") == "social_only" and bool(b.get("independent_site_checked"))
    )


async def check_site(net: Net, b: Obj) -> Obj:
    links = [w for w in b.get("websites", []) if w]
    direct = next((w for w in links if root(w) not in SOCIAL), "")
    social = bool(links and not direct)
    host = hostname(direct)
    if social and not b.get("name"):
        return {"site_status": "social_only"}
    if host == "business.site" or host.endswith(".business.site"):
        return {"site_status": "retired"}
    if direct and blocked(host):
        return {"site_status": "restricted"}
    choices = [host] if host else candidates(b["name"])
    choices = [x for x in choices if not blocked(x)]
    reason = "no_site" if choices else "unchecked"
    for domain in choices:
        if blocked(domain):
            continue
        try:
            ip = await public_ip(net, domain)
            if not ip:
                if host:
                    return {"site_status": "broken"}
                continue
            if not allowed(net, domain):
                if reason == "no_site":
                    reason = "restricted"
                continue
            url = "https://" + domain + "/"
            try:
                data = await inspect(net, b, url)
            except ConnectionError:
                if direct and not direct.startswith("http:"):
                    raise
                data = await inspect(net, b, "http://" + domain + "/")
            if data["site_status"] == "confirmed":
                return data
            reason = data["site_status"]
        except ssl.CertificateError as e:
            reason = "expired_ssl" if "expired" in str(e) else "broken"
        except ConnectionError:
            reason = "broken"
        except (PermissionError, ValueError):
            reason = "restricted"
        except LookupError:
            reason = "unchecked"
    if social and reason == "no_site":
        return {"site_status": "social_only", "independent_site_checked": True}
    return {"site_status": reason}


async def enrich(net: Net, b: Obj) -> Obj:
    async with net.global_limit:
        data = await check_site(net, b)
        verified = []
        for a in set(b.get("emails", []) + data.get("emails", [])):
            try:
                if await dns_lookup(net, a.split("@")[-1], "MX"):
                    verified.append(a)
            except LookupError:
                continue
        data["mx"] = sorted(verified)
        return data
