<p align="center">
  <img src="assets/leaflume-logo.png" alt="Leaflume" width="520">
</p>

<h1 align="center">Leaflume lead research</h1>

<p align="center">
  Finds UK trade businesses with <b>no independent website</b>, verifies them, and prepares TPS/CTPS screening files.
</p>

---

Run commands from the project folder in PowerShell. If Windows resolves `python` to an unavailable Store alias,
use the configured `.\.venv\Scripts\python.exe` in its place.

## Setup (once)
    pip install -r requirements.txt

## Progress
    python leaflume.py status        # one-line summary
    STATE.md                         # checkpoint, rewritten by every export

## Run / resume research
1. `python leaflume.py discover --priority 1` loads Overture Maps candidates for a geographic stage (1..5) that have
   a phone, no website field, no brand, open status. Re-running is safe (idempotent).
2. `python leaflume.py precheck` rejects candidates whose email domain or name domain serves a website (no AI).
3. `python leaflume.py batch --priority 1 --count 3 --n 15` stages the current geography. Change `--priority` as recorded in STATE.md.
4. Give each batch to a separate website-check worker. Claude Code uses `website-check-agent` and Codex uses
   `leaflume_website_check`. Workers write `staging/<batch>_out.jsonl`.
5. `python leaflume.py apply` loads the results and re-applies the qualification rules.
6. `python leaflume.py export` writes the workbook, the screening files and STATE.md.
If a session dies mid-batch: `python leaflume.py release` frees batches that have no output, then go back to step 3.

## Outputs (`out/`)
- `Leaflume_Master_Interim.xlsx` (becomes `Leaflume_Master_1000_Leads.xlsx` at the target):
  Screening Leads, Verification Queue, Excluded Businesses, Unchecked Candidates, Progress, Geographical Coverage,
  Screening Export, Screening History, Internal Do Not Call, Sources.
- **Upload to TPS Services: `Leaflume_TPS_CTPS_Upload.csv`** (or the `.xlsx` / `.txt` equivalent). One `Telephone` column.
- `Leaflume_Screening_Mapping.csv` is internal only: do NOT upload it. It links numbers back to Lead IDs.

## After screening (you do the upload yourself)

Select both TPS and CTPS in TPS Services and download the tagged results and audit certificate.
    python leaflume.py screening-import "C:\path\results.csv" --batch BATCH_ID_FROM_MAPPING --date YYYY-MM-DD --certificate "C:\path\certificate.pdf" --cert-ref CERTIFICATE_REFERENCE
Check the provider's real result column first; if it is not detected pass `--phone-col N --result-col N` (0-based).
The export stores the original files under `screening_audit/uploads/<batch>/`. Use the batch ID from the private mapping.
If you uploaded TXT or XLSX, pass `--upload-format txt` or `--upload-format xlsx`. Evidence is copied to
`screening_audit/<date>_<batch>/` with SHA-256 hashes in `manifest.json`. Results expire after 28 days.
Unknown and empty results stay blocked. Keep the original batch and provider evidence for each screening.

Record an objection: `python leaflume.py dnc 07123456789 --business "Name" --reason "asked not to be called"`

## Tests
    python -m pytest -q tests --basetemp .leaflume-pytest

## Data attribution
Contains data from Overture Maps Places (incl. OpenStreetMap contributors, ODbL; Meta; Microsoft) under their licences.
