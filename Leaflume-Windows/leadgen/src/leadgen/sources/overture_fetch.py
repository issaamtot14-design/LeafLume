"""Read only the Greater London row groups of an official Overture release."""

import asyncio
import io
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

import httpx

from ..config import Issue
from ..models import Obj
from ..net import Net

CAT = "https://stac.overturemaps.org/"
BUCKET = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/release/"
VERSION = r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+"
BOX = (-0.52, 51.27, 0.34, 51.71)
MIB = 1024**2
COLUMNS = [
    "id",
    "taxonomy.primary",
    "names.primary",
    "addresses",
    "operating_status",
    "websites",
    "socials",
    "phones",
    "emails",
    "bbox",
    "sources",
    "confidence",
]


def unavailable() -> Issue:
    return Issue(
        "incomplete Overture map or invalid boundary",
        "keep existing data and retry the London import later",
        4,
        "source",
    )


def boundary(path: Path) -> Any:
    """Rebuild the London administrative outline from the Geofabrik extract."""
    import osmium as om
    import shapely as sh

    def objects(kind: Any, ids: list[int]) -> Any:
        return om.FileProcessor(str(path), kind).with_filter(om.filter.IdFilter(ids))

    ids = []
    for r in objects(om.osm.RELATION, [175342]):
        if r.tags.get("name") != "Greater London" or r.tags.get("admin_level") != "5":
            raise unavailable()
        if any(m.type == "w" and m.role != "outer" for m in r.members):
            raise unavailable()
        ids = [m.ref for m in r.members if m.type == "w"]
    if not ids:
        raise unavailable()
    ways = {w.id: [n.ref for n in w.nodes] for w in objects(om.osm.WAY, ids)}
    points = {n for ns in ways.values() for n in ns}
    coords = {n.id: (n.location.lon, n.location.lat) for n in objects(om.osm.NODE, list(points))}
    if len(ways) != len(ids) or len(coords) != len(points):
        raise unavailable()
    lines = [sh.LineString([coords[j] for j in ns]) for ns in ways.values()]
    poly, cuts, dangles, invalid = sh.polygonize_full(lines)
    if any(not x.is_empty for x in (cuts, dangles, invalid)) or not 0.19 < poly.area < 0.23:
        raise unavailable()
    if not sh.box(*BOX).covers(poly):
        raise unavailable()
    sh.prepare(poly)
    return poly


async def get(n: Net, url: str, span: tuple[int, int, int] | None = None) -> bytes:
    n.check("overture")
    await n.limit.take("overture")
    headers = {"Accept-Encoding": "identity"}
    maximum = 2 * MIB
    if span:
        a, b, size = span
        if not 0 <= a < b <= size or b - a > 24 * MIB:
            raise unavailable()
        maximum = b - a
        headers["Range"] = f"bytes={a}-{b - 1}"
    async with n.client.stream("GET", url, headers=headers, timeout=90, follow_redirects=False) as r:
        n.limit.observe("overture", r.headers, r.status_code)
        if r.status_code != (206 if span else 200):
            raise unavailable()
        if span and r.headers.get("Content-Range") != f"bytes {a}-{b - 1}/{size}":
            raise unavailable()
        data = bytearray()
        async for chunk in r.aiter_bytes(262144):
            if len(data) + len(chunk) > maximum:
                raise unavailable()
            data.extend(chunk)
        if span and len(data) != maximum:
            raise unavailable()
        return bytes(data)


async def release(n: Net) -> str:
    doc = json.loads(await get(n, CAT + "catalog.json"))
    versions = [
        m[1]
        for x in doc["links"]
        if x["rel"] == "child"
        and (m := re.fullmatch(re.escape(CAT) + f"({VERSION})/catalog.json", x["href"]))
    ]
    return max(versions, key=lambda x: (x[:10], int(x[11:])))


def overlaps(bounds: list[float]) -> bool:
    a, b, c, d = bounds
    return a <= BOX[2] and c >= BOX[0] and b <= BOX[3] and d >= BOX[1]


async def assets(n: Net, ver: str) -> list[tuple[str, int]]:
    if not re.fullmatch(VERSION, ver):
        raise unavailable()
    path = CAT + ver + "/places/place/"
    data = json.loads(await get(n, path + "collection.json"))
    links = [x["href"] for x in data["links"] if x["rel"] == "item"]
    if len(set(links)) != len(links) or not 1 <= len(links) == data["partition:file_count"] <= 64:
        raise unavailable()
    result = []

    async def item(url: str) -> Obj:
        if not re.fullmatch(re.escape(path) + r"[0-9]+/[0-9]+\.json", url):
            raise unavailable()
        return dict(json.loads(await get(n, url)))

    for i in range(0, len(links), 4):
        for obj in await asyncio.gather(*(item(x) for x in links[i : i + 4])):
            if overlaps(obj["bbox"]):
                asset = obj["assets"]["aws"]
                prefix = BUCKET + ver + "/theme=places/type=place/"
                if not re.fullmatch(
                    re.escape(prefix) + r"part-[0-9a-fA-F-]+\.zstd\.parquet", asset["href"]
                ):
                    raise unavailable()
                result.append((asset["href"], int(asset["file:size"])))
    if not result or len(result) > 6 or len(set(result)) != len(result):
        raise unavailable()
    return result


def windows(meta: Any) -> list[tuple[int, int, list[int]]]:
    result: list[tuple[int, int, list[int]]] = []
    for i in range(meta.num_row_groups):
        group = meta.row_group(i)
        cols = [group.column(j) for j in range(group.num_columns)]
        stats = {x.path_in_schema: x.statistics for x in cols}
        x, y = stats["bbox.xmin"], stats["bbox.ymin"]
        if not x or not y or not x.has_min_max or not y.has_min_max:
            raise unavailable()
        if not overlaps([x.min, y.min, x.max, y.max]):
            continue
        offsets = [c.dictionary_page_offset or c.data_page_offset for c in cols]
        start = min(offsets)
        end = max(k + c.total_compressed_size for k, c in zip(offsets, cols, strict=True))
        if result and 0 <= start - result[-1][1] < 10000 and end - result[-1][0] <= 9_500_000:
            first, _, ids = result[-1]
            result[-1] = (first, end, [*ids, i])
        else:
            result.append((start, end, [i]))
    return result


async def batches(n: Net, ver: str, outline: Any) -> AsyncIterator[Any]:
    import pyarrow.parquet as pq
    import shapely as sh

    budget = 300 * MIB
    for url, size in await assets(n, ver):
        if not 65536 < size < 4 * 1024 * MIB:
            raise unavailable()
        tail = await get(n, url, (size - 65536, size, size))
        length = int.from_bytes(tail[-8:-4], "little") + 8
        if tail[-4:] != b"PAR1" or not 8 < length <= 16 * MIB:
            raise unavailable()
        footer = tail[-length:] if length <= 65536 else await get(n, url, (size - length, size, size))
        if footer[-8:] != tail[-8:]:
            raise unavailable()
        meta = pq.read_metadata(io.BytesIO(b"PAR1" + footer))
        spans = windows(meta)
        budget -= sum(b - a for a, b, _ in spans) + length + 65536
        if budget < 0:
            raise unavailable()

        async def part(a: int, b: int, src: str = url, total: int = size) -> bytes:
            return await get(n, src, (a, b, total))

        with TemporaryFile() as f:
            f.write(b"PAR1")
            f.seek(size - length)
            f.write(footer)
            for i in range(0, len(spans), 4):
                batch = spans[i : i + 4]
                blobs = await asyncio.gather(*(part(a, b) for a, b, _ in batch))
                for (a, _, _), blob in zip(batch, blobs, strict=True):
                    f.seek(a)
                    f.write(blob)
                f.flush()
                pf = pq.ParquetFile(f, metadata=meta)
                for _, _, indexes in batch:
                    for index in indexes:
                        t = pf.read_row_group(index, columns=COLUMNS)
                        bbox = t["bbox"].combine_chunks()
                        mask = sh.contains_xy(
                            outline, bbox.field("xmin").to_numpy(), bbox.field("ymin").to_numpy()
                        )
                        yield t.filter(mask)


ERRORS = (
    httpx.HTTPError,
    KeyError,
    ValueError,
    TypeError,
    IndexError,
    OverflowError,
    OSError,
    RuntimeError,
)
