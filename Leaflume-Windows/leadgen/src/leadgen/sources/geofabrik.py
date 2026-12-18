"""One verified Greater London snapshot, fetched only by explicit request."""

import hashlib
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin

import httpx

from ..config import Issue
from ..net import Net

BASE = "https://download.geofabrik.de/europe/united-kingdom/england/greater-london/"
LATEST = BASE + "greater-london-latest.osm.pbf"
NAME = re.compile(r"greater-london-(?:latest|[0-9]{6})\.osm\.pbf")
MAX_BYTES = 512 * 1024 * 1024


def london(region: str) -> bool:
    return region.strip().lower().replace("-", " ") in {"london", "greater london"}


def checksum(path: Path) -> str:
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, lambda: hashlib.md5(usedforsecurity=False)).hexdigest()


def error() -> Issue:
    return Issue(
        "unverified or unavailable Geofabrik extract",
        "retry later or use --file with a verified local extract",
        4,
        "source",
    )


async def fetch(n: Net, url: str, target: Path | None = None) -> str:
    # Accept only the known public origin and the dated file naming pattern.
    for _ in range(2):
        await n.limit.take("bulk")
        async with n.client.stream("GET", url, timeout=90, follow_redirects=False) as response:
            n.limit.observe("bulk", response.headers, response.status_code)
            if response.is_redirect:
                dest = urljoin(url, response.headers.get("location", ""))
                if target is None or not dest.startswith(BASE) or not NAME.fullmatch(dest[len(BASE) :]):
                    raise error()
                url = dest
                continue
            if response.status_code != 200:
                raise error()
            if target is None:
                data = bytearray()
                async for part in response.aiter_bytes(1024):
                    if len(data) + len(part) > 1024:
                        raise error()
                    data.extend(part)
                match = re.fullmatch(rb"([0-9a-fA-F]{32})\s+\*?greater-london-latest\.osm\.pbf\s*", data)
                if not match:
                    raise error()
                return match[1].decode().lower()
            with target.open("wb") as out:
                async for chunk in response.aiter_bytes(262144):
                    if out.tell() + len(chunk) > MAX_BYTES:
                        raise error()
                    out.write(chunk)
                if not out.tell():
                    raise error()
            return url
    raise error()


async def latest(n: Net) -> tuple[Path, str]:
    path = n.s.database.parent / "geofabrik" / "greater-london-latest.osm.pbf"
    cached = n.cache.get("geofabrik", LATEST)
    if cached and path.is_file() and checksum(path) == cached["md5"]:
        return path, str(cached["url"])
    n.check("bulk")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        digest = await fetch(n, LATEST + ".md5")
        url = LATEST
        if not path.is_file() or checksum(path) != digest:
            with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as handle:
                tmp = Path(handle.name)
            try:
                url = await fetch(n, LATEST, tmp)
                if checksum(tmp) != digest:
                    raise error()
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
        n.cache.put("geofabrik", LATEST, {"url": url, "md5": digest}, 1)
        return path, url
    except httpx.HTTPError:
        raise error() from None
