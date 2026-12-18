"""Run a reproducible agent request against a synthetic, isolated cache."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from pydantic import SecretStr

from leadgen.config import Settings
from leadgen.db import connect
from leadgen.engine import Query, run
from leadgen.enrich import website_finder as wf
from leadgen.models import Metrics
from leadgen.net import Net
from leadgen.sources import companies_house_api as ch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from test_shortlist import fake_dns, seed  # noqa: E402


async def main() -> None:
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        conf = Settings(
            database=folder / ".leads" / "leads.sqlite",
            lia_approved=True,
            online=True,
            contact_url="https://operator.test/policy",
            ch_key=SecretStr("fixture-only"),
        )
        db = connect(conf)
        seed(db, conf, folder)
        net = Net(db, conf, Metrics())
        with (
            patch.object(wf, "dns_lookup", fake_dns),
            patch.object(ch, "sync", AsyncMock(return_value={"changed": 0})),
        ):
            _, n = await run(
                net,
                Query(
                    trade="roofing",
                    near="LS1",
                    radius=15,
                    channel="email",
                    site="no_site",
                    online=True,
                    limit=30,
                ),
            )
            assert n == 30
        await net.client.aclose()
        db.close()
        (folder / "config.toml").write_text("lia_approved = true\n")
        prog = Path(sys.executable).with_name("leads.exe" if sys.platform == "win32" else "leads")
        args = "find --trade roofing --near LS1 --radius 15 --channel email --site no_site --uncontacted --limit 30 --format tsv --fields id,name,town,score,angle,email".split()
        subprocess.run([str(prog), *args], env=dict(os.environ, LEADS_HOME=tmp), check=True)


if __name__ == "__main__":
    asyncio.run(main())
