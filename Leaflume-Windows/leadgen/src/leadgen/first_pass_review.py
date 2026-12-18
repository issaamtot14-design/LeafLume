"""Conservative review of the search handoff and a private, non-calling workbook."""

import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import xlsxwriter

from .cache import digest
from .config import Issue
from .delivery import publish
from .enrich.contacts import hostname, root
from .enrich.website_finder import SOCIAL
from .first_pass import current
from .models import Obj
from .sources.listing_cards import identity

CLEAN = "No standalone website found in the checks performed."
DIRECTORIES = SOCIAL | {
    "trustatrader.com",
    "yellowtom.co.uk",
    "companieshouse.gov.uk",
    "company-information.service.gov.uk",
    "yell.com",
    "thomsonlocal.com",
    "mybuilder.com",
    "checkatrade.com",
    "trustmark.org.uk",
    "ratedpeople.com",
    "yelp.com",
    "yelp.co.uk",
    "trustpilot.com",
    "192.com",
    "cylex-uk.co.uk",
    "bigreddirectory.com",
    "hamuch.com",
    "myjobquote.co.uk",
    "southerntrades.co.uk",
    "localtradesuk.com",
    "companycheck.co.uk",
    "companiesintheuk.co.uk",
    "find-open.co.uk",
    "opendi.co.uk",
    "cybo.com",
    "beforeyoupay.uk",
    "dnb.com",
    "bark.com",
    "nextdoor.co.uk",
    "staffcount.co.uk",
    "locufy.com",
    "yably.co.uk",
    "towndirectory.co.uk",
    "thegazette.co.uk",
    "londondirectory.co.uk",
    "britaine.co.uk",
    "ukcompanylookup.com",
    "bookabuilderuk.com",
    "companysearchesmadesimple.com",
    "bizseek.co.uk",
    "gov.uk",
    "fmb.org.uk",
    "locallife.co.uk",
    "construction.co.uk",
    "1stdirectory.co.uk",
    "yourlocal.guide",
    "firmania.co.uk",
    "wastebook.co.uk",
    "ukpostcodecheck.com",
    "ukbizdb.co.uk",
    "identeco.co.uk",
    "tellows.co.uk",
    "companieshousedata.co.uk",
    "showmelocal.com",
    "reddit.com",
    "globaldatabase.com",
    "dataindex.online",
    "reviews.io",
    "clarity-project.co.uk",
    "harrow.org.uk",
    "southlondontrades.co.uk",
    "firstreport.co.uk",
    "bt.co.uk",
    "which.co.uk",
    "homeimprove1.com",
    "mylocalservices.co.uk",
    "topratedbuilders.co.uk",
    "checkthecompany.co.uk",
    "tradesmenonline.co.uk",
    "uksbd.co.uk",
    "houzz.co.uk",
    "qlm.direct",
    "kompass.com",
    "touchlocal.com",
    "tradesmenup.co.uk",
    "020.co.uk",
    "aubdlondon.co.uk",
    "waze.com",
    "theconstructionindex.co.uk",
    "who-called.co.uk",
    "datalog.co.uk",
    "uksmallbusinessdirectory.co.uk",
    "camden.org.uk",
    "addressesandpostcodes.co.uk",
    "enfield.org.uk",
    "business-pages.co.uk",
    "listedin.co.uk",
}
GENERIC = set(
    "london builder builders building plumbing plumbers plumber decorators decorator painting "
    "garden gardens gardening landscape landscaping roofing roof roofers carpentry heating "
    "general construction contractor contractors electrical solutions ltd uk property maintenance "
    "home improvements plastering plasterers limited services group".split()
)


def results(folder: Path, days: int) -> dict[str, Obj]:
    answers: dict[str, Obj] = {}
    for path in sorted((folder / "results").glob("*.jsonl")):
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            try:
                item = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict) or not all(
                isinstance(item.get(k), str) for k in ("kind", "query", "id", "checked")
            ):
                continue
            if not current(item.get("checked", ""), days):
                continue
            if digest(item["kind"] + "\n" + item["query"]) != item["id"]:
                continue
            previous = answers.get(item["id"])
            if previous and previous["checked"] > item["checked"]:
                continue
            answers[item["id"]] = item
    return answers


def usable(answer: Obj) -> bool:
    if answer.get("status") != "ok" or not answer.get("service"):
        return False
    hits = answer.get("hits")
    if not isinstance(hits, list) or not all(
        isinstance(hit, dict)
        and isinstance(hit.get("url"), str)
        and hit["url"].startswith(("https://", "http://"))
        and hostname(hit["url"])
        and isinstance(hit.get("title"), str)
        and hit["title"].strip()
        for hit in hits
    ):
        return False
    if answer["kind"] in ("profile", "link"):
        return (
            bool(hits)
            and hits[0]["url"] == answer["query"]
            and isinstance(answer.get("links"), list)
            and all(isinstance(link, str) for link in answer["links"])
        )
    return bool(hits) or answer.get("empty_confirmed") is True


def plausible(row: Obj, hit: Obj) -> bool:
    url = hit["url"]
    domain = root(url)
    if domain in DIRECTORIES or hostname(url).endswith(".gov.uk"):
        return False
    if hit.get("phone_match"):
        return True
    if (
        domain
        in {
            "wixsite.com",
            "weebly.com",
            "wordpress.com",
            "squarespace.com",
            "godaddysites.com",
            "business.site",
            "webflow.io",
        }
        or hostname(url) == "sites.google.com"
    ):
        return True
    name = identity(row["name"])
    title = identity(hit["title"])
    stem = re.sub("[^a-z0-9]", "", domain.split(".")[0])
    if name and (name in title or name in stem or (len(stem) >= 4 and stem in name)):
        return True
    distinct = set(re.findall("[a-z0-9]+", row["name"].lower())) - GENERIC
    return any(len(word) >= 4 and (word in stem or word in title) for word in distinct)


def conflicting_profile(row: Obj, hit: Obj) -> bool:
    if not hit.get("phone_match") or identity(row["name"]) in identity(hit["title"]):
        return False
    url = hit["url"]
    if url.rstrip("/") in {row["source"].rstrip("/"), row["profile"].rstrip("/")}:
        return False
    path = urlsplit(url).path
    domain = root(url)
    if domain == "trustatrader.com":
        return path.startswith("/traders/")
    if domain == "yellowtom.co.uk":
        return len(path.strip("/").split("/")) >= 3
    if domain == "yell.com":
        return path.startswith("/biz/")
    if domain == "cylex-uk.co.uk":
        return path.startswith("/company/")
    if domain == "checkatrade.com":
        return path.startswith("/trades/")
    return domain in SOCIAL or domain not in DIRECTORIES


def decide(row: Obj, answers: dict[str, Obj], outstanding: dict[str, Obj]) -> None:
    reasons = list(row["flags"])
    missing = []
    evidence = []
    prior_hits = []
    for check in row["prior"]:
        prior_hits.extend(check.get("hits", []))
        if check.get("outcome") == "Held" and not check["note"].startswith("Website search unresolved."):
            reasons.append("Unresolved saved check — " + check["note"])
    if any(item.get("outcome") == "Excluded" for item in row["prior"]):
        row.update(status="excluded", decision="Previously excluded", evidence=[])
        return
    hits = list(prior_hits)
    if re.search(r"\.[a-z]{2,}(?:/|\b)", row["name"], re.I):
        reasons.append("Possible domain in the business name")
    requests = list(row["requests"])
    possible_sites = []
    for job in requests:
        answer = answers.get(job["id"], {})
        kind = job["kind"]
        state = answer.get("status", "pending")
        valid = usable(answer)
        if not valid and state == "ok":
            state = "incomplete"
        saved_hits = answer.get("hits")
        if not isinstance(saved_hits, list):
            saved_hits = []
        saved_hits = [
            hit
            for hit in saved_hits
            if isinstance(hit, dict)
            and isinstance(hit.get("title"), str)
            and isinstance(hit.get("url"), str)
            and hostname(hit["url"])
        ]
        evidence.append(
            {
                **job,
                "status": state,
                "checked": answer.get("checked", ""),
                "service": answer.get("service", ""),
                "hits": saved_hits,
            }
        )
        if not valid:
            outstanding[job["id"]] = job
            missing.append(f"{kind} check {state}")
            continue
        if kind == "profile":
            if answer["links"]:
                reasons.append("New advertised link. Refresh the deferred queue")
        elif kind == "link":
            if root(job["query"]) not in SOCIAL:
                reasons.append("Inspect advertised link — " + hostname(job["query"]))
        else:
            hits.extend(answer["hits"])
    for hit in hits:
        if plausible(row, hit):
            possible_sites.append(hit["url"])
            reasons.append("Plausible site — " + hostname(hit["url"]))
        elif conflicting_profile(row, hit):
            reasons.append("Number also appears on a differently titled page — " + hostname(hit["url"]))
    if not requests and not reasons:
        missing.append("No recorded search")
    if not reasons and not missing:
        kinds = {j["kind"] for j in requests}
        if "phone" not in kinds or ("name" not in kinds and not prior_hits):
            missing.append("Both name and exact-number checks required")
    status = "pending" if missing else "review" if reasons else "provisional"
    row.update(
        status=status,
        decision=" · ".join(dict.fromkeys(missing + reasons)) or CLEAN,
        evidence=evidence,
        needs_review=bool(reasons),
        possible_sites=sorted(set(possible_sites)),
    )


def name_stage(row: Obj, answers: dict[str, Obj], outstanding: dict[str, Obj]) -> tuple[bool, bool]:
    """Return whether a stopped row should be deferred and whether a phone query was saved."""
    jobs = row["requests"]
    first = [job for job in jobs if job["kind"] != "phone"]
    missing: dict[str, Obj] = {}
    preview = row | {"requests": first}
    decide(preview, answers, missing)
    if preview["status"] == "excluded":
        row.update(preview)
        return False, False
    failed = any(key in answers for key in missing)
    blocked = preview["needs_review"] or failed
    if blocked:
        row.update({k: v for k, v in preview.items() if k != "requests"})
        if any(
            hit.get("phone_match")
            and hit.get("owned_site") is True
            and root(hit["url"]) not in DIRECTORIES
            and identity(row["name"]) in identity(hit["title"])
            for check in row["evidence"]
            if check["kind"] == "name" and check["status"] == "ok"
            for hit in check["hits"]
        ):
            row.update(
                status="excluded", decision="Standalone website matched on name and published phone"
            )
        outstanding.update(missing)
        skipped = any(job["kind"] == "phone" and job["id"] not in answers for job in jobs)
        return True, skipped
    if missing:
        row.update({k: v for k, v in preview.items() if k != "requests"})
        outstanding.update(missing)
        return False, False
    decide(row, answers, outstanding)
    incomplete = any(key in answers for key in outstanding)
    return row["status"] != "provisional" and (row["needs_review"] or incomplete), False


def export(path: Path, provisional: list[Obj], review: list[Obj]) -> None:
    if path.exists():
        raise Issue("review workbook already exists", "preserve edits and choose a fresh workbook name")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with xlsxwriter.Workbook(
            str(staged), {"strings_to_urls": False, "strings_to_formulas": False, "tmpdir": tmp}
        ) as book:
            header = book.add_format(
                {"bold": True, "font_color": "white", "bg_color": "#183C50", "valign": "vcenter"}
            )
            warning = book.add_format(
                {"bold": True, "font_color": "#972D20", "bg_color": "#FCEDE8", "valign": "vcenter"}
            )
            entry = book.add_format({"bg_color": "#FFF6D9", "valign": "vcenter", "text_wrap": True})
            body = book.add_format({"valign": "vcenter", "text_wrap": True})
            number = book.add_format({"num_format": "@", "valign": "vcenter"})
            correction = book.add_format({"bg_color": "#FFF6D9", "num_format": "@", "valign": "vcenter"})
            links = book.add_format({"font_color": "#155C89", "underline": 1, "valign": "vcenter"})
            sheets = [
                ("Provisional", provisional),
                ("Review queue", [r for r in review if r["status"] != "excluded"]),
            ]
            tabs = {label: book.add_worksheet(label) for label, _ in sheets}
            log = book.add_worksheet("Evidence")
            log.write_row(
                0,
                0,
                [
                    "Use",
                    "Business",
                    "ID",
                    "Check",
                    "Query or link",
                    "Result",
                    "Checked",
                    "Evidence title or note",
                    "Evidence URL",
                ],
                header,
            )
            offset = 1
            for label, items in sheets:
                sheet = tabs[label]
                sheet.set_tab_color("#007D73" if label == "Provisional" else "#C77722")
                sheet.write_row(
                    0,
                    0,
                    [
                        "Use",
                        "Business",
                        "Phone",
                        "Trade",
                        "Area or coverage",
                        "Postcode",
                        "Number source",
                        "Profile",
                        "Python decision",
                        "My verdict",
                        "Correct phone",
                        "Correct website",
                        "Notes or corrections",
                        "Evidence",
                        "Captured",
                        "ID",
                        "Status",
                    ],
                    header,
                )
                for col, width in enumerate(
                    [19, 31, 18, 15, 34, 13, 24, 17, 45, 21, 19, 31, 36, 16, 15, 25, 18]
                ):
                    sheet.set_column(col, col, width)
                for i, item in enumerate(items, 1):
                    sheet.set_row(i, 60 if label == "Provisional" else 96)
                    sheet.write_string(i, 0, "DO NOT CALL", warning)
                    sheet.write_string(i, 1, item["name"], body)
                    sheet.write_string(i, 2, "0" + item["number"][3:], number)
                    sheet.write_row(i, 3, [item["trade"], item["area"], item["postcode"]], body)
                    sheet.write_url(i, 6, item["source"], links, root(item["source"]))
                    sheet.write_url(i, 7, item["profile"], links, "View profile")
                    sheet.write_string(i, 8, item["decision"], body)
                    for col in range(9, 13):
                        sheet.write_blank(i, col, None, correction if col == 10 else entry)
                    sheet.write_url(i, 13, f"internal:Evidence!A{offset + 1}", links, "View checks")
                    sheet.write_row(i, 14, [item["captured"], item["id"], item["status"].title()], body)
                    for record in evidence_rows(item):
                        log.write_string(offset, 0, "DO NOT CALL", warning)
                        log.write_row(offset, 1, [item["name"], item["id"], *record[:-1]], body)
                        url = record[-1]
                        if url.startswith(("https://", "http://")) and hostname(url) and len(url) < 1900:
                            log.write_url(offset, 8, url, links, hostname(url))
                        offset += 1
                if items:
                    sheet.data_validation(
                        1,
                        9,
                        len(items),
                        9,
                        {
                            "validate": "list",
                            "source": ["Accept", "Hold", "Exclude", "Duplicate", "Corrected"],
                        },
                    )
                sheet.freeze_panes(1, 3)
                sheet.set_row(0, 27)
                sheet.autofilter(0, 0, max(1, len(items)), 16)
                sheet.set_zoom(85)
                sheet.hide_gridlines(2)
            log.set_tab_color("#346E96")
            log.freeze_panes(1, 2)
            log.set_default_row(54)
            log.set_row(0, 27)
            log.autofilter(0, 0, max(1, offset - 1), 8)
            for col, width in enumerate([19, 33, 25, 18, 52, 31, 16, 56, 43]):
                log.set_column(col, col, width)
            book.get_worksheet_by_name("Provisional").activate()
        publish([staged], [path])


def evidence_rows(item: Obj) -> list[list[str]]:
    rows = [
        ["Listing", item["trade"], "Same directory card", item["captured"], item["area"], item["source"]]
    ]
    for other in item["other_sources"]:
        rows.append(["Repeat", other["profile"], "Repeated listing", "", "", other["source"]])
    for check in item["prior"]:
        rows.append(
            ["Saved decision", "", check["outcome"], check["checked"], check["note"], check["profile"]]
        )
        for query in check.get("queries", []):
            rows.append(["Saved query", query, "Reused", check["checked"], "", ""])
        for hit in check.get("hits", []):
            rows.append(["Saved result", "", "Reused", check["checked"], hit["title"], hit["url"]])
        for url in check.get("links", []):
            rows.append(["Saved reference", "", "Reused", check["checked"], "", url])
    for link in item["sites"]:
        rows.append(["Listing link", link, "Advertised", item["captured"], "", link])
    for record in item["evidence"]:
        for hit in record["hits"] or [{}]:
            status = record["status"]
            if status == "ok":
                status = "No results returned" if not hit else "Result"
                if hit.get("phone_match"):
                    status = "Number appears in result"
            if record["service"]:
                status = record["service"] + " / " + status
            rows.append(
                [
                    record["kind"],
                    record["query"],
                    status,
                    record["checked"],
                    hit.get("title", ""),
                    hit.get("url", ""),
                ]
            )
    return rows
