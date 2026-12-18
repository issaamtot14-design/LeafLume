import asyncio
import hashlib
import sqlite3
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import respx

from leadgen import cli
from leadgen.config import Issue, Settings
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.sources import geofabrik as geo


def check(body: bytes) -> bytes:
    md5 = hashlib.md5(body, usedforsecurity=False).hexdigest()
    return f"{md5}  greater-london-latest.osm.pbf\n".encode()


def test_verified_download(conf: Settings, db: sqlite3.Connection) -> None:
    conf.online = True
    conf.contact_url = "https://operator.test/policy"
    payload = b"fictional London snapshot"
    dated = geo.BASE + "greater-london-261212.osm.pbf"

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            with respx.mock(assert_all_called=True) as mock:
                md5 = mock.get(geo.LATEST + ".md5").respond(content=check(payload))
                mock.get(geo.LATEST).respond(307, headers={"Location": dated})
                reference = mock.get(dated).respond(content=payload)
                file, source = await geo.latest(n)
                assert source == dated and file.read_bytes() == payload
                assert "authorization" not in reference.calls[0].request.headers
                assert "operator.test" in reference.calls[0].request.headers["user-agent"]
                conf.online = False
                assert (await geo.latest(n))[0] == file
                assert n.m.calls == {"bulk": 3}
                conf.online = True
                db.execute("DELETE FROM cache")
                await geo.latest(n)
                assert reference.call_count == 1 and md5.call_count == 2
        finally:
            await n.client.aclose()

    asyncio.run(go())


@pytest.mark.parametrize("bad", ["truncated", "redirect", "missing", "bad_digest", "offline"])
def test_preserve(conf: Settings, db: sqlite3.Connection, bad: str) -> None:
    conf.contact_url = "https://operator.test/policy"
    conf.online = bad != "offline"
    folder = conf.database.parent / "geofabrik"
    folder.mkdir()
    old = folder / "greater-london-latest.osm.pbf"
    old.write_bytes(b"previous")

    async def go() -> None:
        n = Net(db, conf, Metrics())
        try:
            with respx.mock(assert_all_called=True) as mock:
                if conf.online:
                    mock.get(geo.LATEST + ".md5").respond(
                        content=b"partial" if bad == "bad_digest" else check(b"complete")
                    )
                    if bad == "redirect":
                        mock.get(geo.LATEST).respond(
                            307, headers={"Location": "https://elsewhere.test/example"}
                        )
                    elif bad == "truncated":
                        mock.get(geo.LATEST).respond(content=b"trunc")
                    elif bad == "missing":
                        mock.get(geo.LATEST).respond(404)
                with pytest.raises(Issue):
                    await geo.latest(n)
                assert old.read_bytes() == b"previous" and list(folder.iterdir()) == [old]
        finally:
            await n.client.aclose()

    asyncio.run(go())


def test_london_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = Path(__file__).parent.parent / "fixtures" / "local.osm"
    path = tmp_path / "greater-london-sample.osm"
    path.write_bytes(sample.read_bytes())
    mock = AsyncMock(return_value=(path, geo.LATEST))
    monkeypatch.setattr(geo, "latest", mock)
    args = ["leads", "ingest", "osm", "--region", "London", "--latest"]
    monkeypatch.setattr(sys, "argv", args + ["--dry-run"])
    cli.main()
    assert mock.await_count == 0 and not (tmp_path / ".leads").exists()
    monkeypatch.setattr(sys, "argv", args)
    cli.main()
    cli.main()
    out = capsys.readouterr().out
    assert '"rows":3' in out and '"cached":true' in out
    with sqlite3.connect(tmp_path / ".leads" / "leads.sqlite") as db:
        assert db.execute("SELECT count(*) FROM osm").fetchone()[0] == 3
        assert db.execute("SELECT url FROM sources").fetchone()[0] == geo.LATEST
    for wrong in (
        args + ["--file", str(sample)],
        ["leads", "ingest", "osm", "--region", "UK", "--latest"],
    ):
        monkeypatch.setattr(sys, "argv", wrong)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
    assert mock.await_count == 2
