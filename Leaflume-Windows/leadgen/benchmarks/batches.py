"""Exercise the whole review queue offline in a throwaway fictional database."""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from leadgen.config import settings
from leadgen.db import connect
from leadgen.models import Metrics, Obj
from leadgen.net import Net
from leadgen.web_batches import run_batches

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from test_ranked import prepare, result  # noqa: E402
from test_web_batches import fill, write  # noqa: E402

COUNT = 5000


def main() -> None:
    with TemporaryDirectory() as tmp, patch.dict(os.environ, {"LEADS_HOME": tmp}):
        root = Path(tmp).resolve()
        conf = settings()
        assert conf.database.resolve().is_relative_to(root) and not conf.online
        prepare(root, COUNT)
        db = connect(settings())
        db.execute("DELETE FROM website_reviews")
        n = Net(db, settings(), Metrics())
        folder = root / "review"

        def measured(label: str, apply: bool = False) -> Obj:
            start = time.perf_counter()
            progress = run_batches(n, folder, apply=apply)
            print(
                f"{label} {time.perf_counter() - start:.2f}s, {progress['applied']} saved now, {progress['remaining']} left"
            )
            return progress

        def complete(file: Path) -> None:
            batch = result(file)
            assert len(batch) == 25
            for row in batch:
                fill(row)
            write(file, batch)

        try:
            created = measured("Prepare")
            files = sorted(folder.glob("batch-*.csv"))
            assert created["remaining"] == COUNT and created["batches"] == len(files) == 200
            for path in files[:3]:
                complete(path)
            partial = measured("Checkpoint", True)
            assert partial["applied"] == 75 and partial["next_file"] == files[3].name
            resume = measured("Resume")
            assert resume["saved"] == 75 and resume["unfinished"] == COUNT - 75
            for path in files[3:]:
                complete(path)
            end = measured("Finish", True)
            assert end["applied"] == COUNT - 75 and end["saved"] == COUNT and end["remaining"] == 0
            again = measured("Replay", True)
            assert again["applied"] == again["remaining"] == again["conflicts"] == 0
        finally:
            asyncio.run(n.client.aclose())
            db.close()

        dest = root / "ranked.csv"
        subprocess.run(
            [sys.executable, "-m", "leadgen.cli", "ranked", "--out", str(dest)],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        rows = result(dest)
        assert len(rows) == COUNT
        assert {r["id"] for r in rows} == {f"ch:ZZ{i:06d}" for i in range(1, COUNT + 1)}
        assert all(int(r["rank"]) == i for i, r in enumerate(rows, 1))
        assert not result(root / "ranked-email-only.csv")
        high = sum(r["priority"] == "High" for r in rows)
        assert high == COUNT // 7
        print(
            f"Fictional ranking retained {len(rows)} unique rows, {high} High and {COUNT - high} Standard"
        )


if __name__ == "__main__":
    main()
