import json
import re
from datetime import date
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..models import Obj, clean, compact
from .contacts import emails, hostname, phone, phones
from .match import normal


def owns(b: Obj, text: str) -> bool:
    num = b["id"].removeprefix("ch:")
    if b["id"].startswith("ch:") and re.search(r"(?<!\w)" + re.escape(num) + r"(?!\w)", text, re.I):
        return True
    words = normal(b["name"])
    same = bool(len(words) > 2 and " " + words + " " in " " + normal(text) + " ")
    if not same:
        return False
    pc = compact(b.get("pc", ""))
    addr = normal(b.get("address", ""))
    return bool(
        (len(pc) >= 5 and pc in compact(text))
        or (len(addr) > 8 and addr in normal(text))
        or {phone(n) for n in b.get("phones", [])}.intersection(phones(text))
    )


def page(body: bytes, url: str, ms: int, redirects: int) -> Obj:
    doc = HTMLParser(body)

    def attr(selector: str, k: str) -> str:
        node = doc.css_first(selector)
        return str(node.attributes.get(k) or "") if node else ""

    def exists(q: str) -> bool:
        return doc.css_first(q) is not None

    raw = body.decode("utf8", "replace").lower()
    cms = next(
        (
            label
            for label, parts in {
                "WordPress": ["wp-content/", "wp-includes/"],
                "Wix": ["wixstatic.com", "wix.com"],
                "Squarespace": ["squarespace"],
                "GoDaddy": ["godaddysites", "godaddy.com/website"],
                "Weebly": ["weebly.com"],
                "Jimdo": ["jimdo.com", "jimdofree"],
            }.items()
            if any(k in raw for k in parts)
        ),
        "custom",
    )
    schema = False

    def local(data: object) -> bool:
        if isinstance(data, list):
            return any(local(x) for x in data)
        if not isinstance(data, dict):
            return False
        return bool(
            re.search(
                r"LocalBusiness|HomeAndConstructionBusiness|RoofingContractor|Plumber|Electrician|GeneralContractor|HousePainter",
                str(data.get("@type", "")),
                re.I,
            )
        ) or local(data.get("@graph"))

    for node in doc.css('script[type="application/ld+json"]'):
        try:
            schema |= local(json.loads(node.text()))
        except (ValueError, RecursionError):
            pass
    title = doc.css_first("title")
    feat: Obj = dict(
        reachable=True,
        https=url.startswith("https://"),
        redirects=redirects,
        mobile=bool(attr('meta[name="viewport"]', "content")),
        html_bytes=len(body),
        ms=ms,
        cms=cms,
        form=exists("form"),
        tel=exists('a[href^="tel:"]'),
        schema=schema,
        title=bool(title and title.text().strip()),
        description=bool(attr('meta[name="description"]', "content")),
    )
    for tag in doc.css("script,style,noscript,template"):
        tag.decompose()
    text = clean(doc.text(separator=" ", strip=True))
    years = re.findall(r"(?:©|copyright)\s*(?:(?:19|20)\d\d\s*[-–]\s*)?((?:19|20)\d\d)", text, re.I)
    feat["year"] = max(map(int, years), default=None)
    feat["age"] = [
        k
        for k, v in [
            ("tables", exists("table table,table[width]")),
            ("legacy_library", bool(re.search(r"jquery[-.]1\.[0-9]+\.", raw))),
            ("flash", ".swf" in raw),
            ("old_footer", years and int(feat["year"]) < date.today().year - 4),
        ]
        if v
    ]
    published = [text]
    contact = ""
    for a in doc.css("a[href]"):
        href = str(a.attributes.get("href") or "")
        if href.lower().startswith(("mailto:", "tel:")):
            published.append(href.partition(":")[2].split("?")[0])
            continue
        if not contact and re.search(r"(?:contact|enquir|get.in.touch)", href + " " + a.text(), re.I):
            try:
                dest = urlsplit(urljoin(url, href))
                if (
                    hostname(dest.geturl()) == hostname(url)
                    and dest.scheme == urlsplit(url).scheme
                    and dest.path not in ("", "/")
                    and re.fullmatch(r"/[a-zA-Z0-9_./-]+", dest.path)
                ):
                    contact = dest._replace(query="", fragment="").geturl()
            except ValueError:
                continue
    text = " ".join(published)
    parked = bool(
        re.search(
            r"(?:this domain (?:name )?is (?:for sale|parked)|buy this domain|domain parking|sedo domain)",
            text,
            re.I,
        )
    )
    return dict(
        text=text,
        features=feat,
        emails=emails(text),
        phones=phones(text),
        contact=contact,
        parked=parked,
    )
