import socket
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from leadgen.config import Settings
from leadgen.db import connect


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LEADS_HOME", str(tmp_path))

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("network is forbidden in tests")

    original_connect = socket.socket.connect

    def guarded_connect(sock: socket.socket, address: tuple[str, int]) -> None:
        # Windows asyncio uses the standard library's loopback pair to wake its event loop.
        if sys.platform == "win32" and sys._getframe(1).f_code is getattr(
            socket.socketpair, "__code__", None
        ):
            original_connect(sock, address)
            return
        forbidden()

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    for fun in ("connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, fun, forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)


@pytest.fixture
def conf(tmp_path: Path) -> Settings:
    return Settings(database=tmp_path / "store.sqlite", lia_approved=True)


@pytest.fixture
def db(conf: Settings) -> Iterator[sqlite3.Connection]:
    c = connect(conf)
    yield c
    c.close()


def seed_web_reviews(db: sqlite3.Connection) -> None:
    """Current independent evidence for already reviewed fictional workflow cases."""
    from leadgen.engine import assemble
    from leadgen.site_review import Clues, signature, today

    clues = Clues(db)
    for r in db.execute("""SELECT b.*,f.payload,f.expires,o.email AS oe,o.phone AS op,o.website AS ow,
               o.tags,s.fetched,NULL as stage,NULL AS employees FROM business b
               JOIN findings f ON b.id=f.id JOIN sources s ON s.id=b.origin LEFT JOIN osm o ON o.id=b.id"""):
        b = assemble(db, r, True)
        clues.inspect(b)
        db.execute(
            "REPLACE INTO website_reviews VALUES (?,?,?,?,?,?,?)",
            (
                b["id"],
                signature(b),
                "no_site_found",
                "name_postcode",
                "https://listings.test/fictional",
                today().isoformat(),
                "Synthetic test evidence for website review.",
            ),
        )
