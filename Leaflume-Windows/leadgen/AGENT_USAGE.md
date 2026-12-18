# Leaflume agent guide

Use this CLI to research UK trades for website work. It never sends messages or makes calls.
Run in the installed project with its virtual environment activated, or prefix commands with `uv run`.
Keep the operator's existing LEADS_HOME. Never start a fresh database to get around an opt-out.

## Before a search

1. Run `leads doctor` and `leads stats`. Check the snapshot, coverage, campaign approval and quotas.
2. If the register is empty, ingest an authorised snapshot with `leads ingest ch-bulk --file UK.zip --complete`.
   Only use --complete on a full register. For a configured online installation use `leads ingest ch-bulk --latest`.
3. On an authorised live Greater London run, fetch and ingest the map yourself with `leads ingest osm --region London --latest`.
   Next run `leads ingest overture --region London --latest`. For offline work, skip downloads.
   Run `leads coverage --trade roofing --review-file work/map-review.csv` using the requested trade and a fresh filename.
   Keep this discovery CSV separate from eligible leads. Confirm trading status, investigate repeated numbers and verify missing websites.
   Keep Overture release and credits from sources.map_evidence. The map imports need online mode and LEADS_CONTACT_URL. Neither map import needs a Companies House key.
   For other regions, use an authorised local file such as `leads ingest osm --region UK --file uk.osm.pbf`.
   If the download fails, report the gap. Contact coverage varies. A missing website tag needs a separate check.
   For offline radius searches load licensed postcode and centre rows with `leads ingest geo --file geo.csv`.
4. Append `--dry-run` to any command for a plan and estimated request ceilings. Use `--offline` to forbid network access.
   Online find refreshes new companies and fills missing checks within budget. Never edit permissions or secrets as an agent.

## Private first-pass pilots

When the operator asks for provisional self-review, use the README's **Private Python first pass** workflow. Work from authorised saved directory entries and the existing database. The `first-pass` command saves deferred advertised links in separate queue tables, prepares local requests for the remaining candidates and reads search responses on resumption. Keep exact-number requests local unless the operator explicitly authorises an exact public business number search for this pilot. If the service is unavailable, retain pending checks. Do not import provisional decisions or run `workbooks` during a separate review pilot. Preserve the operator's workbook and use a new filename for a later revision.

Do not open, search or adjudicate advertised links in a normal first pass. The queue accumulates across folders. Only on an explicit request for review, use `website-links --batch FILE --size N` and the README procedure. Verify each final URL and ownership on permitted sources. Save `held` with the precise gap for inaccessible or uncertain links, `found` for an attributable standalone site, or `no_site_found` with full directory evidence after resolving every clue. Apply batches as you go. Complete the standard prospects, line matching and workbook steps for each qualifying business in the same task. An entry counts as exported only after publication.

## Independent website checks

After automated checks, run `leads web-batches --trade roofing --folder work/checks` with the requested filters.
Resume the existing folder in later sessions. Keep LEADS_HOME unchanged. Default file size is 25 with no total cap.
Codex checks each next_file and next_rows record independently for names, location, ownership and domain clues.
Compare approved first-party text locally with `leads match-site ID --url URL` or pipe JSON lines to `leads match-sites`.
Follow the README for evidence fields. Leave outstanding entries blank. Use `leads web-batches --folder work/checks --apply`.
Repeat until remaining is zero or blocked. If new_folder_needed, save valid edits and queue the same scope in a new folder.
Only revisit unresolved cases with new evidence. Use `leads websites --uncertain-only --review-file work/holds.csv`.
Save those decisions with `leads ingest websites --file work/holds.csv`. Report conflicts, holds and incomplete coverage.
Run prospects again after the import. Fresh no_site_found decisions require eligible automated findings except for documented directory research where no audit exists. Existing conflicts and expired findings still block qualification.

For public directory records use `leads ingest directory --file work/research.csv --report work/decisions.csv --offline` with the CSV header and evidence rules in README under Offline directory research. Preserve the private input and report, resolve held records individually and use a new report path on reimport. Follow the ordinary prospects, line matching and workbooks steps. A listing used for both discovery and coverage can supply proof for the published line if it clearly establishes the business, location, trade and number.
Never infer absence from blank listings, domains that failed to resolve, unrelated results or inaccessible pages.

## Research first, screening afterwards

Follow AGENTS.md. Keep LEADS_HOME and use fresh private paths and consistent scope throughout.
For phone research, one accessible business listing can establish identity, trade, service area and number ownership for sole traders, partnerships, companies and businesses of unconfirmed legal structure. Use Companies House where relevant. A missing company number alone does not block phone research. Record the match and seek another source for anything unclear. Recent projects and reviews are optional. Complete the standalone website check separately and keep the existing email rules.
Use `leads prospects --trade roofing --out work/review.csv` after the checks. Use --refresh earlier for authorised live checks.
Codex confirms identity with a basis and source, checks each number with `leads match-phones` and records phone_proof as in AGENTS.md. All staff and background details are optional.
Run `leads workbooks --reviewed work/review.csv` for each reviewed batch with the same LEADS_HOME.
Deliver Researched.xlsx, Verified.xlsx, matching ranked CSVs, Screening.csv and the name-only Do-Not-Interact.csv.
Research is DO NOT CALL. The user screens pending numbers. Independently eligible email-only contacts go straight to Verified.
With campaign approval, import each separate real return using `leads workbooks --file work/checked.csv`. Refresh via `leads workbooks`.
Check both books against the CSVs. Require call_ok for Phone, email_ok and zero phone columns for Email only. Check for zero overlapping IDs.
A listing removes all phones. Without eligible email, verify exclusion. Report movement, stale reviews and earlier_files_to_check.
No site found is required. A social profile alone requires independent domain checks.
Exclude broken, expired, parked, retired, blocked, unconfirmed, unchecked and active sites.
A prior incomplete check cannot establish that a firm lacks a site. Investigate trading names.
The maximum known headcount is 20. Team size never adds or subtracts points.
Unknown sizes stay flagged. Do not infer from directors, sole trader status or accounts class.
Use `leads ingest team --file FILE` for local accounts ZIP, tagged XML or dated CSV evidence.
The CSV needs id,employees,as_of,source. Use YYYY-MM-DD and a traceable reference without personal details.
Use local_evidence for documented work in the area. Never guess reputation.
High starts at 50/100. --high-score changes only the label. For equal scores rank smaller known teams first. Unknown or zero comes after positive counts, then sort by ID.
No limit, top percentage or sampling. Check coverage and freshness before interpreting a zero count.
Only ranked supports --channel phone for the calling stage.
An email filter can still include dual-channel firms in the Phone file.
Generic find and export can include firms with websites. Keep them separate from final delivery.

## Recipes

```sh
leads ranked --trade roofing --near BS1 --radius 15 --uncontacted --out bristol.csv
leads ranked --trade plumbing --county Kent --since "$(python -c 'from datetime import date; print(date.today().replace(day=1))')" --out kent.csv
leads next --channel phone --limit 20
leads sync ch-new --trade roofing --since 2026-12-01
leads audit --pending --trade roofing --near LS --limit 20
leads audit --ids ch:ZZ000001 ch:ZZ000002
leads show ch:ZZ000001
leads explain ch:ZZ000001 --format jsonl
leads brief ch:ZZ000001
```

Replace demonstration IDs and dates. Use `--near LS` for an area, `LS1` for a district or quote a full postcode.
Radius needs a district or full postcode centre. Other filters include --town, --county, --region and --new-only (30 days).
Use registered location as a clue. The actual service area can differ. Next and export use local evidence.
Trades are builders, plumbing, electrical, roofing, joinery, plastering, painting, kitchens, tiling, flooring,
glazing, landscaping, fencing, scaffolding, lofts and handyman. Kitchens includes bathrooms. Fencing includes driveways.

## Read results

- Default terminal table or piped JSONL. Use --format tsv, csv, jsonl, ids or table. Select columns with --fields.
- Default 20 rows, maximum 200 on stdout. For more use --out with a new filename. Export defaults to all matches.
- The final line starts with #. Strip that line before parsing. Files contain data only. New counts fresh audits.
- Exit 0 succeeded, 2 input/configuration problem, 3 budget cap, 4 upstream or database failure, 5 partial or interrupted.
- Respect caps. Resume the same job after a reset. For partial output check missing geography, DNS or site limits.
- No results can mean no eligible channels or missing coverage. Never fill a blank with a guessed value.
- id is the stable company, OSM or Overture key. aliases lists linked OSM records. match_confidence measures linkage on 0–1.
- name, kind, accounts, status, sic and inc describe the entity, legal form, accounts class, status, activities and incorporation date.
- town, district (postcode district), county, region and miles give location and straight-line distance.
- trade and confidence describe the best sector match and its 0–1 evidence score. stage records the latest workflow step.
- score is 0–100, best first, then id. reasons lists awarded points. angle is a suggested subject. review means no specific pitch.
- website is an ownership-checked URL. site_status describes the check. features contains audit measurements.
- problems lists observed defects. psi is the optional mobile performance score. sources maps fields to origins and UTC timestamps.
- web_review, web_checked_on and web_identity_match report the independent review separately.
- unchecked or restricted gives no evidence of absence. no_site means sampled candidates failed DNS checks. Verify before claiming absence.
- unconfirmed means ownership failed. broken, parked, retired, expired_ssl and social_only are clues. confirmed means an ownership check passed.
- channels uses | between eligible routes. Email-only files omit phone fields. Check email_ok, call_ok and post_ok.
- subscriber_type is corporate or individual. email_kind distinguishes role and named addresses. phone_status explains screening.
- address_kind marks a registered or business address or agent_likely. officers is opt-in and limited to names and roles.

## Channel rules and objections

Check the current record immediately before use. Eligibility depends on correct matching, permission and current evidence.
Only the operator can approve the lawful basis, data sources, review of site terms, privacy notice and subscriber checks.
Do not send anything. A human must check the recipient, timing, relevance and all objections before separate authorised outreach.

- Email requires a confirmed corporate subscriber and a published address with MX evidence. Named addresses are off by default.
  Withhold all individual or uncertain subscribers. Identify Leaflume, give privacy information and offer a free, simple opt-out.
- Calls must be live. Require fresh clear TPS and CTPS results, no prior objection, a displayed number and caller identification.
  restricted, screen_required, review_required and listed_or_unknown all block calling. Use workbooks for the reviewed batch. Only use ingest tps for separate authorised imports.
- Post needs a reviewed interest, complete address and privacy notice. Verify home addresses, accountants and formation agents first.
- For an objection, stop all outreach, run `leads suppress --company ZZ000001` with the real number and record relevant identifiers
  individually with --email, --phone or --domain. Protect command history. Notify the operator to update exports and other systems.
- Record actual activity with `leads mark ID contacted --channel email` or `leads workbooks --contacts work/updates.csv`. See README for follow-ups, history and shared contacts.
  Keep notes free of personal data. Marking a lead lost does not record an objection.
- Never undo suppression, reveal blocked data, share raw files, contact officers, invent claims or treat automated scoring as legal advice.
- Never scrape search, maps, directories or social platforms, evade restrictions, guess email addresses, use SMTP probes or import opaque lists.
- Keep OSM attribution with extracts. Never redistribute a database without a licensing review. Use operator-approved retention schedules.
