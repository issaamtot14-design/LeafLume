"""Measure complete CLI wall time. Keep company data out of the result."""

import subprocess
import sys
import time
from pathlib import Path

program = Path(sys.executable).with_name("leads.exe" if sys.platform == "win32" else "leads")
for run in range(3):
    start = time.perf_counter()
    result = subprocess.run(
        [
            str(program),
            "find",
            "--trade",
            "roofing",
            "--county",
            "Kent",
            "--offline",
            "--format",
            "jsonl",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    finish = time.perf_counter()
    print(run + 1, round(finish - start, 3), result.stdout.splitlines()[-1])
