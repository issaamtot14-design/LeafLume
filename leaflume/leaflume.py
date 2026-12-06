"""Leaflume lead research pipeline (deterministic layer). Run `python leaflume.py -h`."""
from __future__ import annotations
import argparse, csv, datetime as dt, hashlib, json, re, shutil, socket, sqlite3, sys, unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import phonenumbers

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "Leaflume_Research.db"
OUT = ROOT / "out"
STG = ROOT / "staging"
AUDIT = ROOT / "screening_audit"
LOG = ROOT / "logs"
TARGET = 1000
OVERTURE = ROOT / "data" / "overture_gb_2026-11-18.parquet"
OVERTURE_RELEASE = "2026-11-18.0"
SCREEN_VALID_DAYS = 28
TODAY = dt.date.today().isoformat()

# ---------------------------------------------------------------- geography
P1 = set("TW1 TW2 TW9 TW10 TW11 TW12 TW13 TW15 TW16 TW17 KT1 KT2 KT7 KT8".split())
P2 = set(("W4 W5 W6 W7 W13 TW3 TW4 TW5 TW6 TW7 TW8 TW14 TW18 TW19 TW20 SW6 SW13 SW14 SW15 SW18 SW19 SW20 "
          "KT3 KT4 KT5 KT6 KT9 KT10 KT12 KT13 KT17 KT18 KT19 KT22 SM1 SM2 SM3 SM4").split())
LONDON_AREAS = {"E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "HA", "IG", "SM", "UB"}
LONDON_EXTRA = ({f"EN{i}" for i in range(1, 6)} | {f"RM{i}" for i in range(1, 15)} |
                {f"DA{i}" for i in (1, 5, 6, 7, 8, 14, 15, 16, 17, 18)} | {f"TW{i}" for i in range(1, 15)} |
                {f"KT{i}" for i in (1, 2, 3, 4, 5, 6, 9)})
HOME_COUNTY_AREAS = {"GU": "Surrey", "RH": "Surrey", "KT": "Surrey", "TW": "Surrey", "SL": "Berkshire", "RG": "Berkshire",
                     "HP": "Buckinghamshire", "MK": "Buckinghamshire", "AL": "Hertfordshire", "SG": "Hertfordshire",
                     "WD": "Hertfordshire", "EN": "Hertfordshire", "CM": "Essex", "SS": "Essex", "CO": "Essex",
                     "RM": "Essex", "IG": "Essex", "ME": "Kent", "TN": "Kent", "CT": "Kent", "DA": "Kent", "BR": "Kent"}


def outward(pc: str | None) -> str:
    pc = re.sub(r"[^A-Z0-9 ]", "", (pc or "").upper()).strip()
    if not pc:
        return ""
    if " " in pc:
        return pc.split()[0]
    if len(pc) >= 5:
        return pc[:-3]
    return pc


def area_of(district: str) -> str:
    m = re.match(r"[A-Z]+", district or "")
    return m.group(0) if m else ""


def geo(district: str) -> tuple[int, str]:
    """Return (priority, region label)."""
    if not district:
        return 5, ""
    if district in P1:
        return 1, "Greater London / Surrey border"
    if district in P2:
        return 2, "Greater London / Surrey border"
    a = area_of(district)
    if (a in LONDON_AREAS and not (a == "CR" and district in {"CR3", "CR6"})) or district in LONDON_EXTRA:
        return 3, "Greater London"
    if a in HOME_COUNTY_AREAS:
        return 4, HOME_COUNTY_AREAS[a]
    return 5, ""


# ---------------------------------------------------------------- normalisation
def norm_phone(raw) -> tuple[str, str]:
    """Return (national digits, problem). problem == '' when plausible UK business number."""
    if raw is None:
        return "", "missing"
    s = str(raw).strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.split(r"(?i)\s*(ext|x|extension)\.?\s*\d+$", s)[0]
    if not s:
        return "", "missing"
    digits = re.sub(r"\D", "", s)
    if s.startswith("+") or digits.startswith("0044") or (digits.startswith("44") and len(digits) == 12):
        s2 = "+" + digits.lstrip("0") if not s.startswith("+") else s
    elif not digits.startswith("0") and len(digits) in (9, 10):
        s2 = "0" + digits  # leading zero lost in a spreadsheet
    else:
        s2 = digits
    try:
        p = phonenumbers.parse(s2, "GB")
    except phonenumbers.NumberParseException:
        return "", "unparseable"
    if p.country_code != 44:
        return "", "not UK"
    nat = "0" + str(p.national_number)
    if not phonenumbers.is_valid_number(p):
        return nat, "invalid UK range"
    t = phonenumbers.number_type(p)
    if t in (phonenumbers.PhoneNumberType.PREMIUM_RATE, phonenumbers.PhoneNumberType.PERSONAL_NUMBER,
             phonenumbers.PhoneNumberType.PAGER, phonenumbers.PhoneNumberType.SHARED_COST):
        return nat, "non-business range"
    return nat, ""


FREEMAIL = {"gmail.com", "googlemail.com", "hotmail.com", "hotmail.co.uk", "outlook.com", "outlook.co.uk", "live.com",
            "live.co.uk", "yahoo.com", "yahoo.co.uk", "icloud.com", "me.com", "msn.com", "btinternet.com", "aol.com",
            "mail.com", "sky.com", "ntlworld.com", "virginmedia.com", "talktalk.net", "btopenworld.com", "gmx.com",
            "gmx.co.uk", "protonmail.com", "proton.me", "ymail.com", "rocketmail.com", "tiscali.co.uk", "blueyonder.co.uk",
            "aol.co.uk", "mac.com", "zoho.com", "yandex.com", "inbox.com", "email.com", "plus.com", "o2.co.uk"}
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

NOT_WEBSITES = ("facebook.com", "fb.com", "instagram.com", "twitter.com", "x.com", "linkedin.com", "tiktok.com",
                "youtube.com", "google.com", "g.page", "goo.gl", "business.site", "checkatrade.com", "mybuilder.com",
                "yell.com", "trustatrader.com", "ratedpeople.com", "bark.com", "nextdoor.co.uk", "nextdoor.com",
                "company-information.service.gov.uk", "houzz.co.uk", "houzz.com", "whatsapp.com", "wa.me",
                "yelp.co.uk", "yelp.com", "freeindex.co.uk", "cylex-uk.co.uk", "hotfrog.co.uk", "thomsonlocal.com",
                "192.com", "trustedtraders.which.co.uk", "overturemaps.org", "openstreetmap.org", "pinterest.com",
                "pinterest.co.uk", "threads.net", "linktr.ee", "mybuilder.co.uk", "myjobquote.co.uk", "scoot.co.uk",
                "yourlocal.guide", "ourlocalexpert.co.uk", "ahandylocaluk.com", "trustpilot.com", "find-open.co.uk",
                "uk.trustpilot.com", "endole.co.uk", "companycheck.co.uk", "opencorporates.com", "bizdb.co.uk")
# Note: business.site (old Google Business sites) is Google-hosted profile, treated as profile, not independent site.


def domain(url: str | None) -> str:
    if not url:
        return ""
    u = url if "://" in url else "http://" + url
    d = (urlparse(u).hostname or "").lower()
    return d[4:] if d.startswith("www.") else d


def is_third_party(url: str) -> bool:
    d = domain(url)
    return any(d == x or d.endswith("." + x) for x in NOT_WEBSITES)


def norm_name(n: str | None) -> str:
    n = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
    n = n.replace("&", " and ")
    n = re.sub(r"[^a-z0-9 ]", " ", n)
    stop = {"ltd", "limited", "the", "and", "co", "uk", "services", "service", "company", "llp", "plc", "group"}
    return " ".join(w for w in n.split() if w not in stop)


# ---------------------------------------------------------------- trades
TRADE_RULES = [  # (regex on category/name text, trade label)
    (r"electric", "Electrical"),
    (r"plumb|heating|gas_|boiler|hvac|gas engineer|central heating", "Plumbing and heating"),
    (r"roof", "Roofing"),
    (r"landscap|garden|tree_service|tree surgeon|arborist|lawn|fenc|paving|driveway|patio|decking", "Landscaping, gardens and fencing"),
    (r"carpent|joiner|cabinet|wood", "Carpentry and joinery"),
    (r"paint|decorat", "Painting and decorating"),
    (r"plaster|render", "Plastering and rendering"),
    (r"tile|tiling", "Tiling"),
    (r"floor|carpet_install", "Flooring"),
    (r"kitchen", "Kitchen fitting"),
    (r"bathroom", "Bathroom fitting"),
    (r"loft", "Loft conversions"),
    (r"brick|mason|stonework", "Bricklaying"),
    (r"glaz|window|door", "Windows, doors and glazing"),
    (r"gutter", "Roofing"),
    (r"insulation|drywall", "Plastering and rendering"),
    (r"builder|building|construction|contractor|renovat|extension|handyman|home_improvement|remodel|refurb|property_maint", "General building and construction"),
]
TRADE_TAX = {"electrician", "plumbing", "gardener", "carpenter", "painting", "roofing", "plasterer", "handyman",
             "flooring_contractor", "landscaping", "tiling", "hvac_service", "windows_installation", "paving_contractor",
             "tree_service", "bathroom_remodeling", "masonry_contractor", "gutter_service", "masonry_concrete",
             "insulation_installation", "drywall_service", "kitchen_remodeling", "lawn_service", "contractor",
             "building_or_construction_service", "building_contractor", "fence_and_gate_sales_service"}
GENERIC_TAX = {"home_service"}
OVERTURE_TRADE_CATS = re.compile(
    r"electrician|plumb|hvac|heating|roof|landscap|gardener|lawn|tree_service|fence|fencing|paving|driveway|carpent|"
    r"joiner|cabinet_mak|painter|painting|decorat|plaster|tile|tiling|flooring|carpet_install|kitchen_remodel|"
    r"bathroom_remodel|kitchen_and_bath|home_improvement|general_contractor|contractor|builder|construction|"
    r"masonry|brick|stucco|handyman|renovat|remodel|gutter|chimney|damp|insulation|glazing|window_install|"
    r"door_install|deck|patio|concrete|groundwork|loft|extension|property_maintenance|home_service|home_repair")
EXCLUDE_CATS = re.compile(r"supplier|supply|store|shop|wholesal|manufactur|rental|hire|school|training|software|"
                          r"agency|engineering_services|civil_engineer|architect|surveyor|estate_agent|real_estate|"
                          r"commercial_construction|demolition|cleaning|pest|locksmith|security|solar|pool|appliance|"
                          r"furniture|interior_design|car|auto|boat|marine|church|club|restaurant|hotel")


def trade_of(text: str) -> str:
    t = (text or "").lower()
    for rx, lab in TRADE_RULES:
        if re.search(rx, t):
            return lab
    return ""


# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses(
 lead_id TEXT PRIMARY KEY, name TEXT, norm_name TEXT, trade TEXT, town TEXT, borough TEXT, county TEXT, region TEXT,
 postcode TEXT, district TEXT, geo_priority INT, phone_raw TEXT, phone_norm TEXT, phone_problem TEXT, phone_source_url TEXT,
 email TEXT, email_source_url TEXT, contact_name TEXT, contact_source_url TEXT, second_source_url TEXT, profile_url TEXT,
 company_type TEXT, website_status TEXT DEFAULT 'UNCHECKED', website_url TEXT, website_evidence TEXT, website_queries TEXT,
 website_checked TEXT, status TEXT, reason_code TEXT, outstanding TEXT, origin TEXT, origin_ref TEXT, overture_id TEXT,
 rating INT, reviews TEXT, activity TEXT, notes TEXT, date_verified TEXT, duplicate_of TEXT, closed INT DEFAULT 0,
 chain INT DEFAULT 0, tps_status TEXT DEFAULT 'PENDING', ctps_status TEXT DEFAULT 'PENDING', dnc_status TEXT DEFAULT 'NONE_RECORDED',
 screening_date TEXT, screening_expiry TEXT, screening_provider TEXT, screening_batch TEXT, screening_cert TEXT,
 call_status TEXT, followup TEXT, batch_id TEXT, created TEXT, updated TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ux_overture ON businesses(overture_id) WHERE overture_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_phone ON businesses(phone_norm);
CREATE INDEX IF NOT EXISTS ix_status ON businesses(status, geo_priority);
CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY, lead_id TEXT, kind TEXT, url TEXT, excerpt TEXT, checked TEXT,
 UNIQUE(lead_id, kind, url));
CREATE TABLE IF NOT EXISTS searches(id INTEGER PRIMARY KEY, lead_id TEXT, query TEXT, source TEXT, checked TEXT, outcome TEXT,
 UNIQUE(lead_id, query));
CREATE TABLE IF NOT EXISTS coverage(area TEXT, trade TEXT, source TEXT, checked TEXT, candidates INT, notes TEXT,
 PRIMARY KEY(area, trade, source));
CREATE TABLE IF NOT EXISTS sources(name TEXT PRIMARY KEY, url TEXT, status TEXT, terms TEXT, notes TEXT, checked TEXT);
CREATE TABLE IF NOT EXISTS dnc(phone_norm TEXT PRIMARY KEY, business TEXT, reason TEXT, recorded TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS screening(id INTEGER PRIMARY KEY, batch_id TEXT, phone_norm TEXT, result_raw TEXT, tps TEXT, ctps TEXT,
 date_screened TEXT, expiry TEXT, provider TEXT, cert_ref TEXT, cert_path TEXT, upload_path TEXT, result_path TEXT, imported TEXT,
 UNIQUE(batch_id, phone_norm));
CREATE TABLE IF NOT EXISTS screening_map(batch_id TEXT, lead_id TEXT, business TEXT, phone_original TEXT, phone_norm TEXT,
 export_date TEXT, upload_file TEXT, PRIMARY KEY(batch_id, lead_id));
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""
COLS = None


def connect(path: Path | str = DB) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True) if str(path) != ":memory:" else None
    c = sqlite3.connect(str(path), timeout=120)
    c.row_factory = sqlite3.Row
    if str(path) != ":memory:":
        c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    return c


def cols(c) -> list[str]:
    return [r[1] for r in c.execute("PRAGMA table_info(businesses)")]


def next_id(c) -> str:
    n = 0
    for (lid,) in c.execute("SELECT lead_id FROM businesses"):
        m = re.match(r"LL-(\d+)", lid or "")
        if m:
            n = max(n, int(m.group(1)))
    return f"LL-{n + 1:06d}"


def upsert(c, rec: dict, key="lead_id") -> str:
    """Insert or update a business. Existing non-empty values are kept unless rec provides new ones."""
    rec = {k: v for k, v in rec.items() if k in cols(c)}
    for k, v in list(rec.items()):
        if isinstance(v, str):
            rec[k] = v.strip()
        elif isinstance(v, (dt.date, dt.datetime)):
            rec[k] = v.date().isoformat() if isinstance(v, dt.datetime) else v.isoformat()
    if "name" in rec:
        rec["norm_name"] = norm_name(rec["name"])
    if "phone_raw" in rec:
        rec["phone_norm"], rec["phone_problem"] = norm_phone(rec["phone_raw"])
    if "postcode" in rec and rec.get("postcode"):
        rec["district"] = outward(rec["postcode"])
        p, region = geo(rec["district"])
        rec.setdefault("geo_priority", p)
        if region and not rec.get("region"):
            rec["region"] = region
    rec["updated"] = TODAY
    lid = rec.get(key)
    row = c.execute(f"SELECT lead_id FROM businesses WHERE {key}=?", (lid,)).fetchone() if lid else None
    if row:
        sets = ", ".join(f"{k}=COALESCE(NULLIF(?,''), {k})" for k in rec)
        c.execute(f"UPDATE businesses SET {sets} WHERE {key}=?", (*rec.values(), lid))
        return row["lead_id"]
    if key != "lead_id" or not rec.get("lead_id"):
        rec["lead_id"] = next_id(c)
    rec["created"] = TODAY
    c.execute(f"INSERT INTO businesses({', '.join(rec)}) VALUES({', '.join('?' * len(rec))})", tuple(rec.values()))
    return rec["lead_id"]


def add_evidence(c, lead_id, kind, url, excerpt="", checked=TODAY):
    if url or excerpt:
        c.execute("INSERT OR IGNORE INTO evidence(lead_id, kind, url, excerpt, checked) VALUES(?,?,?,?,?)",
                  (lead_id, kind, url or "", (excerpt or "")[:500], checked))


# ---------------------------------------------------------------- qualification
WEAK_SECOND = re.compile(r"hamuch\.com/[^/]+/near/|/search\?|google\.[a-z.]+/search", re.I)  # radius/search pages prove nothing

def has_website_checks(queries: str) -> bool:
    return len({q.strip().casefold() for q in queries.split(";") if q.strip()}) >= 2


def evaluate(r: dict) -> tuple[str, str, str]:
    """Deterministic rule engine -> (status, reason_code, outstanding requirement)."""
    g = lambda k: (r.get(k) or "")
    if g("duplicate_of"):
        return "EXCLUDED", "DUPLICATE", ""
    if r.get("closed"):
        return "EXCLUDED", "PERMANENTLY_CLOSED", ""
    if r.get("chain"):
        return "EXCLUDED", "OUT_OF_SCOPE", "franchise/national"
    if g("reason_code") == "OUT_OF_SCOPE" and g("status") == "EXCLUDED":
        return "EXCLUDED", "OUT_OF_SCOPE", g("outstanding")
    ws = g("website_status") or "UNCHECKED"
    if ws == "WEBSITE_FOUND":
        return "EXCLUDED", "WEBSITE_FOUND", ""
    if not all(g(field).strip() for field in ("name", "trade", "town")):
        return "QUEUE", "OUT_OF_SCOPE", "confirm business identity, trade and location"
    if not g("phone_norm"):
        return "QUEUE", "PHONE_MISSING", "public business phone"
    if g("phone_problem"):
        return "QUEUE", "PHONE_MISSING", f"phone {g('phone_problem')}"
    if not g("phone_source_url").startswith(("http://", "https://")) or not domain(g("phone_source_url")):
        return "QUEUE", "PHONE_SOURCE_MISSING", "exact phone source URL"
    s2 = g("second_source_url")
    phone_domain = domain(g("phone_source_url"))
    second_domain = domain(s2)
    same_source = (phone_domain == second_domain or phone_domain.endswith("." + second_domain)
                   or second_domain.endswith("." + phone_domain))
    if not s2.startswith(("http://", "https://")) or not second_domain or same_source or WEAK_SECOND.search(s2):
        return "QUEUE", "SECOND_SOURCE_MISSING", "independent 2nd source URL"
    if ws == "WEBSITE_CHECK_BLOCKED":
        return "QUEUE", "SOURCE_BLOCKED", "re-run website check"
    if ws != "NO_WEBSITE_FOUND":
        return "QUEUE", "WEBSITE_INCONCLUSIVE", "website check"
    if not (has_website_checks(g("website_queries")) and g("website_evidence") and g("website_checked")):
        return "QUEUE", "WEBSITE_INCONCLUSIVE", "document website checks"
    return "QUALIFIED", "QUALIFIED", ""


def reevaluate(c, where="1=1"):
    for r in c.execute(f"SELECT * FROM businesses WHERE {where}").fetchall():
        d = dict(r)
        if d["status"] == "CANDIDATE" and d["website_status"] in ("UNCHECKED", None) and not d["duplicate_of"]:
            continue  # untouched discovery candidate
        st, rc, out = evaluate(d)
        dv = d["website_checked"] if st == "QUALIFIED" else d["date_verified"]
        c.execute("UPDATE businesses SET status=?, reason_code=?, outstanding=?, date_verified=? WHERE lead_id=?",
                  (st, rc, out, dv, d["lead_id"]))


def dedupe(c):
    """Mark duplicates: same phone + similar name, or same name + district. Keeps earliest/best record."""
    rank = {"QUALIFIED": 0, "QUEUE": 1, "CANDIDATE": 2, "EXCLUDED": 3}
    rows = [dict(r) for r in c.execute("SELECT lead_id,name,norm_name,phone_norm,district,status,origin,website_status FROM "
                                       "businesses WHERE duplicate_of IS NULL")]
    rows.sort(key=lambda r: (r["website_status"] != "WEBSITE_FOUND", rank.get(r["status"], 9), r["lead_id"]))
    # website-found records sort first so a rediscovered website owner is excluded, never re-qualified
    seen_phone, seen_name, shared = {}, {}, []
    for r in rows:
        dup = None
        p, nk = r["phone_norm"], (r["norm_name"], r["district"])
        if p and p in seen_phone:
            o = seen_phone[p]
            if similar(o["norm_name"], r["norm_name"]):
                dup = o
            else:
                shared.append((p, o["lead_id"], r["lead_id"]))
        if not dup and r["norm_name"] and nk in seen_name:
            dup = seen_name[nk]
        if dup:
            c.execute("UPDATE businesses SET duplicate_of=? WHERE lead_id=?", (dup["lead_id"], r["lead_id"]))
            if dup["website_status"] == "WEBSITE_FOUND" and r["website_status"] != "WEBSITE_FOUND":
                c.execute("UPDATE businesses SET notes=COALESCE(notes,'')||' | Same business previously excluded for website ("
                          "'||?||')' WHERE lead_id=?", (dup["lead_id"], r["lead_id"]))
            continue
        if p:
            seen_phone.setdefault(p, r)
        if r["norm_name"]:
            seen_name.setdefault(nk, r)
    return shared


def similar(a: str, b: str) -> bool:
    a, b = set((a or "").split()), set((b or "").split())
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.5


# ---------------------------------------------------------------- import of prior workbooks
def _sheet(wb, name, header_row=1):
    ws = wb[name]
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(h).strip() if h is not None else "" for h in rows[header_row - 1]]
    return [dict(zip(hdr, r)) for r in rows[header_row:] if any(v not in (None, "") for v in r)]


def _urls(text) -> list[str]:
    return re.findall(r"https?://[^\s,;)]+", str(text or ""))


def _pick_second(phone_src: str, *cands) -> str:
    for u in cands:
        for x in (_urls(u) or []):
            if domain(x) and domain(x) != domain(phone_src):
                return x
    return ""


def cmd_import(a):
    import openpyxl
    c = connect()
    od = Path.home() / "OneDrive"
    dl = Path.home() / "Downloads"
    n = {}
    # 1. latest master (139) with sources
    f = od / "Leaflume_500_New_No_Website_Leads_Interim.xlsx"
    if f.exists():
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        src = {r["Lead ID"]: r for r in _sheet(wb, "Sources and Screening")}
        for r in _sheet(wb, "Lead Contacts"):
            s = src.get(r["Lead ID"], {})
            ps = s.get("Phone source URL") or ""
            second = _pick_second(ps, s.get("Corroborating source URL"), s.get("Name and location source URL"))
            lid = upsert(c, dict(lead_id=r["Lead ID"], name=r["Business name"], trade=r["Trade"], town=r["Town"],
                                 postcode=r["Postcode"], phone_raw=r["Phone"], phone_source_url=ps, email=r["Email"],
                                 email_source_url=s.get("Email source URL"), second_source_url=second,
                                 contact_name=None if r["Public contact"] == "Business enquiries" else r["Public contact"],
                                 contact_source_url=s.get("Public contact source URL"),
                                 borough=r["Borough or county"] if r.get("Borough or county") else None,
                                 geo_priority=r["Geographical priority"], rating=r["Lead rating out of 5"],
                                 website_status="NO_WEBSITE_FOUND" if "No standalone" in str(r["Website check"]) else "UNCHECKED",
                                 website_evidence=f"Prior research: {r['Website check']} (public searches by name+location/contact)",
                                 website_checked=s.get("Website checked"), call_status=r["Call status"],
                                 tps_status=s.get("TPS"), ctps_status=s.get("CTPS"), notes=s.get("Notes"),
                                 date_verified=s.get("Website checked"), origin="interim_139",
                                 origin_ref=f.name, status="QUEUE"))
            for k in ("Phone source URL", "Email source URL", "Name and location source URL", "Corroborating source URL"):
                add_evidence(c, lid, k, s.get(k), "prior research", str(s.get("Website checked") or ""))
            if str(s.get("Internal do-not-call", "")).upper() not in ("", "PENDING", "NONE", "NO"):
                c.execute("INSERT OR IGNORE INTO dnc VALUES(?,?,?,?,?)", (norm_phone(r["Phone"])[0], r["Business name"],
                          str(s.get("Internal do-not-call")), TODAY, f.name))
        n["interim_139"] = len(src)
        for r in _sheet(wb, "Progress"):
            if r.get("Item") == "Attribution":
                c.execute("INSERT OR REPLACE INTO kv VALUES('prior_attribution', ?)", (str(r.get("Notes")),))
    # 2. earlier website-free batch 2
    f = od / "Leaflume_UK_verified_leads_batch_2 (1).xlsx"
    if f.exists():
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        rows = _sheet(wb, wb.sheetnames[0])
        for r in rows:
            g = lambda frag: next((v for k, v in r.items() if k.lower().startswith(frag)), None)
            ps = g("phone source") or ""
            web = str(g("website (or none)") or "").strip()
            lid = upsert(c, dict(name=g("business name"), trade=g("trade"), contact_name=g("contact name"), email=g("email"),
                                 email_source_url=g("email source"), phone_raw=g("phone"), phone_source_url=ps,
                                 town=g("town"), region=g("region"), company_type=g("company type"),
                                 rating=g("priority"), activity=g("active check"), date_verified=g("date checked"),
                                 second_source_url=_pick_second(ps, g("website notes"), g("active check")),
                                 website_status="NO_WEBSITE_FOUND" if web.lower() in ("none", "") else "WEBSITE_FOUND",
                                 website_url=None if web.lower() in ("none", "") else web,
                                 website_evidence=f"Prior research: {g('website notes')}", website_checked=g("date checked"),
                                 origin="batch_2", origin_ref=f"{f.name}:{g('business name')}", status="QUEUE"),
                         key="origin_ref")
            add_evidence(c, lid, "Phone source URL", ps, "prior research batch 2")
        n["batch_2"] = len(rows)
    # 3. London research workbook
    f = dl / "Leaflume_London_Lead_Research.xlsx"
    if f.exists():
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        rows = _sheet(wb, "Prospects")
        for r in rows:
            ps = r.get("Contact source URL") or ""
            lid = upsert(c, dict(name=r["Business"], trade=r["Trade"], town=r["Area"], postcode=_pc_from(r["Area"]),
                                 phone_raw=r["Public phone"], email=r["Public email"], email_source_url=ps,
                                 phone_source_url=ps, second_source_url=_pick_second(ps, r.get("Companies House URL"), r.get("Other evidence URL")),
                                 website_status="NO_WEBSITE_FOUND" if "No standalone" in str(r["Website evidence"]) else "UNCHECKED",
                                 website_evidence=f"Prior research: {r['Website evidence']}", website_checked=r["Checked on"],
                                 notes=r["Qualification notes"], call_status=r["Outreach status"], date_verified=r["Checked on"],
                                 company_type="Limited company" if r.get("Company number") else None,
                                 origin="london_research", origin_ref=f"{f.name}:P:{r['Business']}", status="QUEUE"),
                         key="origin_ref")
            add_evidence(c, lid, "Contact source URL", ps, "prior research London")
        n["london_prospects"] = len(rows)
        rows = _sheet(wb, "Excluded")
        for r in rows:
            upsert(c, dict(name=r["Business"], town=r["Area"], postcode=_pc_from(r["Area"]), phone_raw=r["Public phone"],
                           email=r["Public email"], website_status="WEBSITE_FOUND" if "ebsite" in str(r["Exclusion reason"]) else "UNCHECKED",
                           website_url=r["Website URL"], website_evidence=str(r["Exclusion reason"]),
                           phone_source_url=r["Contact source URL"], status="EXCLUDED", reason_code="WEBSITE_FOUND"
                           if "ebsite" in str(r["Exclusion reason"]) else "OUT_OF_SCOPE", notes=r["Exclusion reason"],
                           origin="london_excluded", origin_ref=f"{f.name}:X:{r['Business']}"), key="origin_ref")
        n["london_excluded"] = len(rows)
        rows = _sheet(wb, "Research queue")
        for r in rows:
            upsert(c, dict(name=r["Business"], town=r["Area"], postcode=_pc_from(r["Area"]), phone_raw=r["Public phone"],
                           email=r["Public email"], website_evidence=r["Website evidence"], notes=r["Next action"],
                           profile_url=r["Source URL"], trade="General building and construction",
                           origin="london_queue", origin_ref=f"{f.name}:Q:{r['Business']}", status="QUEUE"), key="origin_ref")
        n["london_queue"] = len(rows)
    # 4. original 500 list: all have websites -> excluded, kept for dedup
    f = od / "Leaflume_500_Lead_Contact_List.xlsx"
    if f.exists():
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        src = {r["Lead ID"]: r for r in _sheet(wb, "Source URLs", 4)}
        rows = _sheet(wb, "Lead Contacts", 4)
        for r in rows:
            s = src.get(r["Lead ID"], {})
            upsert(c, dict(lead_id=r["Lead ID"], name=r["Business"], trade=r["Trade"], town=r["Based in"],
                           borough=r["Borough or county"], postcode=r["Postcode"], phone_raw=r["Business phone"],
                           email=r["Business email"], contact_name=r["Public contact"], phone_source_url=s.get("Phone source URL"),
                           website_status="WEBSITE_FOUND", website_url=s.get("Website"),
                           website_evidence="Original 500 list: business website listed", status="EXCLUDED",
                           reason_code="WEBSITE_FOUND", origin="original_500", origin_ref=f.name,
                           tps_status=r["TPS"], ctps_status=r["CTPS"]))
            if str(r.get("Internal do-not-call", "")).upper() not in ("", "PENDING", "NONE", "NO"):
                c.execute("INSERT OR IGNORE INTO dnc VALUES(?,?,?,?,?)", (norm_phone(r["Business phone"])[0], r["Business"],
                          str(r.get("Internal do-not-call")), TODAY, f.name))
        n["original_500"] = len(rows)
    # Overture ids from prior URLs -> prevent rediscovery
    for r in c.execute("SELECT lead_id, phone_source_url FROM businesses WHERE overture_id IS NULL").fetchall():
        m = re.search(r"feature=places\.place\.([0-9a-f-]{36})", r["phone_source_url"] or "")
        if m and not c.execute("SELECT 1 FROM businesses WHERE overture_id=?", (m.group(1),)).fetchone():
            c.execute("UPDATE businesses SET overture_id=? WHERE lead_id=?", (m.group(1), r["lead_id"]))
    seed_sources(c)
    shared = dedupe(c)
    reevaluate(c, "status!='CANDIDATE'")
    c.commit()
    print("imported", n, "| shared-number pairs (kept distinct):", len(shared))
    status(c)


def _pc_from(text) -> str:
    m = re.search(r"\b([A-Z]{1,2}\d[A-Z\d]?)\b", str(text or "").upper())
    return m.group(1) if m else ""


def seed_sources(c):
    rows = [
        ("Overture Maps Places", "https://docs.overturemaps.org/", "WORKING",
         "Open data: CDLA-Permissive-2.0 / ODbL / Apache per source; attribution required", "Bulk via DuckDB from public S3"),
        ("Web search (Claude WebSearch tool)", "", "WORKING", "Normal search use", "Website checks and corroboration"),
        ("Companies House web pages", "https://find-and-update.company-information.service.gov.uk/", "WORKING",
         "Open Government Licence; cite as corroboration", "No phone numbers"),
        ("Yell.com", "https://www.yell.com", "RESTRICTED", "ToS prohibit automated extraction", "Cite only when found via search"),
        ("Checkatrade", "https://www.checkatrade.com", "RESTRICTED", "ToS prohibit scraping", "Cite only when found via search"),
        ("MyBuilder", "https://www.mybuilder.com", "RESTRICTED", "ToS prohibit scraping", "Cite only when found via search"),
        ("TrustATrader", "https://www.trustatrader.com", "RESTRICTED", "ToS prohibit scraping", "Cite only when found via search"),
        ("Google Maps / Business Profiles", "https://maps.google.com", "RESTRICTED", "No scraping; Places API paid", "Not used"),
        ("OpenStreetMap Overpass", "https://overpass-api.de", "WORKING", "ODbL, attribution; low trade coverage",
         "Richmond test: 78 trade POIs, 6 phone-without-website"),
    ]
    for r in rows:
        c.execute("INSERT OR IGNORE INTO sources VALUES(?,?,?,?,?,?)", (*r, TODAY))


# ---------------------------------------------------------------- discovery from Overture
def cmd_discover(a):
    import duckdb
    c = connect()
    pr = a.priority
    q = duckdb.connect()
    rows = q.execute(f"SELECT * FROM read_parquet('{OVERTURE.as_posix()}') WHERE len(phones) > 0 AND basic_category IN "
                     "('home_service','building_or_construction_service')")
    from collections import namedtuple
    R = namedtuple("R", [d[0] for d in rows.description])
    rows = [R(*x) for x in rows.fetchall()]
    known = {r[0] for r in c.execute("SELECT overture_id FROM businesses WHERE overture_id IS NOT NULL")}
    phones = {r[0] for r in c.execute("SELECT phone_norm FROM businesses WHERE phone_norm IS NOT NULL")}
    stats = dict(scanned=len(rows), not_trade=0, has_website=0, chain=0, closed=0, other_priority=0, known=0,
                 dup_phone=0, bad_phone=0, low_conf=0, added=0)
    for r in rows:
        tax = str(r.tax or "")
        if tax in TRADE_TAX:
            cats = tax
        elif tax in GENERIC_TAX and trade_of(r.name or ""):
            cats = ""
        else:
            stats["not_trade"] += 1
            continue
        district = outward(r.postcode)
        p, region = geo(district)
        if pr and p != pr:
            stats["other_priority"] += 1
            continue
        if r.id in known:
            stats["known"] += 1
            continue
        webs = [w for w in (list(r.websites) if r.websites is not None else []) if w]
        if any(not is_third_party(w) for w in webs):
            stats["has_website"] += 1
            continue
        if r.brand:
            stats["chain"] += 1
            continue
        if r.operating_status and r.operating_status != "open":
            stats["closed"] += 1
            continue
        if (r.confidence or 0) < a.min_conf:
            stats["low_conf"] += 1
            continue
        pn, prob = norm_phone(r.phones[0])
        if prob:
            stats["bad_phone"] += 1
            continue
        if pn in phones:
            stats["dup_phone"] += 1
            continue
        trade = trade_of((r.name or "") + " " + cats) if tax in GENERIC_TAX or tax in ("contractor", "building_or_construction_service", "building_contractor") else trade_of(cats)
        if not trade:
            stats["not_trade"] += 1
            continue
        emails = [e for e in (list(r.emails) if r.emails is not None else []) if EMAIL_RE.match(e or "")]
        socials = [s for s in (list(r.socials) if r.socials is not None else [])] + webs
        url = (f"https://explore.overturemaps.org/?mode=inspect&feature=places.place.{r.id}"
               f"#18/{r.lat:.6f}/{r.lon:.6f}")
        upsert(c, dict(name=r.name, trade=trade, town=(r.locality or "").title(), postcode=r.postcode,
                       county=region if p == 4 else (r.region or ""), phone_raw=r.phones[0], phone_source_url=url,
                       email=emails[0] if emails else None, email_source_url=url if emails else None,
                       profile_url=socials[0] if socials else None, overture_id=r.id, status="CANDIDATE",
                       website_status="UNCHECKED", origin="overture", origin_ref=f"Overture {OVERTURE_RELEASE}",
                       notes=f"Overture category {r.basic_category or r.tax}; conf {r.confidence:.2f}; datasets {','.join(r.datasets)}"))
        phones.add(pn)
        stats["added"] += 1
    coverage_source = f"Overture {OVERTURE_RELEASE}"
    if a.min_conf != 0.5:
        coverage_source += f" (confidence >= {a.min_conf:g})"
    c.execute("INSERT INTO coverage VALUES(?,?,?,?,?,?) "
              "ON CONFLICT(area,trade,source) DO UPDATE SET checked=excluded.checked, "
              "candidates=coverage.candidates+excluded.candidates, notes=excluded.notes",
              (f"P{pr or 'all'}", "all target trades", coverage_source, TODAY, stats["added"], json.dumps(stats)))
    c.commit()
    print(json.dumps(stats))


# ---------------------------------------------------------------- deterministic website pre-check
def _fetch(url, timeout=8):
    import requests
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "Mozilla/5.0 (Leaflume research; website check)"},
                         allow_redirects=True)
        return r.status_code, r.url, r.text[:200000]
    except Exception as e:
        return 0, url, str(e)[:200]


def _resolves(d):
    try:
        socket.setdefaulttimeout(4)
        socket.gethostbyname(d)
        return True
    except Exception:
        return False


PARKED = re.compile(r"domain (is )?for sale|parked|buy this domain|this domain may be for sale|godaddy|sedo|"
                    r"hugedomains|coming soon|under construction|account suspended|default web page|index of /", re.I)


def precheck_one(r: dict) -> dict | None:
    """Cheap website discovery: custom email domain; name-slug domains. Returns update dict or None."""
    tail = (r["phone_norm"] or "")[-6:]
    nn = r["norm_name"] or ""
    words = [w for w in nn.split() if len(w) > 2]
    tries = []
    em = (r.get("email") or "").lower()
    if "@" in em:
        d = em.split("@", 1)[1]
        if d not in FREEMAIL and not any(d.endswith(x) for x in FREEMAIL):
            tries.append(("email domain", d))
    dm = re.search(r"([a-z0-9-]+\.(?:co\.uk|com|uk|london|net|org|org\.uk|biz))", (r["name"] or "").lower())
    if dm:
        tries.insert(0, ("name is a domain", dm.group(1)))
    slug = re.sub(r"[^a-z0-9]", "", nn)
    full = re.sub(r"[^a-z0-9]", "", (r["name"] or "").lower())
    for s in {slug, full}:
        if len(s) >= 6:
            for tld in (".co.uk", ".com", ".uk"):
                tries.append(("name domain", s + tld))
    for how, d in tries:
        if not _resolves(d):
            continue
        for scheme in ("https://", "http://"):
            code, final, html = _fetch(scheme + d)
            if code and code < 400:
                text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).lower()
                digits = re.sub(r"\D", "", html)
                match_phone = tail and tail in digits
                match_name = words and sum(w in text for w in words) >= max(1, len(words) - 1)
                if is_third_party(final):
                    break
                if PARKED.search(text[:3000]) and not match_phone:
                    break
                if how in ("email domain", "name is a domain") or match_phone or match_name:
                    return dict(website_status="WEBSITE_FOUND", website_url=final,
                                website_evidence=f"Deterministic pre-check: {how} {d} serves a site"
                                                 f"{' with matching phone' if match_phone else ''}"
                                                 f"{' with matching name' if match_name else ''}",
                                website_checked=TODAY)
                break
    return None


def cmd_precheck(a):
    c = connect()
    rows = [dict(r) for r in c.execute(
        "SELECT * FROM businesses WHERE status='CANDIDATE' AND website_status='UNCHECKED' AND (batch_id IS NULL OR batch_id='') "
        "AND (website_evidence IS NULL OR website_evidence NOT LIKE 'precheck clear%') ORDER BY geo_priority, lead_id LIMIT ?", (a.limit,))]
    found = 0
    with ThreadPoolExecutor(16) as ex:
        for i, (r, res) in enumerate(zip(rows, ex.map(precheck_one, rows))):
            if res:
                found += 1
                upsert(c, dict(lead_id=r["lead_id"], **res))
                add_evidence(c, r["lead_id"], "website", res["website_url"], res["website_evidence"])
                c.execute("UPDATE businesses SET status='EXCLUDED', reason_code='WEBSITE_FOUND' WHERE lead_id=?", (r["lead_id"],))
                c.commit()
            else:
                c.execute("UPDATE businesses SET website_evidence='precheck clear " + TODAY + " (email/name domains)' WHERE lead_id=?",
                          (r["lead_id"],))
            c.commit()
    c.commit()
    print(f"prechecked {len(rows)}; website found {found}")



# ---------------------------------------------------------------- Companies House corroboration (OGL, 1 req/s)
CH = "https://find-and-update.company-information.service.gov.uk"
CH_RX = re.compile(r'<a class="govuk-link"[^>]*href="(/company/\w+)"[^>]*>(.*?)</a>.*?<p class="meta crumbtrail">(.*?)</p>\s*<p>(.*?)</p>', re.S)


def ch_search(name: str) -> list[dict]:
    import html, time, requests
    time.sleep(1.0)
    try:
        r = requests.get(CH + "/search/companies", params={"q": name}, timeout=20,
                         headers={"User-Agent": "Mozilla/5.0 (Leaflume research; low rate)"})
    except Exception:
        return []
    if r.status_code != 200:
        return []
    out = []
    for m in CH_RX.finditer(r.text):
        meta = re.sub(r"\s+", " ", re.sub("<[^>]+>", "", m.group(3))).strip()
        addr = html.unescape(m.group(4)).strip()
        pcm = re.search(r"([A-Z]{1,2}\d[A-Z\d]?) ?\d[A-Z]{2}$", addr.upper())
        out.append(dict(url=CH + m.group(1), name=html.unescape(re.sub("<[^>]+>", "", m.group(2))).strip(), meta=meta,
                        address=addr, district=pcm.group(1) if pcm else "",
                        active=not re.search(r"Dissolved|Liquidation|Receivership|Administration", meta)))
    return out


def ch_match(r: dict, results: list[dict]) -> dict | None:
    nn = r["norm_name"]
    is_ltd = bool(re.search(r"(ltd|limited)", (r["name"] or "").lower()))
    for x in results:
        if norm_name(x["name"]) != nn or not x["active"] or not x["district"]:
            continue
        same_area = area_of(x["district"]) == area_of(r["district"] or "")
        if x["district"] == r["district"] or (is_ltd and same_area):
            return x
    return None


def cmd_corroborate(a):
    c = connect()
    rows = [dict(r) for r in c.execute(
        "SELECT * FROM businesses WHERE (status='CANDIDATE' OR (status='QUEUE' AND reason_code='SECOND_SOURCE_MISSING')) "
        "AND COALESCE(second_source_url,'')='' AND COALESCE(district,'')!='' AND (batch_id IS NULL OR batch_id='') "
        "AND lead_id NOT IN (SELECT lead_id FROM searches WHERE source='companies house') "
        "AND (? = 0 OR geo_priority = ?) ORDER BY geo_priority, lead_id LIMIT ?", (a.priority, a.priority, a.limit))]
    hit = 0
    for i, r in enumerate(rows):
        m = ch_match(r, ch_search(r["name"]))
        c.execute("INSERT OR IGNORE INTO searches(lead_id, query, source, checked, outcome) VALUES(?,?,?,?,?)",
                  (r["lead_id"], r["name"], "companies house", TODAY, m["url"] if m else "no match"))
        if m:
            hit += 1
            c.execute("UPDATE businesses SET second_source_url=?, company_type=COALESCE(company_type,'Limited company') "
                      "WHERE lead_id=?", (m["url"], r["lead_id"]))
            add_evidence(c, r["lead_id"], "second source", m["url"], f"Companies House: {m['name']}, {m['meta']}, {m['address']}")
        c.commit()
    reevaluate(c, "status='QUEUE'")
    c.commit()
    print(f"companies house: checked {len(rows)}, corroborated {hit}")


# ---------------------------------------------------------------- batches for the website-check agent
def cmd_batch(a):
    c = connect()
    STG.mkdir(exist_ok=True)
    assigned = c.execute("SELECT count(*) FROM businesses WHERE batch_id IS NOT NULL AND batch_id!=''").fetchone()[0]
    remaining = TARGET - counts(c)["qualified"] - assigned
    files = []
    for i in range(a.count):
        if remaining <= 0:
            break
        rows = c.execute(
            "SELECT lead_id,name,trade,town,postcode,phone_norm,email,profile_url,status,outstanding AS need, "
            "CASE WHEN COALESCE(second_source_url,'')!='' THEN second_source_url END AS id_confirmed_by FROM businesses "
            "WHERE (?=0 OR geo_priority=?) AND ((status='CANDIDATE' AND website_status='UNCHECKED' AND (batch_id IS NULL OR batch_id='')) "
            "OR (status='QUEUE' AND outstanding IN ('independent 2nd source URL','website check','re-run website check',"
            "'exact phone source URL','document website checks') AND (batch_id IS NULL OR batch_id='') "
            "AND COALESCE(website_queries,'')='')) "
            "ORDER BY geo_priority, COALESCE(second_source_url,'')='', "
            "NOT (COALESCE(notes,'') LIKE '%Microsoft%' OR COALESCE(notes,'') LIKE '%meta%' OR COALESCE(notes,'') LIKE '%Foursquare%'), "
            "CAST(substr(notes, instr(notes,'conf ')+5, 4) AS REAL) DESC, CASE status WHEN 'QUEUE' THEN 0 ELSE 1 END, lead_id LIMIT ?",
            (a.priority, a.priority, min(a.n, remaining))).fetchall()
        if not rows:
            break
        bid = f"B{dt.datetime.now():%Y%m%d%H%M%S}{i:02d}"
        items = [{k: r[k] for k in ("lead_id", "name", "trade", "town", "postcode", "phone_norm", "email", "profile_url", "need", "id_confirmed_by") if r[k]}
                 for r in rows]
        p = STG / f"{bid}_in.json"
        p.write_text(json.dumps(items, separators=(",", ":")), encoding="utf-8")
        c.executemany("UPDATE businesses SET batch_id=? WHERE lead_id=?", [(bid, r["lead_id"]) for r in rows])
        files.append(str(p))
        remaining -= len(rows)
    c.commit()
    print("\n".join(files) or "no candidates left at this priority - run discover for the next stage")


def cmd_apply(a):
    c = connect()
    done = STG / "applied"
    done.mkdir(parents=True, exist_ok=True)
    n = 0
    processed = []
    for f in sorted(STG.glob("*_out.jsonl")):
        bid = f.name.split("_")[0]
        if a.batch and bid not in a.batch:
            continue
        for index, line in enumerate(f.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"{f.name}:{index} invalid staging JSON") from e
            lid = o.get("lead_id")
            row = c.execute("SELECT * FROM businesses WHERE lead_id=?", (lid,)).fetchone()
            if not row:
                continue
            ws = o.get("website_status", "WEBSITE_CHECK_INCONCLUSIVE")
            if ws not in ("NO_WEBSITE_FOUND", "WEBSITE_FOUND", "WEBSITE_CHECK_INCONCLUSIVE", "WEBSITE_CHECK_BLOCKED"):
                ws = "WEBSITE_CHECK_INCONCLUSIVE"
            raw_queries = o.get("queries") or []
            if isinstance(raw_queries, str):
                raw_queries = raw_queries.split(";")
            queries = [q.strip() for q in raw_queries if isinstance(q, str) and q.strip()]
            if ws == "NO_WEBSITE_FOUND" and not has_website_checks("; ".join(queries)):
                ws = "WEBSITE_CHECK_INCONCLUSIVE"
            wurl = o.get("website_url") or ""
            if ws == "WEBSITE_FOUND" and wurl and is_third_party(wurl):
                ws = "WEBSITE_CHECK_INCONCLUSIVE"  # agent cited a profile, not a site: needs review
            old_map_query = "https://explore.overturemaps.org/?layers=place&feature="
            new_map_query = "https://explore.overturemaps.org/?mode=inspect&feature="
            s2 = (o.get("second_source_url") or "").replace(old_map_query, new_map_query, 1)
            ps = (o.get("phone_source_url") or "").replace(old_map_query, new_map_query, 1)
            if s2 and domain(s2) == domain(ps or row["phone_source_url"]):
                s2 = ""
            previous_notes = row["notes"] or ""
            new_notes = o.get("notes")
            notes = " | ".join(filter(None, (previous_notes, new_notes))) if new_notes and new_notes not in previous_notes else None
            upd = dict(lead_id=lid, website_status=ws, website_url=wurl, website_checked=TODAY,
                       website_evidence=(o.get("evidence") or "")[:600], website_queries="; ".join(queries)[:600],
                       second_source_url=s2, notes=notes,
                       profile_url=o.get("profile_url") or None, reviews=o.get("reviews") or None)
            if ps.startswith(("https://", "http://")) and domain(ps):
                add_evidence(c, lid, "Phone source URL", row["phone_source_url"], "previous phone source")
                upd["phone_source_url"] = ps
                add_evidence(c, lid, "Phone source URL", ps, o.get("phone_source_note") or "page shows listed number")
            upsert(c, upd)
            c.execute("UPDATE businesses SET batch_id=NULL, closed=?, chain=?, status=CASE WHEN status='CANDIDATE' THEN 'QUEUE' ELSE status END "
                      "WHERE lead_id=?", (1 if o.get("closed") else row["closed"], 1 if o.get("chain") else row["chain"], lid))
            if o.get("wrong_trade"):
                c.execute("UPDATE businesses SET status='EXCLUDED', reason_code='OUT_OF_SCOPE', outstanding='wrong trade' WHERE lead_id=?", (lid,))
            for q in queries:
                c.execute("INSERT OR IGNORE INTO searches(lead_id, query, source, checked, outcome) VALUES(?,?,?,?,?)",
                          (lid, q, "web search", TODAY, ws))
            add_evidence(c, lid, "website", wurl, o.get("evidence"))
            add_evidence(c, lid, "second source", s2, o.get("second_source_note"))
            n += 1
        c.execute("UPDATE businesses SET batch_id=NULL WHERE batch_id=?", (bid,))
        processed.append((f, STG / f"{bid}_in.json"))
    dedupe(c)
    reevaluate(c, "status!='CANDIDATE' OR duplicate_of IS NOT NULL")
    c.commit()
    for f, inf in processed:
        shutil.move(str(f), done / f.name)
        if inf.exists():
            shutil.move(str(inf), done / inf.name)
    print(f"applied {n} results")
    status(c)


def cmd_release(a):
    c = connect()
    for f in STG.glob("*_in.json"):
        bid = f.name.split("_")[0]
        if not (STG / f"{bid}_out.jsonl").exists():
            c.execute("UPDATE businesses SET batch_id=NULL WHERE batch_id=?", (bid,))
            f.unlink()
    c.commit()
    print("released unfinished batches")


# ---------------------------------------------------------------- status / state
def counts(c) -> dict:
    g = lambda q, *p: c.execute(q, p).fetchone()[0]
    baseline = c.execute("SELECT v FROM kv WHERE k='handover_qualified'").fetchone()
    priority = c.execute("SELECT v FROM kv WHERE k='current_priority'").fetchone()
    if baseline:
        retained = g("SELECT count(*) FROM businesses WHERE status='QUALIFIED' "
                     "AND lead_id IN (SELECT value FROM json_each(?))", baseline[0])
    else:
        retained = g("SELECT count(*) FROM businesses WHERE status='QUALIFIED' AND origin!='overture'")
    qualified = g("SELECT count(*) FROM businesses WHERE status='QUALIFIED'")
    return dict(
        qualified=qualified,
        existing_retained=retained,
        new_qualified=qualified - retained,
        queue=g("SELECT count(*) FROM businesses WHERE status='QUEUE'"),
        candidates=g("SELECT count(*) FROM businesses WHERE status='CANDIDATE'"),
        excluded_website=g("SELECT count(*) FROM businesses WHERE status='EXCLUDED' AND reason_code='WEBSITE_FOUND'"),
        excluded_other=g("SELECT count(*) FROM businesses WHERE status='EXCLUDED' AND reason_code!='WEBSITE_FOUND'"),
        discovered=g("SELECT count(*) FROM businesses WHERE origin='overture'"),
        checked_by_agent=g("SELECT count(DISTINCT lead_id) FROM searches"),
        stage=int(priority[0]) if priority else g("SELECT COALESCE(min(geo_priority),0) FROM businesses "
                                                  "WHERE status='CANDIDATE' OR (status='QUEUE' AND origin='overture')"),
        unique_numbers=g("SELECT count(DISTINCT phone_norm) FROM businesses WHERE status='QUALIFIED' AND phone_norm NOT IN (SELECT phone_norm FROM dnc)"),
    )


def status(c=None):
    c = c or connect()
    k = counts(c)
    print(f"Qualified: {k['qualified']}/{TARGET} | existing retained {k['existing_retained']} | new {k['new_qualified']} | "
          f"queue {k['queue']} | candidates {k['candidates']} | excl website {k['excluded_website']} | "
          f"excl other {k['excluded_other']} | unique numbers {k['unique_numbers']} | stage P{k['stage']}")
    q = c.execute("SELECT reason_code, count(*) FROM businesses WHERE status='QUEUE' GROUP BY 1").fetchall()
    if q:
        print("queue:", dict((r[0], r[1]) for r in q))
    return k


def write_state(c):
    k = counts(c)
    blk = c.execute("SELECT v FROM kv WHERE k='blocker'").fetchone()
    nxt = c.execute("SELECT v FROM kv WHERE k='next'").fetchone()
    method = c.execute("SELECT v FROM kv WHERE k='research_method'").fetchone()
    recent = c.execute("SELECT v FROM kv WHERE k='recent'").fetchone()
    by_p = c.execute("SELECT geo_priority, status, count(*) FROM businesses WHERE origin='overture' GROUP BY 1,2").fetchall()
    lines = [
        "# STATE (auto-generated by `python leaflume.py export` — do not edit by hand)", "",
        f"Updated: {dt.datetime.now():%Y-%m-%d %H:%M}",
        f"Qualified: {k['qualified']}/{TARGET}  (remaining {max(0, TARGET - k['qualified'])})",
        f"Existing retained: {k['existing_retained']} | New qualifying: {k['new_qualified']}",
        f"Pending verification (queue): {k['queue']} | Unchecked candidates: {k['candidates']}",
        f"Excluded for websites: {k['excluded_website']} | Excluded other: {k['excluded_other']}",
        f"Unique screening numbers: {k['unique_numbers']}",
        f"Current geographic stage: P{k['stage']}",
        f"Research method: {method[0] if method else 'local Overture discovery and public source verification'}",
        f"Recent work: {recent[0] if recent else 'see DECISIONS.md and applied staging batches'}",
        "Overture candidates by priority/status: " + ", ".join(f"P{p}:{s}={n}" for p, s, n in by_p),
        f"Main blocker: {blk[0] if blk else 'none'}",
        f"Next action: {nxt[0] if nxt else 'python leaflume.py batch --count 3 --n 15, run website-check-agent, apply, export'}",
        "", "DB: data/Leaflume_Research.db | Exports: out/ | Agent staging: staging/",
        f"Resume (PowerShell): .\\.venv\\Scripts\\python.exe leaflume.py status; "
        f".\\.venv\\Scripts\\python.exe leaflume.py batch --priority {k['stage'] or 1} --count 3 --n 15",
    ]
    (ROOT / "STATE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- call eligibility
def call_eligibility(r: dict, today: dt.date | None = None) -> tuple[str, str]:
    today = today or dt.date.today()
    if r.get("status") != "QUALIFIED":
        return "BLOCKED", "not a qualified lead"
    if (r.get("dnc_status") or "").upper() == "OBJECTION":
        return "BLOCKED", "internal do-not-call"
    tps, ctps = (r.get("tps_status") or "PENDING").upper(), (r.get("ctps_status") or "PENDING").upper()
    if tps == "PENDING" or ctps == "PENDING":
        return "BLOCKED", "screening pending"
    if tps != "CLEAR" or ctps != "CLEAR":
        return "BLOCKED", f"screening result TPS={tps} CTPS={ctps}"
    try:
        exp = dt.date.fromisoformat(str(r.get("screening_expiry"))[:10])
    except ValueError:
        return "BLOCKED", "screening date unknown"
    if exp < today:
        return "BLOCKED", "screening expired"
    return "ELIGIBLE (subject to other compliance checks)", ""


def sync_dnc(c):
    c.execute("UPDATE businesses SET dnc_status=CASE WHEN phone_norm IN (SELECT phone_norm FROM dnc) THEN 'OBJECTION' "
              "ELSE 'NONE_RECORDED' END")


# ---------------------------------------------------------------- exports
SCREEN_COLS = ["lead_id", "name", "trade", "phone_raw", "phone_norm", "phone_source_url", "email", "email_source_url", "town",
               "borough", "county", "region", "postcode", "geo_priority", "company_type", "contact_name", "second_source_url",
               "website_status", "website_evidence", "website_queries", "profile_url", "reviews", "activity", "date_verified",
               "status", "tps_status", "ctps_status", "dnc_status", "screening_date", "screening_expiry", "screening_provider",
               "screening_batch", "screening_cert", "call_eligibility", "call_status", "followup", "rating", "origin"]
HEAD = {"lead_id": "Lead ID", "name": "Business name", "trade": "Trade", "phone_raw": "Business telephone",
        "phone_norm": "Normalised telephone", "phone_source_url": "Telephone source URL", "email": "Business email (optional)",
        "email_source_url": "Email source URL", "town": "Town", "borough": "Borough", "county": "County", "region": "Region",
        "postcode": "Postcode", "geo_priority": "Geographic priority", "company_type": "Company type",
        "contact_name": "Public contact name", "second_source_url": "Secondary verification source",
        "website_status": "Website status", "website_evidence": "Website verification evidence",
        "website_queries": "Website search queries", "profile_url": "Directory / social profile URL", "reviews": "Reviews (optional)",
        "activity": "Recent activity (optional)", "date_verified": "Date verified", "status": "Verification status",
        "tps_status": "TPS status", "ctps_status": "CTPS status", "dnc_status": "Internal do-not-call",
        "screening_date": "Screening date", "screening_expiry": "Screening expiry", "screening_provider": "Screening provider",
        "screening_batch": "Screening batch ID", "screening_cert": "Screening certificate ref",
        "call_eligibility": "Call eligibility", "call_status": "Call status", "followup": "Follow-up notes",
        "rating": "Lead rating /5", "origin": "Origin", "reason_code": "Reason code", "outstanding": "Outstanding requirement",
        "website_url": "Website URL", "duplicate_of": "Duplicate of", "notes": "Notes", "website_checked": "Website checked"}


def _ws(wb, title, header, rows, text_cols=(), widths=None):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    ws = wb.create_sheet(title)
    ws.append(header)
    for r in rows:
        ws.append(["" if v is None else v for v in r])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2F5D50")
    ws.freeze_panes = "A2"
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions
    for i, h in enumerate(header, 1):
        L = get_column_letter(i)
        ws.column_dimensions[L].width = (widths or {}).get(h, min(45, max(12, len(str(h)) + 2)))
        if h in text_cols:
            for cell in ws[L][1:]:
                cell.number_format = "@"
                cell.value = str(cell.value) if cell.value not in (None, "") else cell.value
    return ws


def screening_rows(c):
    """Qualified leads with valid numbers not under DNC, grouped by number (one-to-many kept)."""
    rows = c.execute("SELECT lead_id, name, phone_raw, phone_norm, phone_source_url FROM businesses WHERE status='QUALIFIED' "
                     "AND phone_norm!='' AND (phone_problem IS NULL OR phone_problem='') "
                     "AND phone_norm NOT IN (SELECT phone_norm FROM dnc) ORDER BY geo_priority, lead_id").fetchall()
    return [dict(r) for r in rows]


def cmd_export(a):
    import openpyxl
    from openpyxl.worksheet.datavalidation import DataValidation
    c = connect()
    sync_dnc(c)
    reevaluate(c, "status!='CANDIDATE'")
    OUT.mkdir(exist_ok=True)
    allrows = [dict(r) for r in c.execute("SELECT * FROM businesses ORDER BY geo_priority, rating DESC, lead_id")]
    for r in allrows:
        r["call_eligibility"] = " - ".join(x for x in call_eligibility(r) if x)
    k = counts(c)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    q = [r for r in allrows if r["status"] == "QUALIFIED"]
    ws = _ws(wb, "Screening Leads", [HEAD[x] for x in SCREEN_COLS], [[r.get(x) for x in SCREEN_COLS] for r in q],
             text_cols=("Business telephone", "Normalised telephone"),
             widths={"Business name": 34, "Telephone source URL": 40, "Website verification evidence": 50})
    dv = DataValidation(type="list", formula1='"PENDING,CLEAR,TPS,CTPS,TPS+CTPS,INVALID,UNKNOWN"', allow_blank=True)
    ws.add_data_validation(dv)
    for col in ("TPS status", "CTPS status"):
        L = openpyxl.utils.get_column_letter(SCREEN_COLS.index({"TPS status": "tps_status", "CTPS status": "ctps_status"}[col]) + 1)
        dv.add(f"{L}2:{L}{max(2, ws.max_row)}")
    qc = ["lead_id", "name", "trade", "town", "postcode", "geo_priority", "phone_norm", "phone_source_url", "second_source_url",
          "website_status", "website_evidence", "reason_code", "outstanding", "origin", "notes"]
    _ws(wb, "Verification Queue", [HEAD.get(x, x) for x in qc],
        [[r.get(x) for x in qc] for r in allrows if r["status"] == "QUEUE"], text_cols=("Normalised telephone",))
    xc = ["lead_id", "name", "trade", "town", "postcode", "phone_norm", "reason_code", "website_url", "website_evidence",
          "duplicate_of", "origin", "notes"]
    _ws(wb, "Excluded Businesses", [HEAD.get(x, x) for x in xc],
        [[r.get(x) for x in xc] for r in allrows if r["status"] == "EXCLUDED"], text_cols=("Normalised telephone",))
    _ws(wb, "Unchecked Candidates", [HEAD.get(x, x) for x in ["lead_id", "name", "trade", "town", "postcode", "geo_priority",
                                                             "phone_norm", "phone_source_url"]],
        [[r.get(x) for x in ["lead_id", "name", "trade", "town", "postcode", "geo_priority", "phone_norm", "phone_source_url"]]
         for r in allrows if r["status"] == "CANDIDATE"], text_cols=("Normalised telephone",))
    blk = c.execute("SELECT v FROM kv WHERE k='blocker'").fetchone()
    other = c.execute("SELECT reason_code, count(*) FROM businesses WHERE status IN ('EXCLUDED','QUEUE') GROUP BY 1").fetchall()
    prog = [("Target", TARGET), ("Current qualifying leads", k["qualified"]), ("Existing qualifying retained", k["existing_retained"]),
            ("New qualifying added", k["new_qualified"]), ("Remaining", max(0, TARGET - k["qualified"])),
            ("Total candidates discovered (Overture)", k["discovered"]), ("Pending verification", k["queue"]),
            ("Unchecked candidates", k["candidates"]), ("Website exclusions", k["excluded_website"]),
            ("Unique screening numbers", k["unique_numbers"]), ("Current geographic stage", f"P{k['stage']}"),
            ("Main research blockers", blk[0] if blk else "none")] + [(f"Count: {r[0]}", r[1]) for r in other] + [
            ("Attribution", "Contains data from Overture Maps Places (release " + OVERTURE_RELEASE + "), incl. OpenStreetMap "
             "contributors (ODbL), Meta, Microsoft and other open sources under their licences."),
            ("Compliance", "Research data only. TPS/CTPS screening pending: no business is cleared to call.")]
    _ws(wb, "Progress", ["Item", "Value"], prog, widths={"Item": 40, "Value": 80})
    cov = c.execute("SELECT * FROM coverage ORDER BY checked").fetchall()
    geo_rows = c.execute("SELECT geo_priority, COALESCE(NULLIF(district,''),'?'), trade, count(*), sum(status='QUALIFIED'), "
                         "sum(status='EXCLUDED' AND reason_code='WEBSITE_FOUND'), sum(status='CANDIDATE') FROM businesses "
                         "GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
    _ws(wb, "Geographical Coverage", ["Priority", "Postcode district", "Trade", "Records", "Qualified", "Website excluded",
                                      "Unchecked", "Source runs (area | trade | source | date | added | stats)"],
        [list(r) + [""] for r in geo_rows] + [["", "", "", "", "", "", "", " | ".join(str(x) for x in r)] for r in cov])
    srows = screening_rows(c)
    nums = list(dict.fromkeys(r["phone_norm"] for r in srows))
    _ws(wb, "Screening Export", ["Telephone"], [[n] for n in nums], text_cols=("Telephone",))
    sh = c.execute("SELECT batch_id, phone_norm, result_raw, tps, ctps, date_screened, expiry, provider, cert_ref, cert_path, "
                   "result_path FROM screening ORDER BY imported").fetchall()
    _ws(wb, "Screening History", ["Batch ID", "Telephone", "Provider result", "TPS", "CTPS", "Date screened", "Expiry",
                                  "Provider", "Certificate ref", "Certificate file", "Result file"], [list(r) for r in sh],
        text_cols=("Telephone",))
    _ws(wb, "Internal Do Not Call", ["Telephone", "Business", "Reason", "Recorded", "Source"],
        [list(r) for r in c.execute("SELECT * FROM dnc")], text_cols=("Telephone",))
    _ws(wb, "Sources", ["Source", "URL", "Status", "Terms", "Notes", "Checked"], [list(r) for r in c.execute("SELECT * FROM sources")])
    name = "Leaflume_Master_1000_Leads.xlsx" if k["qualified"] == TARGET else "Leaflume_Master_Interim.xlsx"
    wb.save(OUT / name)
    export_screening(c, srows, nums)
    write_state(c)
    c.commit()
    print(f"wrote out/{name}")
    status(c)


def export_screening(c, srows, nums):
    """Write the three upload files + private mapping, then validate them against each other."""
    import openpyxl
    mapping_rows = [(r["lead_id"], r["name"], r["phone_raw"], r["phone_norm"]) for r in srows]
    signature = hashlib.sha256(json.dumps(mapping_rows).encode("utf-8")).hexdigest()[:12]
    bid = f"SCR-{TODAY.replace('-', '')}-{signature}"
    (OUT / "Leaflume_TPS_CTPS_Upload.csv").write_text("Telephone\n" + "".join(n + "\n" for n in nums), encoding="utf-8", newline="")
    (OUT / "Leaflume_TPS_CTPS_Upload.txt").write_text("".join(n + "\n" for n in nums), encoding="utf-8", newline="")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Telephone Numbers"
    ws.append(["Telephone"])
    for n in nums:
        ws.append([n])
        ws.cell(ws.max_row, 1).number_format = "@"
    ws.column_dimensions["A"].width = 16
    wb.save(OUT / "Leaflume_TPS_CTPS_Upload.xlsx")
    with open(OUT / "Leaflume_Screening_Mapping.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Screening batch ID", "Lead ID", "Business name", "Original telephone", "Normalised telephone",
                    "Export date", "Upload filename"])
        for r in srows:
            w.writerow([bid, r["lead_id"], r["name"], r["phone_raw"], r["phone_norm"], TODAY, "Leaflume_TPS_CTPS_Upload.csv"])
    problems = validate_screening(c)
    if problems:
        raise ValueError("Screening export validation failed: " + "; ".join(problems))
    c.executemany("INSERT OR IGNORE INTO screening_map VALUES(?,?,?,?,?,?,?)",
                  [(bid, *row, TODAY, "Leaflume_TPS_CTPS_Upload.csv") for row in mapping_rows])
    if OUT == ROOT / "out":
        archive = AUDIT / "uploads" / bid
        archive.mkdir(parents=True, exist_ok=True)
        for filename in ("Leaflume_TPS_CTPS_Upload.csv", "Leaflume_TPS_CTPS_Upload.xlsx",
                         "Leaflume_TPS_CTPS_Upload.txt", "Leaflume_Screening_Mapping.csv"):
            if not (archive / filename).exists():
                shutil.copy2(OUT / filename, archive / filename)
    print(f"screening files: {len(nums)} unique numbers for {len(srows)} leads, batch {bid}; validation: OK")


def validate_screening(c) -> list[str]:
    import openpyxl
    p = []
    raw = (OUT / "Leaflume_TPS_CTPS_Upload.csv").read_bytes().decode("utf-8").splitlines()
    if not raw or raw[0] != "Telephone":
        p.append("CSV header")
    csv_n = raw[1:]
    txt_n = (OUT / "Leaflume_TPS_CTPS_Upload.txt").read_text(encoding="utf-8").splitlines()
    wb = openpyxl.load_workbook(OUT / "Leaflume_TPS_CTPS_Upload.xlsx", read_only=True)
    x_header, *x_rows = wb["Telephone Numbers"].iter_rows(values_only=True)
    wb.close()
    x_n = [r[0] for r in x_rows]
    if x_header != ("Telephone",):
        p.append("XLSX header")
    if not (csv_n == txt_n == x_n):
        p.append("CSV/TXT/XLSX differ")
    if len(set(csv_n)) != len(csv_n):
        p.append("duplicates")
    if any(not re.fullmatch(r"0\d{9,10}", n) for n in csv_n):
        p.append("format/leading zero")
    if any(norm_phone(n)[1] for n in csv_n):
        p.append("invalid number")
    dnc = {r[0] for r in c.execute("SELECT phone_norm FROM dnc")}
    if dnc & set(csv_n):
        p.append("DNC number exported")
    q = {r[0]: r[1] for r in c.execute("SELECT phone_norm, phone_source_url FROM businesses WHERE status='QUALIFIED'")}
    if any(n not in q or not (q[n] or "").startswith("http") for n in csv_n):
        p.append("number without qualified lead/source")
    with (OUT / "Leaflume_Screening_Mapping.csv").open(encoding="utf-8", newline="") as mapping:
        mapped = [(r["Lead ID"], r["Normalised telephone"]) for r in csv.DictReader(mapping)]
    expected = {(r["lead_id"], r["phone_norm"]) for r in screening_rows(c)}
    if set(mapped) != expected or len(mapped) != len(expected) or {n for _, n in mapped} != set(csv_n):
        p.append("mapping does not reconcile")
    return p


# ---------------------------------------------------------------- screening result import
RESULT_MAP = {"OK": ("CLEAR", "CLEAR"), "CLEAN": ("CLEAR", "CLEAR"), "TPS": ("TPS", "CLEAR"), "CTPS": ("CLEAR", "CTPS"),
              "TPS,CTPS": ("TPS", "CTPS"), "TPS+CTPS": ("TPS", "CTPS"), "BOTH": ("TPS", "CTPS")}


def parse_result(v) -> tuple[str, str]:
    s = re.sub(r"\s+", "", str(v or "")).upper()
    if s in RESULT_MAP:
        return RESULT_MAP[s]
    if s in ("DNC",):
        return "DNC", "DNC"
    if s in ("INVALID",):
        return "INVALID", "INVALID"
    return "UNKNOWN", "UNKNOWN"  # EMPTY, blank, unexpected -> fail safe


def cmd_screening_import(a):
    import openpyxl
    c = connect()
    src = Path(a.results)
    rows = []
    if src.suffix.lower() in (".xlsx", ".xls"):
        wb = openpyxl.load_workbook(src, read_only=True, data_only=True)
        rows = [[str(x) if x is not None else "" for x in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
    else:
        rows = list(csv.reader(open(src, encoding="utf-8-sig")))
    hdr = [h.strip().lower() for h in rows[0]]
    tcol = a.phone_col if a.phone_col is not None else next((i for i, h in enumerate(hdr) if "tel" in h or "phone" in h or "number" in h), 0)
    rcol = a.result_col if a.result_col is not None else next((i for i, h in enumerate(hdr) if any(k in h for k in ("result", "status", "tps", "flag"))), None)
    if rcol is None:
        sys.exit(f"cannot find result column in header {rows[0]}; pass --result-col N after checking the real file")
    upload = Path(a.upload_dir) if a.upload_dir else AUDIT / "uploads" / a.batch
    upload_file = upload / f"Leaflume_TPS_CTPS_Upload.{a.upload_format}"
    mapping_file = upload / "Leaflume_Screening_Mapping.csv"
    files = [src, upload_file, mapping_file]
    if a.certificate:
        files.append(Path(a.certificate))
    if any(not f.is_file() for f in files):
        raise ValueError("The result, original upload, private mapping or supplied certificate is missing.")
    with mapping_file.open(encoding="utf-8-sig", newline="") as mapping:
        upload_numbers = {r["Normalised telephone"] for r in csv.DictReader(mapping)}
    seen = {}
    for r in rows[1:]:
        if len(r) <= max(tcol, rcol):
            continue
        pn, _ = norm_phone(r[tcol])
        if not pn:
            continue
        if pn not in upload_numbers:
            raise ValueError("Screening result contains a number outside the original batch.")
        if pn in seen and parse_result(seen[pn]) != parse_result(r[rcol]):
            seen[pn] = "AMBIGUOUS"
        else:
            seen[pn] = r[rcol] if pn not in seen else seen[pn]
    expiry = (dt.date.fromisoformat(a.date) + dt.timedelta(days=SCREEN_VALID_DAYS)).isoformat()
    folder = AUDIT / f"{a.date}_{a.batch}"
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"batch": a.batch, "provider": a.provider, "date_screened": a.date, "imported": TODAY, "files": {}}
    for f in files:
        dest = folder / f.name
        payload = f.read_bytes()
        if dest.exists() and dest.read_bytes() != payload:
            raise ValueError(f"New file differs from archived screening evidence: {f.name}")
        if not dest.exists():
            dest.write_bytes(payload)
        manifest["files"][f.name] = hashlib.sha256(payload).hexdigest()
    n = unk = 0
    for pn, raw in seen.items():
        tps, ctps = parse_result(raw)
        unk += tps == "UNKNOWN"
        c.execute("INSERT OR REPLACE INTO screening(batch_id, phone_norm, result_raw, tps, ctps, date_screened, expiry, provider, "
                  "cert_ref, cert_path, upload_path, result_path, imported) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (a.batch, pn, raw, tps, ctps, a.date, expiry, a.provider, a.cert_ref or "",
                   str(folder / Path(a.certificate).name) if a.certificate else "", str(folder / upload_file.name),
                   str(folder / src.name), TODAY))
        c.execute("UPDATE businesses SET tps_status=?, ctps_status=?, screening_date=?, screening_expiry=?, screening_provider=?, "
                  "screening_batch=?, screening_cert=? WHERE phone_norm=? AND COALESCE(screening_date,'')<=?",
                  (tps, ctps, a.date, expiry, a.provider, a.batch, a.cert_ref or "", pn, a.date))
        n += 1
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    c.commit()
    print(f"imported {n} screening results ({unk} unknown -> blocked) into batch {a.batch}; audit folder {folder}")


def cmd_dnc(a):
    c = connect()
    pn, _ = norm_phone(a.phone)
    c.execute("INSERT OR REPLACE INTO dnc VALUES(?,?,?,?,?)", (pn, a.business or "", a.reason, TODAY, "manual"))
    sync_dnc(c)
    c.commit()
    print("recorded objection for", pn)


def cmd_set(a):
    c = connect()
    c.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (a.key, a.value))
    c.commit()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("status")
    sp.add_parser("import")
    d = sp.add_parser("discover"); d.add_argument("--priority", type=int, default=0); d.add_argument("--min-conf", type=float, default=0.5)
    p = sp.add_parser("precheck"); p.add_argument("--limit", type=int, default=500)
    b = sp.add_parser("batch"); b.add_argument("--n", type=int, default=15); b.add_argument("--count", type=int, default=1)
    b.add_argument("--priority", type=int, choices=range(1, 6), default=0)
    co = sp.add_parser("corroborate"); co.add_argument("--priority", type=int, default=0); co.add_argument("--limit", type=int, default=2000)
    apply = sp.add_parser("apply"); apply.add_argument("--batch", action="append")
    sp.add_parser("release"); sp.add_parser("export")
    s = sp.add_parser("screening-import"); s.add_argument("results"); s.add_argument("--batch", required=True)
    s.add_argument("--date", required=True, help="date screened YYYY-MM-DD"); s.add_argument("--provider", default="TPS Services")
    s.add_argument("--certificate"); s.add_argument("--cert-ref"); s.add_argument("--phone-col", type=int); s.add_argument("--result-col", type=int)
    s.add_argument("--upload-format", choices=("csv", "xlsx", "txt"), default="csv")
    s.add_argument("--upload-dir", help="folder with the original upload and private mapping, if outside the batch archive")
    n = sp.add_parser("dnc"); n.add_argument("phone"); n.add_argument("--business"); n.add_argument("--reason", default="objected")
    k = sp.add_parser("set"); k.add_argument("key"); k.add_argument("value")
    a = ap.parse_args(argv)
    {"status": lambda a: status(), "import": cmd_import, "discover": cmd_discover, "precheck": cmd_precheck, "batch": cmd_batch,
     "apply": cmd_apply, "release": cmd_release, "export": cmd_export, "screening-import": cmd_screening_import,
     "dnc": cmd_dnc, "set": cmd_set, "corroborate": cmd_corroborate}[a.cmd](a)


if __name__ == "__main__":
    main()
