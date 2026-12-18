"""Check a portable Windows setup locally without printing credentials or calling a provider."""

import json
import subprocess
import sys
from pathlib import Path

from leadgen.config import data_home, settings


def main() -> int:
    base = Path(__file__).resolve().parent.parent
    if data_home() != (base / "Private").resolve():
        print("LEADS_HOME already points elsewhere. Confirm which database to use before proceeding.")
        return 1
    config = settings()
    if config.workbook_folder != (base / "Leads").resolve():
        print("The workbook folder has been customised. Confirm the output location before use.")
        return 1
    config.workbook_folder.mkdir(exist_ok=True)
    check = subprocess.run(
        [sys.executable, "-m", "leadgen.cli", "doctor", "--offline", "--format", "jsonl"],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode:
        print("The local program check failed. Check the installation and Private folder permissions.")
        return 1
    report = json.loads(check.stdout.splitlines()[0])
    print()
    print("Leaflume", report["version"], " |  Python", report["python"])
    print("Local database     ", "Ready" if report["fts5"] else "Search support missing")
    print("Spreadsheet folder ", "Leads")
    print(
        "Companies House key",
        "Present, not tested online" if report["ch_key"] == "set" else "Blank - you can add it later",
    )
    print(
        "Public contact URL ",
        "Configured" if report["contact_url"] else "Missing - needed for live research",
    )
    print("Live research      ", "Enabled in config" if config.online else "Off")
    print("Campaign approval  ", "Enabled in config" if config.lia_approved else "Off")
    return 0 if report["fts5"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("Check the folder layout and configuration. No sensitive error details will be printed.")
        sys.exit(1)
