import asyncio
import sqlite3
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from leadgen import admin
from leadgen.config import Issue, Settings
from leadgen.engine import Query, run
from leadgen.enrich import website_finder as wf
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.sources import companies_house_bulk as bulk
from leadgen.sources import osm, team

F = Path(__file__).resolve().parent.parent / "fixtures"
DOC = b"""<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" xmlns:x="http://www.xbrl.org/2003/instance" xmlns:c="urn:synthetic">
<x:context id="former"><x:entity><x:identifier scheme="http://www.companieshouse.gov.uk/">ZZ000001</x:identifier></x:entity>
<x:period><x:startDate>2023-01-01</x:startDate><x:endDate>2023-12-31</x:endDate></x:period></x:context>
<x:context id="latest"><x:entity><x:identifier scheme="http://www.companieshouse.gov.uk/">ZZ000001</x:identifier></x:entity>
<x:period><x:startDate>2024-01-01</x:startDate><x:endDate>2024-12-31</x:endDate></x:period></x:context>
<ix:nonFraction name="c:AverageNumberEmployeesDuringPeriod" contextRef="latest">3</ix:nonFraction>
<c:AverageNumberEmployeesDuringPeriod contextRef="former">27</c:AverageNumberEmployeesDuringPeriod>
</html>"""


def test_company_facts(db: sqlite3.Connection, conf: Settings, tmp_path: Path) -> None:
    bulk.ingest(db, F / "companies.csv")
    archive = tmp_path / "accounts.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("accounts.html", DOC)
        z.writestr("unrelated.xml", "<doc/>")
    assert team.ingest(db, archive)["changed"] == 1
    row = dict(db.execute("select * from workforce").fetchone())
    assert row["employees"] == 3 and row["as_of"] == "2024-12-31" and row["basis"] == "accounts average"
    assert team.ingest(db, F / "team.csv")["changed"] == 3
    assert team.ingest(db, F / "team.csv")["cached"]
    assert team.ingest(db, archive)["changed"] == 0

    async def check() -> None:
        n = Net(db, conf, Metrics())
        rows, _ = await run(n, Query(ids=("ch:ZZ000001",)))
        assert rows[0]["employees"] == 2 and rows[0]["sources"]["team"][1] == "fixture:synthetic-small"
        assert "team" not in rows[0]["reasons"]
        await n.client.aclose()

    asyncio.run(check())
    db.execute("UPDATE business SET created=1")
    admin.purge(db, conf, 1)
    assert not db.execute("SELECT 1 FROM workforce").fetchone()


def test_bad_filing() -> None:
    assert team.accounts(DOC.replace(b"www.companieshouse.gov.uk", b"wrong.test"), "fixture") is None
    assert (
        team.accounts(
            DOC.replace(
                b"</html>",
                b'<c:AverageNumberEmployeesDuringPeriod contextRef="latest">23</c:AverageNumberEmployeesDuringPeriod></html>',
            ),
            "fixture",
        )
        is None
    )
    assert (
        team.accounts(
            DOC.replace(b"<x:entity>", b"<x:entity><x:explicitMember>c:Group</x:explicitMember>"),
            "fixture",
        )
        is None
    )
    assert team.accounts(b"<!ENTITY invalid>", "fixture") is None


def test_invalid_csv(db: sqlite3.Connection, tmp_path: Path) -> None:
    bulk.ingest(db, F / "companies.csv")
    f = tmp_path / "bad.csv"
    f.write_text(
        "id,employees,as_of,source\nch:ZZ000001,1,2025-12-31,fixture\nch:ZZ000002,-1,2025-12-31,fixture\n"
    )
    with pytest.raises(Issue):
        team.ingest(db, f)
    assert not db.execute("SELECT 1 FROM workforce").fetchone()


def test_linked_count(db: sqlite3.Connection, conf: Settings, tmp_path: Path) -> None:
    bulk.ingest(db, F / "companies.csv")
    osm.ingest(db, conf, F / "local.osm", "UK")
    f = tmp_path / "teams.csv"
    f.write_text("id,employees,as_of,source\nosm:n90000001,21,2025-12-31,fixture\n")
    team.ingest(db, f)

    async def check() -> None:
        n = Net(db, conf, Metrics())
        rows, _ = await run(n, Query(ids=("ch:ZZ000001",)))
        assert rows[0]["employees"] == 21
        await n.client.aclose()

    asyncio.run(check())


def test_social_independent(
    db: sqlite3.Connection, conf: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def check() -> None:
        n = Net(db, conf, Metrics())
        b = {"name": "Sample Roofing", "websites": ["https://facebook.com"]}
        dns = AsyncMock(return_value=[])
        monkeypatch.setattr(wf, "dns_lookup", dns)
        data = await wf.check_site(n, b)
        assert (
            data["site_status"] == "social_only"
            and dns.await_count > 0
            and wf.qualifies_without_site(b | data)
        )
        assert all("facebook.com" not in x.args for x in dns.await_args_list)
        dns.return_value = ["93.184.216.34"]
        blocked = await wf.check_site(n, b)
        assert blocked["site_status"] == "restricted" and not wf.qualifies_without_site(b | blocked)
        assert not wf.qualifies_without_site({"site_status": "social_only"})
        assert not wf.qualifies_without_site({"site_status": "no_site", "websites": ["https://a.test"]})
        await n.client.aclose()

    asyncio.run(check())
