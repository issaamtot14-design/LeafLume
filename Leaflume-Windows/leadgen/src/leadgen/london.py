"""Greater London test for directory listings.

Order of evidence:
1. ONS region from postcode geography (the ``geo`` table, filled from postcodes.io), when supplied.
2. The postcode district. The London postal districts (E, EC, N, NW, SE, SW, W, WC) lie wholly inside
   Greater London. Outer areas are listed district by district: wholly London, straddling the boundary,
   or outside. Any other postcode area is outside.
3. Only when there is no usable postcode: the post town or locality. A London place name that appears
   only in the street line (for example "Harrow Bottom Road, Virginia Water") never counts.

Boundary districts are never assumed either way. Without a region lookup they come back as "boundary"
for a person to confirm.
"""

from __future__ import annotations

import re

LONDON = "london"
OUTSIDE = "outside"
BOUNDARY = "boundary"
UNKNOWN = "unknown"

INNER_AREAS = frozenset({"E", "EC", "N", "NW", "SE", "SW", "W", "WC"})


def _span(area: str, *numbers: int | range) -> set[str]:
    out: set[str] = set()
    for n in numbers:
        out.update(f"{area}{i}" for i in (n if isinstance(n, range) else (n,)))
    return out


# Districts lying wholly or almost wholly inside Greater London.
WHOLLY = frozenset(
    _span("BR", range(1, 8))
    | _span("CR", 0, 2, 4, 7, 8, 9, 44, 90)
    | _span("DA", 5, 6, 7, 8, 14, 15, 16, 17, 18)
    | _span("EN", 1, 2, 3, 4)
    | _span("HA", 0, 1, 2, 3, 4, 5, 7, 8, 9)
    | _span("IG", 1, 2, 3, 4, 5, 6, 11)
    | _span("KT", 1, 2, 3, 5, 9)
    | _span("RM", range(1, 4), range(5, 14))
    | _span("SM", range(1, 7))
    | _span("TW", range(1, 15))
    | _span("UB", range(1, 9), 10, 11, 18)
)
# Districts split by the Greater London boundary. Confirm them from postcode geography or by hand.
STRADDLING = frozenset(
    {
        "BR8",  # Swanley (Kent) with fringes of Bromley
        "CR3",  # Caterham and Whyteleafe (Surrey) with edges of Croydon
        "CR5",  # Coulsdon (Croydon) and Chipstead (Surrey)
        "DA1",  # Crayford (Bexley) and Dartford (Kent)
        "EN5",  # High Barnet and Arkley (Barnet) with fringes of Hertsmere
        "HA6",  # Northwood (Hillingdon) and Moor Park (Three Rivers)
        "IG7",  # Hainault (Redbridge) and Chigwell (Essex)
        "IG8",  # Woodford Green (Redbridge) with fringes of Epping Forest
        "KT4",  # Worcester Park (Sutton, Kingston) and Epsom and Ewell
        "KT6",  # Surbiton and Tolworth (Kingston) and Long Ditton (Surrey)
        "KT17",  # Ewell (Surrey) with fringes of Sutton
        "KT19",  # West Ewell (Surrey) with fringes of Kingston
        "RM4",  # Havering-atte-Bower (Havering) and Abridge, Stapleford (Essex)
        "RM14",  # Upminster (Havering) and parts of Brentwood, Thurrock
        "TN14",  # Cudham (Bromley) and Halstead, Badgers Mount (Kent)
        "TN16",  # Biggin Hill (Bromley) and Westerham (Kent)
        "UB9",  # Harefield (Hillingdon) and Denham (Buckinghamshire)
        "WD6",  # Borehamwood (Hertsmere) with fringes of Barnet
        "WD23",  # Bushey (Hertsmere) with fringes of Harrow
    }
)

PLACES = re.compile(
    r"\b(?:London|Barnet|Bexley(?:heath)?|Croydon|Thornton Heath|Coulsdon|Purley|Harrow|"
    r"Stanmore|Pinner|Ealing|Greenford|Southall|Northolt|Sidcup|Orpington|Welling|Erith|"
    r"Islington|Haringey|Enfield|Bromley|Edgware|Finchley|Lewisham|Ruislip|Wembley|"
    r"Carshalton|Redbridge|Barking|Dagenham|Brent|Camden|Newham|Hounslow|Hackney|"
    r"Westminster|Walthamstow|Lambeth|Kingston upon Thames|Merton|Wandsworth|Southwark|"
    r"Twickenham|Richmond upon Thames|Uxbridge|Acton|Chiswick|Romford|Ilford|"
    r"Kenley|Beckenham|Beddington|Wallington|Mitcham|Isleworth|West Drayton)\b",
    re.I,
)
STREET = re.compile(
    r"\b(?:road|rd|street|st|lane|ln|avenue|ave|close|cl|way|drive|dr|gardens|gdns|grove|gro|"
    r"crescent|cres|terrace|place|pl|hill|court|ct|parade|mews|walk|row|square|sq|park|rise|"
    r"green|vale|view|yard|estate|house|unit|bottom)\b",
    re.I,
)
POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})?\b")


def outcode(postcode: str) -> str:
    """Outward code (district) of a full postcode or a bare district, else ""."""
    value = " ".join(postcode.upper().split())
    match = re.fullmatch(r"([A-Z]{1,2}\d[A-Z\d]?)(?:\s*\d[A-Z]{2})?", value)
    return match[1] if match else ""


def by_district(code: str) -> str:
    area = re.match(r"[A-Z]+", code)
    if not area:
        return UNKNOWN
    if area[0] in INNER_AREAS:
        return LONDON
    # The numeric part, without the sub-district letter of districts like EC1A or W1D.
    base = area[0] + re.sub(r"\D.*$", "", code[len(area[0]) :])
    if base in STRADDLING or code in STRADDLING:
        return BOUNDARY
    if base in WHOLLY or code in WHOLLY:
        return LONDON
    return OUTSIDE


def locality(area: str) -> str:
    """The address with its street line and postcode removed."""
    parts = [p.strip() for p in POSTCODE.sub("", area.upper()).split(",") if p.strip()]
    if len(parts) > 1:
        # The first line is the street; later lines that open with a number are further street lines.
        return ", ".join(p for p in parts[1:] if not re.match(r"\d", p))
    if parts and (streets := list(STREET.finditer(parts[0]))):
        # One undivided line: keep only what follows the last street word.
        return parts[0][streets[-1].end() :].strip()
    return parts[0] if parts else ""


def classify(postcode: str = "", town: str = "", area: str = "", region: str = "") -> str:
    if region:
        return LONDON if region.strip().upper() == "LONDON" else OUTSIDE
    code = outcode(postcode)
    if not code:
        match = POSTCODE.search(area.upper())
        code = outcode(match[0]) if match and match[2] else ""
    if code:
        return by_district(code)
    if PLACES.search(town) or PLACES.search(locality(area)):
        return LONDON
    return UNKNOWN
