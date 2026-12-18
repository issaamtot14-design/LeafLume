"""Extract phone evidence within individual saved directory cards, never across cards."""

import re
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ..cache import digest
from ..enrich.contacts import hostname, phone, phones, safe_text
from ..evidence import listing_reference
from ..london import LONDON as IN_LONDON
from ..london import PLACES, classify
from ..site_review import name_key

TRADES = {
    "builders": "builders",
    "general contractors": "builders",
    "plumbers": "plumbing",
    "painters and decorators": "painting",
    "roofers and roofing": "roofing",
    "roofing contractors": "roofing",
    "landscape gardeners": "landscaping",
    "landscapers": "landscaping",
    "carpenters": "joinery",
    "plasterers": "plastering",
    "electricians": "electrical",
    "builder": "builders",
    "building / extensions / conversions": "builders",
    "plumber": "plumbing",
    "plumbing and heating": "plumbing",
    "heating engineer": "plumbing",
    "roofer": "roofing",
    "roofing": "roofing",
    "kitchen fitter": "kitchens",
    "scaffolder": "scaffolding",
    "landscape gardener": "landscaping",
    "gardening and landscaping": "landscaping",
    "painter and decorator": "painting",
    "painting and decorating": "painting",
    "carpentry and joinery": "joinery",
    "electrician": "electrical",
    "electrical": "electrical",
    "glazier": "glazing",
    "windows and doors": "glazing",
    "plastering": "plastering",
}
SELECTORS = {
    "trustatrader.com": (
        ".profile-review-card",
        ".profile-review-card__heading-link",
        '.profile-review-card__tel-no a[href^="tel:"]',
    ),
    "yellowtom.co.uk": (".yt-listing-card", ".yt-biz-name a", '.icon-phone a[href^="tel:"]'),
    "southerntrades.co.uk": ("li.card", ".card-title a", 'a.card-phone[href^="tel:"]'),
    "localtradesuk.com": ("article.listing-card", "h3 a", '.listing-actions a[href^="tel:"]'),
}
POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
LONDON = PLACES


def identity(name: str) -> str:
    return name_key(name) or re.sub(r"\W", "", name.casefold())


@dataclass(frozen=True)
class Listing:
    name: str
    trade: str
    town: str
    postcode: str
    area: str
    number: str
    profile: str
    source: str
    sites: tuple[str, ...]
    captured: str
    problem: str = ""

    @property
    def key(self) -> str:
        return digest("|".join((self.profile, self.name, self.number, self.area, self.trade)))[:20]

    @property
    def london(self) -> bool:
        """Confirmed Greater London from the listing alone. Boundary districts are not confirmed."""
        return self.london_status() == IN_LONDON

    def london_status(self, region: str = "") -> str:
        """london, outside, boundary or unknown; region is the ONS region from postcode geography."""
        return classify(self.postcode, self.town, self.area, region)


def text(node: LexborNode | None) -> str:
    return " ".join(node.text(separator=" ", strip=True).split()) if node else ""


def extract(markup: str, source: str, captured: str) -> tuple[int, list[Listing]]:
    host = hostname(source).removeprefix("www.")
    page = re.sub(r"\?page=[1-9]\d*$", "", source)
    if host not in SELECTORS or not listing_reference(page):
        raise ValueError("unsupported directory page")
    selector, heading, tel_selector = SELECTORS[host]
    cards = LexborHTMLParser(markup).css(selector)
    rows = []
    for card in cards:
        names = card.css(heading)
        if len(names) != 1 or any(node.mem_id != card.mem_id for node in card.css(selector)):
            continue
        name = text(names[0])
        href = names[0].attributes.get("href") or ""
        profile = urljoin(source, href)
        if (
            not name
            or not href
            or hostname(profile) != hostname(source)
            or not listing_reference(profile)
        ):
            continue
        contacts = card.css(tel_selector)
        if host == "trustatrader.com":
            fields = card.css(".profile-review-card__desc p:first-child b")
            if len(fields) < 2:
                continue
            category, town = text(fields[0]), text(fields[1])
            area = text(card.css_first(".profile-review-card__desc p"))
            address = text(card.css_first('[itemprop="postalCode"]'))
        elif host == "southerntrades.co.uk":
            area = address = text(card.css_first(".card-meta"))
            category, _, location = area.partition(" in ")
            town = location.split(",")[0]
        elif host == "localtradesuk.com":
            meta = text(card.css_first(".listing-meta"))
            category = meta.split("·")[0].split(",")[0].strip()
            address = text(card.css_first(".listing-area"))
            area = " · ".join([address, meta])
            town = address.split(",")[-2].strip() if "," in address else ""
        else:
            category = text(card.css_first(".yt-cat-tag"))
            area = address = text(card.css_first(".icon-addr"))
            town = area.split(",")[-2].strip() if "," in area else ""
        trade = TRADES.get(category.lower().replace("&", "and"))
        if not trade or not area or not contacts:
            continue
        match = POSTCODE.search(address)
        postcode = f"{match[1]} {match[2]}".upper() if match else ""
        if not town and not postcode:
            continue
        sites = []
        problems = []
        if host == "yellowtom.co.uk" and town and not LONDON.search(town):
            problems.append("Check town against London postcode or service area")
        if host == "southerntrades.co.uk" and (domain := text(card.css_first(".card-web span"))):
            sites.append(domain if "://" in domain else "https://" + domain)
        for anchor in card.css(".icon-web a, a[itemprop='sameAs'], a[href^='http']"):
            if host == "localtradesuk.com" and text(anchor).casefold() not in (
                "visit website",
                "website",
            ):
                continue
            url = urljoin(source, anchor.attributes.get("href") or "")
            if hostname(url) == hostname(source):
                continue
            if not hostname(url):
                problems.append("Invalid website link")
            elif url not in sites:
                sites.append(url)
        if card.css_first(".icon-web, .card-web") and not sites:
            problems.append("Unresolved directory website link")
        numbers = set()
        for anchor in contacts:
            line = phone((anchor.attributes.get("href") or "")[4:])
            printed = phones(text(anchor))
            if not line or (printed and printed != [line]):
                problems.append("Displayed phone and telephone link disagree")
            if line:
                numbers.add(line)
        if safe_text(name) != name or safe_text(area) != area or "@" in name:
            continue
        for number in sorted(numbers):
            rows.append(
                Listing(
                    name,
                    trade,
                    town,
                    postcode,
                    area,
                    number,
                    profile,
                    source,
                    tuple(sites),
                    captured,
                    ". ".join(dict.fromkeys(problems)),
                )
            )
    return len(cards), rows


def conflicts(rows: list[Listing]) -> dict[str, set[str]]:
    """Check the entire input before releasing a batch, including later collisions."""
    owners: dict[str, set[str]] = defaultdict(set)
    profiles: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    identities: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    sites: dict[tuple[str, str], set[tuple[str, ...]]] = defaultdict(set)
    for row in rows:
        name = identity(row.name)
        owners[row.number].add(name)
        area = row.postcode or row.town.casefold()
        profiles[row.profile].add((name, row.trade, area))
        identities[name].add((row.number, row.trade, area))
        sites[name, row.number].add(row.sites)
    result: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if len(owners[row.number]) > 1:
            result[row.key].add("Phone shared by different business names")
        if len(sites[identity(row.name), row.number]) > 1:
            result[row.key].add("Website links differ between listings")
        if len(profiles[row.profile]) > 1 or len(identities[identity(row.name)]) > 1:
            result[row.key].add("Multiple lines or inconsistent trade, name or postcode")
    return result
