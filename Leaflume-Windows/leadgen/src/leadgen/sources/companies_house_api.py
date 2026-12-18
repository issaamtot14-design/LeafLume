import re
from datetime import date, timedelta

from ..cache import digest
from ..config import Issue
from ..db import UPSERT, meta, now, one, putmeta, source, tx
from ..enrich.contacts import safe_text
from ..enrich.trade import taxonomy
from ..jobs import checkpoint, progress
from ..models import Obj, clean, compact, district, parsedate
from ..net import Net

API = "https://api.company-information.service.gov.uk"


def save(net: Net, d: Obj, origin: int) -> bool:
    num = clean(d.get("company_number")).upper()
    name = clean(d.get("company_name"))
    if not re.fullmatch(r"[A-Z0-9]{8}", num) or not name:
        return False
    a = d.get("registered_office_address") or {}
    pc = compact(a.get("postal_code", ""))
    addr = " ".join(
        clean(a.get(k)) for k in ("care_of", "premises", "address_line_1", "address_line_2")
    ).strip()
    sic = ([str(v) for v in (d.get("sic_codes") or [])] + [""] * 4)[:4]
    old = one(net.db, "SELECT accounts,kind FROM business WHERE id=?", "ch:" + num)
    accounts = ((d.get("accounts") or {}).get("last_accounts") or {}).get("type") or old.get(
        "accounts", ""
    )
    result = net.db.execute(
        UPSERT,
        (
            "ch:" + num,
            name,
            d.get("company_type") or d.get("type") or old.get("kind", ""),
            clean(d.get("company_status")).lower(),
            pc,
            district(pc),
            clean(a.get("locality")).upper(),
            clean(a.get("region")).upper(),
            addr,
            parsedate(d.get("date_of_creation", "")),
            accounts.lower(),
            *sic,
            origin,
            now(),
        ),
    )
    return bool(result.rowcount)


async def profile(net: Net, id: str, officers: bool = False) -> None:
    if not re.fullmatch(r"ch:[A-Z0-9]{8}", id):
        raise Issue("company ID required")
    url = API + "/company/" + id[3:]
    ttl = net.s.ttl["ch"]
    if not net.cache.get("profile", id):
        data = await net.request("ch", url)
        with tx(net.db):
            sid = source(net.db, "ch-profile", url, id + ":" + str(now()))
            save(net, data, sid)
            net.cache.put("profile", id, {"ok": True}, ttl)
    if officers and not one(
        net.db, "SELECT 1 FROM officers WHERE id=? AND stamp>?", id, now() - 86400 * ttl
    ):
        data = await net.request("ch", url + "/officers", {"items_per_page": 100})
        import json

        names = [
            {"name": safe_text(clean(x.get("name"))), "role": safe_text(clean(x.get("officer_role")))}
            for x in data.get("items", [])
            if not x.get("resigned_on")
        ]
        net.db.execute(
            "REPLACE INTO officers VALUES(?,?,?,?)", (id, json.dumps(names), now(), url + "/officers")
        )


async def sync(
    net: Net, since: str = "", trade: str = "", location: str = "", officers: bool = False
) -> Obj:
    t = taxonomy(net.s.trades_file)
    codes = sorted({c for k, v in t.items() if not trade or k == trade for c in v.sic})
    scope = "sync:" + digest(",".join(codes) + location)
    today = date.today()
    start = (
        since
        or (
            str(date.fromisoformat(meta(net.db, scope)) + timedelta(days=1))
            if meta(net.db, scope) and meta(net.db, scope) != str(today)
            else meta(net.db, scope)
        )
        or meta(net.db, "snapshot")
        or (today - timedelta(days=7)).isoformat()
    )
    if date.fromisoformat(start) > today:
        raise Issue("future start date")
    url = API + "/advanced-search/companies"
    changed = seen = 0
    begin = date.fromisoformat(start)
    if not since and meta(net.db, scope) == str(today):
        begin = today + timedelta(days=1)
    while begin <= today:
        end = min(today, begin + timedelta(days=6))
        job = scope + f"/{begin}/{end}"
        index, done = progress(net.db, job)
        while not done:
            params: Obj = {
                "company_status": "active",
                "incorporated_from": str(begin),
                "incorporated_to": str(end),
                "sic_codes": ",".join(codes),
                "size": 500,
                "start_index": index,
            }
            if location:
                params["location"] = location
            result = await net.request("ch", url, params)
            items = result.get("items", [])
            if "items" not in result and result.get("hits") != 0:
                raise Issue("invalid Companies House response", "retry later", 4, "source")
            with tx(net.db):
                sid = source(net.db, "ch-api", url, job + str(index))
                for r in items:
                    changed += int(save(net, r, sid))
                seen += len(items)
                index += len(items)
                done = not items or index >= int(result.get("hits", index + (len(items) == 500)))
                checkpoint(net.db, job, index, done)
        begin = end + timedelta(days=1)
    putmeta(net.db, scope, str(today))
    if officers:
        for r in net.db.execute(
            "SELECT b.id FROM business b JOIN sources s ON b.origin=s.id WHERE s.stamp LIKE ? AND b.inc>=? AND b.status='active'",
            (scope + "/%", start),
        ):
            from ..compliance import suppressed

            if not suppressed(net.db, {"id": r[0]}):
                await profile(net, r[0], True)
    return {"received": seen, "changed": changed, "since": start, "through": str(today)}
