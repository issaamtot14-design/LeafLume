"""All network responses and contacts in this file are synthetic."""

import asyncio
import csv
import io
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import respx
import shapely as sh
from conftest import seed_web_reviews

from leadgen import cli
from leadgen.admin import block
from leadgen.cache import digest
from leadgen.config import Issue, Settings
from leadgen.db import now
from leadgen.engine import Query, run
from leadgen.models import Metrics, Obj
from leadgen.net import Net
from leadgen.sources import companies_house_bulk as bulk
from leadgen.sources import geofabrik
from leadgen.sources import overture as ov
from leadgen.sources import overture_fetch as fetch

V = "2026-11-18.0"
NUM = "+442079460001"


def sample(
    i: int, state: str | None = "open", site: str = "", num: str = NUM, category: str = "roofing"
) -> Obj:
    return dict(
        id=f"12340000-0000-4000-8000-{i:012}",
        names={"primary": f"Demo Roof {i:02d} Ltd"},
        addresses=[
            {"postcode": "E1 1AA", "country": "GB", "locality": "London", "freeform": "Example Yard"}
        ],
        confidence=0.81,
        operating_status=state,
        phones=[num],
        emails=["info@example.test"],
        socials=[],
        bbox={"xmin": -0.1, "ymin": 51.5},
        taxonomy={"primary": category},
        websites=[site] if site else [],
        sources=[{"license": "CDLA-Permissive-2.0", "dataset": "Overture"}],
    )


def scan(*items: Obj) -> ov.Scan:
    result = ov.Scan()
    result.read(pa.Table.from_pylist(list(items)))
    return result


def test_map_counts_and_review(db: sqlite3.Connection, tmp_path: Path) -> None:
    first = sample(1)
    first["names"]["primary"] = "=Demo Roofing"
    data = scan(
        first,
        sample(2, num="020 7946 0002"),
        sample(3, None, num="02079460003"),
        sample(4, site="https://example.test", category="cafe"),
        sample(5, "permanently_closed", num="02079460005"),
        sample(6, num="02079460006", category="electrician"),
    )
    assert ov.install(db, V, data)["rows"] == 4
    c = ov.coverage(db, "roofing")
    assert c["nonclosed_listings"] == 3 and c["unknown_single_listing_no_overlap"] == 1
    assert c["open_single_listing_no_overlap"] == 1 and c["phone_no_web_listing"] == 3
    assert ov.review(db, "roofing", tmp_path / "a.csv") == 3
    text = (tmp_path / "a.csv").read_text(encoding="utf-8-sig")
    assert "0207946" not in text and NUM not in text and "info@" not in text
    assert "website_elsewhere" in text and "'=Demo" in text and "operating_status" in text
    with pytest.raises(Issue):
        ov.review(db, "roofing", tmp_path / "a.csv")
    block(db, "phone", NUM)
    assert ov.review(db, "roofing", tmp_path / "b.csv") == 2


def evidence(db: sqlite3.Connection, i: int = 1) -> None:
    data = json.dumps({"site_status": "no_site", "independent_site_checked": True})
    db.execute(
        "INSERT OR REPLACE INTO findings VALUES(?,?,?,?)",
        ("ov:" + sample(i)["id"], data, now() + 500, now()),
    )
    db.execute(
        "INSERT OR REPLACE INTO screened VALUES(?,?,?,?,?)",
        (digest(NUM), str(date.today()), 1, "synthetic", now()),
    )


def test_eligibility(db: sqlite3.Connection, conf: Settings) -> None:
    ov.install(db, V, scan(sample(1)))

    async def go() -> None:
        n = Net(db, conf, Metrics())
        q = Query(qualified=True, trade="roofing", region="London")
        try:
            rows, count = await run(n, Query(trade="roofing"))
            assert count == 1 and not rows[0]["phone"] and not rows[0]["email"]
            assert rows[0]["sources"]["overture"][0][0] == "overture"
            assert rows[0]["sources"]["osm"] == []
            assert (await run(n, q))[1] == 0
            evidence(db)
            seed_web_reviews(db)
            assert (await run(n, q))[0][0]["phone"] == NUM
            db.execute("DELETE FROM screened")
            assert (await run(n, q))[1] == 0
            evidence(db)
            seed_web_reviews(db)
            block(db, "phone", NUM)
            assert (await run(n, q))[1] == 0
        finally:
            await n.client.aclose()

    asyncio.run(go())


@pytest.mark.parametrize("why", ["unknown", "closed", "website", "other_website"])
def test_holds(db: sqlite3.Connection, conf: Settings, why: str) -> None:
    first = sample(
        1, None if why == "unknown" else "open", site="https://example.test" if why == "website" else ""
    )
    items = [first]
    if why == "closed":
        items.append(sample(2, "temporarily_closed"))
    if why == "other_website":
        items.append(sample(3, site="https://other.test", category="cafe"))
    ov.install(db, V, scan(*items))
    evidence(db)
    seed_web_reviews(db)

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            assert (await run(n, Query(qualified=True, trade="roofing")))[1] == 0
        finally:
            await n.client.aclose()

    asyncio.run(go())


def test_refresh(db: sqlite3.Connection) -> None:
    ov.install(db, V, scan(sample(1)))
    evidence(db)
    seed_web_reviews(db)
    block(db, "phone", NUM)
    ov.install(db, "2026-12-18.0", scan(sample(2)))
    assert (
        db.execute("SELECT status FROM business WHERE id=?", ("ov:" + sample(1)["id"],)).fetchone()[0]
        == "absent"
    )
    for table, count in (("overture", 1), ("osm", 1), ("findings", 0)):
        assert db.execute("SELECT count(*) FROM " + table).fetchone()[0] == count
    assert db.execute("SELECT count(*) FROM suppress").fetchone()[0] > 0
    with pytest.raises(Issue):
        ov.install(db, V, scan(sample(1)))
    assert ov.coverage(db, "roofing")["release"] == "2026-12-18.0"


def test_linked_to_company(db: sqlite3.Connection, conf: Settings) -> None:
    bulk.ingest(db, Path(__file__).parent.parent / "fixtures" / "companies.csv")
    r = sample(1)
    r["addresses"][0]["postcode"] = "LS1 1AA"
    assert ov.install(db, V, scan(r))["linked"] == 1

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            rows, count = await run(n, Query(ids=("ov:" + r["id"],)))
            assert count == 1 and rows[0]["id"] == "ch:ZZ000001"
            assert rows[0]["aliases"] == ["ov:" + r["id"]] and not rows[0]["phone"]
            assert rows[0]["sources"]["map_evidence"][0]["category"] == "roofing"
        finally:
            await n.client.aclose()

    asyncio.run(go())


def test_catalog_to_db(db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    conf.online = True
    conf.contact_url = "https://operator.test/contact"
    data = io.BytesIO()
    out = sample(2)
    out["bbox"]["ymin"] = 56.0
    for r in [out]:
        r["padding"] = "x" * 90000
    a = sample(1)
    a["padding"] = "y" * 90000
    pq.write_table(pa.Table.from_pylist([a, out]), data, compression="NONE", row_group_size=1)
    payload = data.getvalue()
    source = fetch.BUCKET + V + "/theme=places/type=place/part-00001-abc-c000.zstd.parquet"
    path = fetch.CAT + V + "/places/place/"
    monkeypatch.setattr(geofabrik, "latest", AsyncMock(return_value=(Path("unused"), "")))
    monkeypatch.setattr(fetch, "boundary", lambda p: sh.box(*fetch.BOX))

    def part(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        left, right = map(int, request.headers["range"][6:].split("-"))
        return httpx.Response(
            206,
            headers={"content-range": f"bytes {left}-{right}/{len(payload)}"},
            content=payload[left : right + 1],
        )

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            with respx.mock(assert_all_called=True) as mock:
                mock.get(fetch.CAT + "catalog.json").respond(
                    json={"links": [{"rel": "child", "href": fetch.CAT + V + "/catalog.json"}]}
                )
                mock.get(path + "collection.json").respond(
                    json={
                        "partition:file_count": 1,
                        "links": [{"rel": "item", "href": path + "1/1.json"}],
                    }
                )
                mock.get(path + "1/1.json").respond(
                    json={
                        "bbox": list(fetch.BOX),
                        "assets": {"aws": {"href": source, "file:size": len(payload)}},
                    }
                )
                calls = mock.get(source).mock(side_effect=part)
                got = await ov.latest(n)
                assert got["rows"] == got["inside"] == 1 and calls.call_count == 2
                assert (await ov.latest(n))["cached"] and calls.call_count == 2
                conf.online = False
                assert (await ov.latest(n))["cached"] and n.m.calls == {"overture": 6}
        finally:
            await n.client.aclose()

    asyncio.run(go())


@pytest.mark.parametrize(
    "failure", ["redirect", "wrong_range", "truncated", "offline", "invalid_license"]
)
def test_rejected(db: sqlite3.Connection, conf: Settings, failure: str) -> None:
    conf.online = failure != "offline"
    conf.contact_url = "https://operator.test/contact"
    ov.install(db, V, scan(sample(1)))

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            with respx.mock(assert_all_called=True) as mock:
                url = fetch.CAT + "catalog.json"
                with pytest.raises(Issue):
                    if failure == "invalid_license":
                        row = sample(2)
                        row["sources"][0]["license"] = "unknown"
                        scan(row)
                    else:
                        if conf.online:
                            mock.get(url).respond(
                                307 if failure == "redirect" else 206,
                                headers={
                                    "Content-Range": "bytes 0-1/2"
                                    if failure != "wrong_range"
                                    else "bytes 2-3/4",
                                    "Location": "https://outside.test",
                                },
                                content=b"X" if failure == "truncated" else b"XX",
                            )
                        await fetch.get(n, url, (0, 2, 2))
        finally:
            await n.client.aclose()

    asyncio.run(go())
    assert ov.coverage(db, "roofing")["nonclosed_listings"] == 1


def test_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["leads", "ingest", "overture", "--region", "London", "--latest", "--dry-run"]
    )
    cli.main()
    assert not (tmp_path / ".leads").exists()
    dest = tmp_path / "review.csv"
    monkeypatch.setattr(
        sys, "argv", ["leads", "coverage", "--trade", "roofing", "--review-file", str(dest)]
    )
    cli.main()
    assert len(list(csv.reader(io.StringIO(dest.read_text())))) == 1
    assert '"review_rows":0' in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["leads", "ingest", "overture", "--region", "UK", "--latest"])
    with pytest.raises(SystemExit):
        cli.main()
