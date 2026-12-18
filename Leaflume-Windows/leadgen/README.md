# Leaflume UK lead engine

A local Python CLI for ranking UK trades by website needs and checking which contact routes meet the configured rules. The application never sends a message, submits a form or places a call. The examples use invented businesses. The archive contains source, tests, a lockfile and fixtures. It contains no real prospects, keys or contact lists.

- **Agents** can start with [AGENT_USAGE.md](AGENT_USAGE.md) for the operating guide.
- **Operators** should complete the review in [COMPLIANCE.md](COMPLIANCE.md) before processing personal data.
- **Performance** measurements and their limits are in [BENCHMARKS.md](BENCHMARKS.md).

## Windows starter package

See `../START HERE.txt`. The included `Private/.env` and `Private/config.toml` are ready for setup. Use the shortcuts in the outer Leaflume folder. Keep all three folders together. Use `uv run --no-sync python check_setup.py` inside leadgen after installation to inspect local readiness without displaying the key.

## Two workbooks that update together in version 1.13

**Researched.xlsx** is the queue for manual TPS and CTPS screening. **Verified.xlsx** holds the businesses that pass the current checks. Each business has one place across both workbooks. Repeated and partial returns update the same pair.

A request you can paste into Codex

> Find roofing businesses in Greater London with no website found. Follow AGENTS.md and independently verify each business. Update Researched and Verified, keep every qualifying score, and give me the current screening CSV. I’ll handle TPS and CTPS.

Substitute your trade and location. Keep the same installation and data folder when you come back. If you upgrade, keep your existing .env, config.toml and .leads directory private. Run `uv sync --locked` from the upgraded project folder to install the Excel writer. The archive contains examples only.

### 1. Codex prepares the list

Use the established LEADS_HOME, a fresh private folder and the same trade and geography for every step. Preserve the existing suppression history when updating. A fresh installation contains no live leads. The summary identifies records with an independent negative search that still need an automated check. For manually researched directory listings see [Offline directory research](#offline-directory-research).

```sh
uv run leads prospects --trade roofing --refresh --out work/initial.csv
uv run leads web-batches --trade roofing --folder work/sites
```

Omit --refresh for cached work. The initial run can be empty while checks are pending. Live work needs the configured contact URL and online mode. With no Companies House key, prospects --refresh checks existing local records and skips the register sync. Map imports are separate. Codex performs the independent website review below and saves the results. It then creates a private review list without phone numbers or email addresses.

```sh
uv run leads prospects --trade roofing --out work/review.csv
```

Both current website checks, published contact data, trade, geography, size limits and objections still apply. A published number can earn the existing reachable points before screening. That scoring reason measures availability for research. It cannot grant call permission. Size only settles ties. All High and Standard rows are retained.

### Confirm the business and each number

Codex performs the source review when using this project in Codex. Python checks the submitted decisions, compares numbers locally and manages the two workbooks. A standalone Python run cannot decide that a public page is truthful or that someone still answers a number.

1. Confirm the exact business. Inspect the discovery references, trading names, independent website check and current public evidence. Set `identity_basis` to `registration` for a matched registration record, `business_profile` for a reliable profile belonging to the business, or `corroborated` for consistent independent records. Include the identity link in `evidence_url`. Explain the specific match in `review_reason` using at least 12 characters. Do not copy contact details into notes.
2. Check each number separately. For each permitted source, supply one short, verbatim entry for a single business and line. Pipe JSON lines through standard input to `uv run leads match-phones --format jsonl`. Use keys `id`, `url` and `text`. The following invented example shows the input shape only.

```json
{"id":"ch:ZZ000002","url":"https://directory.test/entry","text":"Example Roofing 0002 Ltd, enquiries 0113 496 0002"}
```

3. The command compares a name, known trading name or registration number and the exact normalised UK phone against the local record. It returns a dated code in `phone_proof` for a match. It does not fetch the URL, retain the excerpt or print the number. A mismatch produces no code. Multiple distinct numbers in an excerpt require separate entries. Use at most 2,500 characters per entry. Use public HTTP or HTTPS evidence URLs without queries, fragments, credentials or contact values.
4. Check the publisher, freshness and context independently. A matching string in a list of unrelated businesses is insufficient. Place only accepted codes into the right review row's `phone_proof`, separated with `|` for several lines. The codes are tied to the business, exact number, evidence link and day. No code can approve another line or replace a TPS or CTPS check. Never invent an excerpt.
5. Set `review_decision` to Confirmed, Needs check or Conflict. Supply `reviewed_at_utc` as an ISO 8601 timestamp in UTC after completing the checks. Record `next_step` and any `local_evidence`. Leave original fields intact. Unresolved identities stay out of both books. A confirmed business with no proven line may still qualify independently for email. Retain the private review file for any unresolved details.

The default review window is seven calendar days. Changed identity, contact, team or website evidence requires fresh review. If upgrading from version 1.11 or earlier, generate a new review file and recheck prior IDs, preserving the same database. Older decisions lack individual phone evidence. Refresh before using the lists. Existing screening history and exclusions stay in the database.

### Optional information

Use owner, director, staff, decision_maker, enquiries_contact, reputation, activity or location_detail only when relevant and supported by the same business's public evidence. Each value needs a matching field ending in `_source` with a public URL and `_confidence` of High for explicit primary evidence or Medium for credible corroborated evidence. Leave uncertain claims blank. A published enquiries contact is someone the firm identifies for enquiries, never a prediction of who picks up. Do not collect unrelated staff, private details or personal contact information. A short suggested_opener is optional.

Incomplete optional details are left out. They do not change eligibility, scores or priority. The existing area filter, known size limit, active status and no-website rules still apply. Published role names cannot establish employee count. An email-only export excludes telephone evidence, enquiry contact details and the telephone opener.

### 2. Create or update the two workbooks

Once Codex has completed the review, run this command in the project directory.

```sh
uv run leads workbooks --reviewed work/review.csv
```

On first use the Windows starter package saves files to the adjacent `Leads` folder. A standalone installation without workbook_folder defaults to the review folder. Use `--folder work/current` on the first run to choose a different location. The same database remembers that location, the score threshold and review decisions. For your next batch, pass its completed review to the same command. A new decision replaces the previous one for that business ID. A hold withdraws it. Omitted businesses keep their earlier decisions while current.

| File | What it contains |
|---|---|
| Researched.xlsx | One **Phone research** tab for businesses awaiting checks. Screening only. Do not call these numbers. |
| Verified.xlsx | **Phone** for cleared calls and **Email only** for independently eligible email leads. |
| Screening.csv | Each number due for screening once, even when businesses share a number. This is the file to screen. |
| Researched.csv, Verified-Phone.csv and Verified-Email-only.csv | Matching ranked lists with the same rows as the corresponding tabs. |
| Do-Not-Interact.csv | Cumulative business names only. The database preserves exclusions. |
| Contact-updates.csv | A template with a business ID, name and channel for every active contact. Save a copy before filling in results. |
| Contact-History.csv | Every recorded event with its time, channel, outcome, follow-up date and note. The log has no phone or email address columns. |
| Shared-contacts.csv | Businesses affected by a shared or previously contacted destination, including any alternative route or hold. |

Both workbooks are created even when a tab is empty. High starts at 50 by default. Every qualifying Standard row remains. The program reranks each list after every update. Email-only contacts can enter Verified without a screening upload. A business with a pending phone and eligible email stays in Researched until the phone outcome is resolved. An eligible email appears beside a cleared phone on the Phone tab.

### 3. Screen the numbers and return a separate CSV

Preserve the initial zero by importing the phone column as text. Save the returned results separately as `work/checked.csv`. Leave Screening.csv and the other generated files unchanged. Close both Excel workbooks before importing.

| Column | What to put in it |
|---|---|
| phone | The number supplied for screening. The order of the rows can change. |
| screened_at | Actual check date in YYYY-MM-DD or DD/MM/YYYY format |
| tps | clear, listed or unknown |
| ctps | clear, listed or unknown |
| provider | Name of the screening provider |

If your provider supplies a different layout, map its fields to these headers using the provider's definitions. Never infer a clearance from a missing result. The program cannot verify the provider or the accuracy of the results.

After campaign approval, give the return to Codex or run the following command for each new CSV.

```sh
uv run leads workbooks --file work/checked.csv
```

The program refreshes the pair in place on import. It does not monitor folders or submit numbers. The program checks previously confirmed number matches as well as current reviews. The summary counts returns matched to earlier reviews in `historical_rows`. Investigate `outside_batch_rows` for numbers that could not be matched. Never assume a skipped result cleared a number. Blank returns leave prior results intact. The summary includes held_reviews for unresolved decisions in the new review, stale_reviews for expired or older-format decisions, and unlinked_numbers for published lines without a current match. Inspect the counts for unmatched, incomplete and withheld records.

| Current outcome | Where the business goes |
|---|---|
| Both registers clear for a number and all other call checks pass | It leaves Researched and appears once on **Verified → Phone**. |
| Pending, incomplete or unknown checks and no cleared or listed number | It stays in Researched for rechecking while the review is current. |
| Either register confirms a listing, even on an alternate line | Remove every phone. If email qualifies, move to **Verified → Email only**. Otherwise, move to Do Not Interact. |
| No usable phone and email qualifies independently | **Verified → Email only** immediately, with no phone columns or screening details. |
| Review expires, is withdrawn or no longer matches | Withhold the business until a fresh review passes. |

The email checks are separate. A company name ending in Ltd alone is insufficient. The program checks the recorded business type, campaign settings, publication evidence, address rules, mail-domain checks and objections. These checks do not prove an individual mailbox receives messages.

### 4. Keep the lists current

Run `uv run leads workbooks` before using older lists to recheck local evidence without another upload. The default screening window is 28 days and the review window is seven days. A lapsed clearance returns an otherwise eligible business to Researched. Renew expired reviews using current evidence. Never redate old results. Only use the current Verified workbook for outreach decisions.

If a managed file is open or edited, close it or preserve the edits outside the output folder and move the edited file aside. Retry the update. Keep one database and one output folder for both users. Older downloads, copies and original inputs cannot update themselves.

Upgrading from the previous snapshot workflow requires a current completed review to start the pair. Use the existing database to retain restrictions and current clearances. Retire old snapshots. Once a pair exists, `finalize --file` without an output name and `ingest tps --file` also refresh the pair. Use `workbooks` for normal operation.

### 5. Record calls and emails

Both Verified tabs show the contact queue, follow-up date, event count, last outcome, time and the five most recent events. They show New or Follow-up due. Previous contacts leave both active queues until a scheduled follow-up is due. The full log remains in Contact-History.csv, including businesses that have left Verified.

1. Save a **copy** of Contact-updates.csv as work/updates.csv. Leave all generated files unchanged. Each row identifies the business. For an email to a business on Phone, change the channel to email only if its eligible email is on that row.
2. Fill in `outcome` for each contact actually made. Leave unused rows blank in the outcome, follow_up and note columns. Keep each ID and action_key unchanged. The system records the UTC time of entry. Use a brief note of up to 300 characters without contact details or links. Follow-up dates use YYYY-MM-DD. A blank date leaves the business out of future contact queues.
3. Close both workbooks. Ask Codex to import the copy or run `uv run leads workbooks --contacts work/updates.csv`. The program appends events and updates both workbooks. Replaying an unchanged file does not add events. A changed or stale row is rejected. Use a fresh template for the next attempt. After an error check that the import succeeded before working from the files.

| Outcome | When to use it |
|---|---|
| contacted, interested, replied | General outcomes. Add a date for a scheduled follow-up. |
| no_answer, voicemail, callback | Phone only. A callback requires a date. |
| sent | Email sent. |
| won, lost, wrong_number, bounced | Close the current opportunity. These outcomes cannot include a follow-up. Use wrong_number for phone and bounced for email. |

Record an explicit objection through the separate `suppress` command and refresh the pair. A lost opportunity alone does not record an objection.

You can also record one event with `leads mark`. The examples use invented IDs. Replace the dates, IDs and outcomes with actual events. For an existing pair this updates the files immediately.

```sh
uv run leads mark ch:ZZ000001 callback --channel phone --follow-up 2027-01-15 --note "Asked for a morning call"
uv run leads mark ch:ZZ000003 sent --channel email
uv run leads mark ch:ZZ000003 replied --channel email
```

Run `uv run leads workbooks` at the start of each working session. No background service or email tracking is involved. Only logged events count. A due follow-up requires current business, channel and screening checks and the same eligible destination. A new outcome replaces the previous schedule and preserves earlier events. The same business cannot appear as a fresh contact in the other tab. Both operators must use the same database and current files. A spreadsheet cannot prevent simultaneous calls made before either person logs an outcome.

### Shared numbers and late results

When two businesses share a line, the higher ranked eligible business gets it. The other can use a different verified and cleared line, then a separately eligible email, or stay on the shared-contact report. A shared number alone never creates a permanent exclusion. Prior contact with a number also prevents it from appearing as a fresh destination under another ID. The screening CSV contains each due number once.

The default review expires in seven days while a phone clearance can remain current for 28 days. Previously, a correction sent after the review expired could be skipped and an older clearance could reappear on re-review. The program now remembers a fingerprint of each reviewed line and the associated business ID. A current confirmed listing can block calls during the gap. A clear return can be recorded during that period, but a lead cannot re-enter Verified until the business review is current. Unknown or incomplete results remain unresolved.

**Upgrading from 1.12.** Keep the existing LEADS_HOME and the same output location. Install using `uv sync --locked` and run `uv run leads workbooks` if the pair already exists. Version 1.13 rebuilds number associations where the old proof and matching data are still available. It imports the last mark saved by the old version. Earlier overwritten events and skipped screening results cannot be reconstructed from the old database. Before using the lists, re-import any previously skipped provider returns with the actual dates, check unmatched counts and re-screen unresolved lines. Never reuse an older Excel download for outreach.

### How permanent exclusions work

A dated, current `listed` result from either register is enough. The program keeps the newest check for a number. A listing takes precedence over conflicting results on the same day. Older superseded records, unresolved outcomes, and expired checks cannot create a permanent restriction on their own. Keep the provider and date accurate. Once the program records a restriction, a later clear file or expiry cannot reopen that business for calls.

The local database remembers restricted numbers by hash and matches businesses by stable IDs and linked records. This avoids excluding unrelated businesses that share a name. For every restricted business, including eligible email leads, the program removes the phone numbers from its local findings and linked map records. The program also removes the stored phone-source entries. It prevents subsequent imports from restoring those phone fields. The Do Not Interact CSV contains only names. It is a private copy for reference. Editing or deleting it does not change the database. The program skips excluded IDs before individual online checks, independent website review, and future screening exports. Broad source downloads may still include these records.

### Earlier exports

Updates clean restricted contacts from unchanged, tracked exports from version 1.10 in the same database. Cleared businesses also leave tracked research lists. Check `earlier_files_cleaned` and `earlier_files_to_check` and keep flagged files out of use. The program cannot clean untracked copies, provider returns, third-party source data or backups. It does not perform secure disk erasure.

Keep your existing `LEADS_HOME`. Run `uv run leads stats` to see exclusion counts. On upgrade from version 1.9 the database clears phone fields from restricted email leads. For version 1.8, where listed and unknown outcomes were grouped together, supply the original dated results with a current review. A historical unknown alone cannot justify permanent exclusion.

## Website verification

Open the project in Codex and ask for a trade and location. The project instructions assign the web review to Codex. There is no additional search API key. The Python program prepares the checks, records evidence and enforces the result. Codex needs access to web search to perform independent research. The existing source configuration, Companies House refresh and contact approval settings still apply.

A missing website in a map record starts a check. The program compares the business name, trading names, published phone and business email domain with domains already observed in the database. It flags shared numbers and possible name matches. These clues need investigation. A name match alone cannot establish who owns a site.

### How Codex runs a campaign

1. Update the authorised data sources, including both London maps where relevant. Use the existing LEADS_HOME. Run the authorised automated checks. A first `prospects --refresh` can populate the cache and produce an empty working file when no independent reviews have been recorded.
2. Run `uv run leads web-batches --folder work/checks --trade roofing` in a fresh private location. Use the requested trade. Optional `--town` and `--region` select known values. Without a geographic filter, check each trading area. The files contain active contact candidates, including unaudited records, and omit direct phone, email and street-address columns.
3. Codex reviews every pending record, starting with the reported file and rows. Search the name, trading names and area using permitted sources. Investigate domain clues. Compare first-party evidence locally when available. Record the individual findings using the eight fields below.
4. Save the CSV edits, then run `uv run leads web-batches --folder work/checks --apply`. Continue with the indicated unfinished rows. Keep the folder and existing database across sessions. Repeat until every candidate has a decision or a source or quota prevents further checks. Report uncertain cases separately.
5. Repeat the local prospects export with a fresh filename. Follow the individual review and screening handoff above. After the operator returns results, update the pair with `workbooks --file`.

### Resume a campaign

The first command creates one private folder, a manifest and numbered UTF-8 CSV files. The default size of 25 controls the number of rows per file. It never limits the campaign. Use `--size` on creation to change it. Keep this folder out of source control. Run the commands below from the same installation with the same LEADS_HOME. If the original folder is missing, verify the path before starting another queue.

```sh
uv run leads web-batches --folder work/checks
uv run leads web-batches --folder work/checks --apply
```

The first command resumes an existing folder and validates pending edits without importing them. The second saves all valid new decisions together. An invalid decision reports a file and record number and rolls back the import. Fix that row or clear all eight review fields to defer it. Both commands leave the CSV files intact. Keep the original headers, source columns and set of records in each file. Sorting whole rows within their file is safe. File checksums detect accidental edits and do not authenticate a source. Use only your own trusted review folders.

| Progress field | How to use it |
|---|---|
| `next_file`, `next_rows` | Work on these outstanding records. The header is record 1. Match by ID before editing if the file was sorted. |
| `ready`, `applied`, `saved` | Valid entries awaiting import, newly saved entries this time, and folder records with a current database decision. Reapplying the same work adds zero. |
| `candidates`, `decisions`, `remaining` | All active records in the selected scope, current decisions by outcome, and the number still lacking a current decision. Uncertain cases remain on hold even at zero remaining. |
| `removed`, `changed`, `new_pending` | Records no longer in scope, records needing refreshed inputs, and pending records outside the original folder. The program skips removed and outdated rows. |
| `conflicts`, `attention_file`, `attention_rows` | An edited result that disagrees with a current saved decision never overwrites it. Inspect the first file requiring attention and use a fresh targeted review to resolve conflicts. |
| `new_folder_needed` | After saving valid work, start a fresh folder with the same scope to pick up new or changed pending records. Preserve the old edits until reconciled. |

For a single CSV use `uv run leads websites --trade roofing --review-file work/sites.csv` and `uv run leads ingest websites --file work/sites.csv`. Omit `--review-file` for counts. Add `--uncertain-only` to the export to revisit just the unresolved decisions when new evidence is available. Use `--include-reviewed` for a full review including current decisions.

### Local identity comparisons

Pipe approved first-party text into `uv run leads match-site ID --url URL`. To compare several excerpts at once, pipe JSON lines to `uv run leads match-sites`. Each line has three strings named `id`, `url` and `text`. For example, a fictional input line could be

```json
{"id":"ch:ZZ000001","url":"https://example.test/about","text":"Example Roofing Limited works in Leeds."}
```

Each input may contain up to 100,000 characters of text per page and 4,000,000 characters per invocation. Results follow input order and include the record number, ID and match signals. The comparison runs locally, stores no excerpt and makes no review decision. Never send raw phone numbers or email addresses in search queries. A failed match does not establish that a business lacks a website.

### How to record the independent check

| Field | Meaning |
|---|---|
| decision | `found` for a matched independent site, `no_site_found` when a completed search found none, or `uncertain` for incomplete or conflicting evidence |
| identity_match | `name_phone`, `name_postcode`, `name_address`, or `company_number` on a register record. Use `unresolved` only for uncertainty |
| evidence_url | Public page supporting the match. For `found`, use the business's own site. For a negative search, supply the page used to confirm identity. Leave blank only for uncertainty if there is no suitable reference. Avoid credentials, contact details, parameters and tracking links |
| name_location_checked, trading_names_checked, clues_resolved | Enter `yes` for each completed check. All three must be yes for a negative finding. A failed request, ambiguous name, conflict or unresolved domain requires follow-up |
| checked_on | UTC date in YYYY-MM-DD format. The current review window uses ttl.negative, seven calendar days by default |
| review_note | Give a specific explanation in 12–400 characters. Omit personal details, numbers, email addresses and URLs |

The program checks the structure and currency of evidence. The reviewer is responsible for its accuracy. A fresh `no_site_found` result must agree with any automated finding. The directory process below can supply a documented manual check when there is no automated audit. Blocked, parked, broken, expired, retired, unconfirmed, conflicting and unchecked results cannot qualify. Social profiles require separate domain checks. The independent review never creates a screening result. Score thresholds and team preferences are unchanged.

## Private Python first pass

Use this for an operator review pilot in Greater London. It saves advertised links in a separate queue in the existing database and keeps provisional files in a private working folder. It does not import leads or update research, screening, calling or contact files.

1. Make a UTF-8 `pages.csv` with columns `file,url,captured`. Each row names an authorised local HTML file relative to the manifest, the exact public results URL and the capture date in YYYY-MM-DD format. Supported layouts are TrustATrader, Yellowtom, Southern Trades and Local Trades UK. All pages now defer advertised links automatically. The legacy `unlinked_only` flag identifies old skips for backfill. This tool does not download or scrape directories.
2. Prepare the private search handoff. Keep the same folder and manifest on resumption.

   ```powershell
   uv run --locked python -m leadgen.cli first-pass --manifest work/pilot/pages.csv --folder work/pilot --offline --format jsonl
   ```

   The parser reads the name, trade, area and telephone link within one listing. It checks for collisions across all input pages before saving `batch-0001.jsonl` and subsequent batches of 25. Change `--size` to set the batch size. Existing identical businesses, previous contacts and restricted entries are withheld. Ambiguous identities and conflicting lines go to review. Use the batch count in `summary.jsonl` for the current run.
3. The command queues checks in `requests.jsonl`. It has no built-in search subscription. Use an authorised search service separately. Each job has `id`, `kind` and `query`. Search `name` jobs by name and location. Exact `phone` jobs contain a quoted published number. Keep these private unless the operator has expressly authorised that search for the run. Never submit a full lead record. Record any website URLs visible in approved TrustATrader profile responses in `links`. Rerun the command to move those businesses into the deferred queue without following the advertised sites. Discard obsolete outstanding requests when resuming. Leave unavailable checks pending.
4. Save each service batch under `results/` in a new UTF-8 JSON Lines file. Preserve the three job fields. Add `service`, `checked` (YYYY-MM-DD), `status` (`ok`, `failed` or `uncertain`) and `hits`, an array of title and URL objects with keys `title` and `url`. Include `phone_match` when the line appears in a result. For a successful search with explicitly zero results, use an empty array and `empty_confirmed` set to true. Never use that flag for a timeout, blocked page or missing response. For a profile or link the first hit must reference the requested URL. Include an array of discovered website URLs in `links`, even when empty. Newer checks supersede older checks, with later filenames winning same-day ties. Save only short titles, URLs and match indicators. Keep raw text out of the handoff.
5. Rerun with a fresh workbook filename. The default limit of 100 applies only to Provisional. All holds are on Review queue. Click the directory and evidence links and enter verdicts and corrections in the blank columns. Every row is DO NOT CALL. A provisional finding is limited to these checks and requires human verification. Nothing here clears a line for contact.

   Use `--name-first` throughout a staged run. Complete a substantial batch of name-and-area jobs and regenerate `requests.jsonl`. Python defers ambiguous or incomplete results and releases exact-phone jobs only for candidates whose initial checks are complete. The handoff can also contain first checks for untouched candidates. Process the phone jobs before choosing the next name batch. Use smaller batches near the workbook target. Keep saved evidence in `results/` so repeated jobs can be reused while current. Add `--reuse-results FOLDER` for each previous first-pass folder whose dated evidence should also be considered. Count first-pass searches from submitted results and phone searches avoided from `search-stops.jsonl`.

   ```powershell
   uv run --locked python -m leadgen.cli first-pass --manifest work/pilot/pages.csv --folder work/pilot --workbook Pilot.xlsx --limit 100 --offline --format jsonl
   ```

Optional `saved.jsonl` in the pilot folder carries dated previous review records. Match by `profile`, `number` and `name` together. Supply `checked`, `outcome`, `note`, and any supported `line_checked`, `website`, `links`, `queries` and `hits`. The negative evidence lifetime applies to searches, prior checks and captures. The program preserves previous exclusions and sends specific unresolved findings for review. Follow the separate directory workflow below only when individual research and import are requested.

## Website Links to Check Later

The queue belongs to the operator database and persists across runs and working folders. Each business keeps its dated directory pages, exact profiles, trade, area, published lines and advertised URLs. It also keeps ambiguous website matches, conflicting details and incomplete search results with their queries, references, reasons and any remaining jobs. A displayed domain without a protocol is saved as an HTTPS candidate. No site is opened during collection. The matching rules require a normalized name together with a matching published line, profile or non-directory domain. Review possible branches, shared lines and conflicting addresses individually.

The first pass leaves initial jobs available until results come back. With an ambiguous result or an attempted but incomplete check, it defers the case and drops its outstanding jobs from the discovery handoff. Use `--defer-incomplete` when ending a discovery run to also defer missing initial results. Use `--exclude-previous FOLDER` with a fresh working folder to skip that run's delivered selection. Only on request, start a review batch and use its `saved_evidence` and `checks` fields to resume. Ambiguous URLs appear in the checks without being treated as directory-advertised websites. If a fresh search reveals a confirmed site absent from those checks, record it under `other_website` with the same destination, access, ownership and reason fields.

Use the following commands for totals, a private view or a historical backfill. Backfill replays only linked cards on manifest rows originally flagged `unlinked_only=1`. Replaying the same capture is safe. The workbook is a dated view of the outstanding queue. It is never read back as proof or clearance. Keep it private and use a fresh filename for the next copy.

```powershell
uv run --locked python -m leadgen.cli website-links --offline
uv run --locked python -m leadgen.cli website-links --snapshot work/links/Queue.xlsx --offline
uv run --locked python -m leadgen.cli website-links --backfill work/pilot/pages.csv --offline
uv run --locked python -m leadgen.cli website-links --backfill-checks work/pilot --offline
```

### Only on request for a review

1. Start with the oldest deferred entries. `--inspect` uses Leaflume's ordinary online permissions, allowed hosts, redirect and robots controls. It saves the observed destination and identity signals where accessible. It cannot approve ownership. Omit it for a local handoff. Where automatic access is unavailable, use individually permitted public evidence or record a hold. Do not change permissions. Add `--held` to revisit holds separately.

   ```powershell
   uv run --locked python -m leadgen.cli website-links --batch work/links/batch-01.jsonl --size 25 --inspect
   ```

2. Work on the private JSON Lines file. Preserve each ID, revision and advertised URL. For each check record `destination` (final clean public URL), `access` (`opened`, `blocked`, `failed`, `parked` or `unresolved`), `ownership` (`business`, `other`, `directory`, `social` or `uncertain`) and a specific `reason`. Check the name and contact details, postcode or registration on the destination. A similar name alone does not establish ownership. Do not retain excerpts or write contacts in notes.
3. Set the top-level `checked_on` to the UTC review date, give a specific `reason` and set `outcome` to `found` for a confirmed business site, `held` for an unresolved finding or `no_site_found` after resolving all links and completing independent website checks. Leave untouched outcomes blank. With `no_site_found`, complete the nested `directory` fields using the rules below, including the business status, service coverage, dated searches, trading names, evidence URL and match basis. Select a published line from the same source. Use the normal map ID process for a verified Overture match. No email or call permission is inferred.
4. Apply completed rows. Reapplying skips completed or changed revisions. Failed validation stays on hold with a reason. A new batch automatically skips applied outcomes. Resume an unfinished batch from its saved file. Use `--prospects` alone to recreate the current individual review handoff under a fresh filename if interrupted.

   ```powershell
   uv run --locked python -m leadgen.cli website-links --apply work/links/batch-01.jsonl --prospects work/links/review-01.csv --offline
   ```

5. Successfully imported records are `awaiting_review` until individual identity confirmation, current per-line proof from `match-phones`, ranking and the standard workbook update. Complete the review CSV as for any other directory lead. Run `uv run --locked python -m leadgen.cli workbooks --reviewed work/links/review-01.csv --offline` after review. The queue records `exported` only on a successful managed update with the matching DO NOT CALL line in research and a blank screening row. Reconcile outstanding counts, holds and unchanged exports. Never send data to a screening provider.

## Offline directory research

Use one private UTF-8 CSV per batch. Keep the original for rechecks. Use this exact header and quote fields that contain commas.

```csv
business,company_number,company_type,company_status,register_url,listing_url,trading_names,town,region,postcode,trade,coverage_url,coverage_note,phones,emails,decision,identity_match,evidence_url,name_location_checked,trading_names_checked,clues_resolved,checked_on,review_note,missing_evidence
```

- Verify the business name and `active` status. When using a matched Companies House identity, provide the registered name, eight-character company number (keep leading zeros), registered type and overview URL. For phone research without a matched registration, leave `company_number` and `register_url` blank and use the supported legal form or `unconfirmed`. Supply a published business phone and a public listing that clearly establishes identity, trade, service area and the line. Use the original public listing for `listing_url`, the supporting page for `coverage_url`, and a specific 12–400 character coverage note. Use a trade key from trades.toml. A registered office alone cannot establish local service. Postcode is optional except for a postcode match.
- Separate multiple trading names, published UK phones or published emails with `|` within their fields. Use only permitted business contacts. Keep contact details out of notes and URLs. Use clean public URLs without tracking. The original TrustMark firm URL may include its canonical id parameter.
- Follow the website fields above. Record the names, locations, findings and domain checks in the review note. Use “no business website found in the checks performed” only after resolving every clue. For incomplete research use `uncertain` and give precise outstanding checks in `missing_evidence`. Leave unsupported values blank. Record an attributed website as `found` with the site URL and match basis.
- For a verified Overture match, append an optional `map_id` column and use the ID from the contact-free map review. Include the confirmed full postcode and matching published phone. The importer requires the names, full postcode, trade and phone to agree and rejects reassignment of an already-linked map record.

```powershell
uv run --locked python -m leadgen.cli ingest directory --file work/research.csv --report work/decisions.csv --offline
uv run --locked python -m leadgen.cli prospects --trade roofing --region London --out work/review.csv --offline
```

The report lists each input record and its outcome. Keep held and excluded evidence in the private source CSV with this report. Correct the source and reimport with a new report filename. The command reuses the company ID, checks existing evidence and restrictions, and skips identical submissions. Reconcile alternate listings for one company before updating its original listing. A current correction that puts the same company and listing on hold or excludes it withdraws its previous manual qualification. Refresh the workbooks after changes.

Imported records still require the individual identity review in the prospects CSV. Use `match-phones` on a current source for each line. When the original listing clearly identifies the trade, area and line, use that same URL for both `listing_url` and `coverage_url`. Otherwise use an independent source on another domain. Only enter returned proofs after checking attribution. Run `uv run --locked python -m leadgen.cli workbooks --reviewed work/review.csv --offline` after review. Manual evidence supplies neither MX checks nor contact permission. Pending lines stay marked DO NOT CALL. No screening results are created.

Changes to identity, linked records, contact details, recorded domains or map versions can invalidate a review. Use `leads explain ID` to inspect the reference. The review date, decision and match basis are available in the ranked files. Retained records follow the existing purge process. Store private review files separately and remove them in line with your retention policy.

## London discovery

For a live Greater London campaign, ask Codex to load both maps and check the trade you want. Codex runs these steps after you configure online access and a public contact URL. The example uses roofing.

```sh
uv run leads ingest osm --region London --latest
uv run leads ingest overture --region London --latest
uv run leads coverage --trade roofing
```

The map downloads use no Companies House API key. A live Companies House refresh still uses the operator's key. An offline run reuses the existing database. Keep the same LEADS_HOME during upgrades so the project retains its opt-outs. Run `uv sync --locked` after upgrading.

**What the figures mean.** In the [London test](BENCHMARKS.md), 418 roofing listings had a UK number and no entry in the website field. Of 415 distinct numbers, 376 occurred once on an open listing with no overlap in the imported OpenStreetMap records. A blank website field still needs a separate web search. The count measures entries worth checking. It says nothing about permission to call.

**Review file.** Use a new private CSV filename to examine candidate businesses without exporting their telephone numbers, emails or street addresses.

```sh
uv run leads coverage --trade roofing --review-file work/roofing-map-review.csv
```

The optional file includes open and unknown listings without a recorded website that have a phone or email. The file flags shared numbers, website or closure conflicts, overlaps and missing status. Review those flags separately and check for duplicates. The coverage counts are aggregate source statistics before opt-outs and campaign criteria. The review file applies local suppression. Protect the file as business names may identify individuals. Use `leads ranked` for the checked contact routes.

**How it works.** The importer reads the [Overture catalogue](https://stac.overturemaps.org/catalog.json), selects the relevant Places partitions and reads sections of the public GeoParquet files. It checks point coordinates against Greater London administrative relation 175342 from the local Geofabrik map. It stages a full regional scan before replacing the previous Overture records in a transaction. An unchanged release reuses the earlier import. A later release retires missing or closed listings, clears affected audits and retains objections. Budget defaults are 96 Overture requests per run and 192 per UTC day. Allow disk space for temporary Parquet files. The test transferred about 124 MB of Overture data in addition to the map used for the boundary.

**Source handling.** The 13 mapped trades use primary categories. Overture has separate IDs starting with `ov:` and retains its release, source credits, upstream confidence and category under `sources.map_evidence`. The existing map contact table holds both providers. `leads stats` counts each separately. Only a matching registered company can supply corporate subscriber status. An open listing is a research signal. Check that the firm is still active. A standalone record with unknown status stays in research until current activity can be supported. An unresolved conflicting website or closure blocks the no-site campaign. Shared numbers require a duplicate check. Trade categories, source confidence and staff figures never set a quota for High leads.

Keep [Overture attribution and source notices](https://docs.overturemaps.org/attribution/) with applicable data. The London boundary uses © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Read [COMPLIANCE.md](COMPLIANCE.md) before use or transfer. This package includes source code, aggregate test results and synthetic fixtures. It contains no live map download or lead database.

## Greater London OpenStreetMap import

Ask Codex to import the Greater London map. On an authorised online London campaign, the project instructions also tell Codex to do this before ranking. Once `online = true` and a valid public `LEADS_CONTACT_URL` are configured, Codex runs one command in the installed project.

```sh
uv run leads ingest osm --region London --latest
```

The command downloads [Geofabrik’s Greater London extract](https://download.geofabrik.de/europe/united-kingdom/england/greater-london.html), checks it against the published MD5 over HTTPS, then loads named businesses matching the configured trade tags into the local database. It keeps the previous download if a transfer or checksum fails. It reuses the verified file for 24 hours and checks for a new checksum after that. Unchanged data can be reused without fetching the map again. Use `--dry-run` to plan without writing files. Offline searches use records already imported on that computer.

No Companies House API key or phone screening file is needed for this import. A later campaign still needs separate eligibility checks. The extract may include boundary overlaps. Confirm the trading area and check for a website separately. The ZIP includes the importer and synthetic tests. Each installation keeps its own data.

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the [Open Database Licence](https://opendatacommons.org/licenses/odbl/1-0/).

## Optional CSV export for a broader cleared campaign

Open the leadgen directory in Codex with the supplied AGENTS.md. When upgrading, preserve any other project rules, the existing approved LEADS_HOME and its opt-out records. The application adds a workforce table to an existing database on startup. Keep the demo database separate.

After configuring data sources, completing both website checks and obtaining current contact clearances, run the following for all eligible cached results.

```sh
uv run leads ranked --trade roofing --near LS1 --radius 15 --out roofers.csv
```

Use a fresh output name for each run. Add --refresh to perform approved live checks first. Inspect the summary and any partial flags. Audits have per-run limits. Reuse cached work for subsequent batches. The export itself has no row or minimum-score cutoff.

| Working file | Who appears |
|---|---|
| roofers.csv | Every eligible business with a cleared phone, including those with a permitted email |
| roofers-email-only.csv | An eligible email without a usable phone. The export omits all telephone fields. |
| roofers-review.csv | The combined review queue, with route, rank, evidence fields and no direct contact columns |

- Match the requested trade and geography, active status and exclusions. Main-list numbers require clear TPS and CTPS results less than 28 days old by default. Import licensed results before expecting a populated call list. The summary counts pending screening separately, including firms routed to email. Postal contact alone never qualifies. The two contact files cannot overlap. Omit --channel to keep both routes.
- Include only businesses for which no independent website was found. Social-only leads require a separate candidate-domain check. Missing checks, blocked requests, uncertain ownership, dead links, parked domains and existing sites do not qualify. Recheck alternative trading names. An empty website column alone is insufficient.
- The ordinary Companies House register import supplies neither a phone book nor reliable team counts. For businesses without a site, coverage depends on published contact tags in the permitted local OSM data or other existing valid evidence. A Companies House key alone cannot populate a call list.
- Prefer smaller local operators across the full size range. The default cap for known headcounts is 20, configurable with max_employees. Headcount changes neither points nor priority. Record local work and standing only when supported by evidence.
- Rank separately for each route by score descending. For equal scores, smaller documented teams come first. Unknown headcounts and reported zeros follow the positive counts within that score group. The ID settles remaining ties. An accounts figure of zero does not establish how many owners work in the business.
- High starts at 50/100, configurable via --high-score. There is no High quota. A no-site finding plus a cleared contact totals 50. A two-person firm and a 15-person firm with the same evidence both get 50 and the same High label. The two-person firm appears first.
- The ranked command produces the three working CSVs above. For the two current Excel workbooks, use `workbooks`. The CLI never calls an AI service or sends messages. General find and export are broader research tools. The next phone and email queues also apply the no-site and size checks.

## Employee evidence

First import the register and relevant OSM records. Supply a dated CSV as in fixtures/team.csv, a supported local Companies House filing, or an official accounts ZIP. The importer uses the most recent available evidence. The account period end is recorded separately from the import date. A reported count takes precedence over an accounts average for the same date.

```sh
uv run leads ingest team --file teams.csv
uv run leads ingest team --file accounts.zip
uv run leads explain ch:ZZ000001 --format jsonl
```

The CSV header is `id,employees,as_of,source`. Supply a known ch:, osm: or ov: ID, a non-negative whole count, YYYY-MM-DD and a traceable non-personal source reference. Do not include contact details or secret links. Never infer staffing from officer counts or a company size classification. The importer links evidence on matched OSM aliases as well.

The optional accounts reader supports well-formed, top-level XML and inline XBRL documents up to 8 MB each, with Companies House identifiers and unambiguous, unscaled whole employee counts. It skips unsupported or nested documents and missing IDs. It does not download accounts or use a paid data provider. An annual average can be stale or differ from today's workforce. Review the date and the basis before relying on it.

References checked 13 December 2026 include the [Companies House accounts product and reuse guidance](https://www.gov.uk/guidance/companies-house-data-products), [official accounts files](https://download.companieshouse.gov.uk/en_accountsdata.html), [HMRC identifier schemes](https://www.gov.uk/government/publications/xbrl-tagging-context-entity-identifiers/xbrl-tagging-context-entity-identifiers) and [FRC tagging guidance, UKSEF 2025 v2.1](https://media.frc.org.uk/documents/UKSEF_2025_Tagging_Guide_v2.1.pdf#page=18).

## Five-minute offline demo

Use a temporary test home to keep fictional data out of the working database. In a new PowerShell session set `$env:LEADS_HOME = Join-Path $env:TEMP ([guid]::NewGuid().ToString())` before running the demo and close that session when done.

Install [uv](https://docs.astral.sh/uv/) and use Python 3.12 or later with SQLite FTS5. Extract the ZIP and open a terminal inside the leadgen directory. Installing packages initially requires access to the package registry. The demo itself works offline.

```sh
uv sync --locked
uv run leads doctor
uv run leads ingest ch-bulk --file fixtures/companies.csv
uv run leads ingest geo --file fixtures/geo.csv
uv run leads find --trade roofing --near LS1 --radius 15 --limit 30
uv run leads explain ch:ZZ000001 --format jsonl
```

Use `uv run leads` anywhere this guide says `leads`, or activate the environment with `source .venv/bin/activate` on macOS/Linux or `.venv\Scripts\Activate.ps1` in PowerShell. With Windows-layout.txt present, the default working home is the sibling Private folder. A standalone project without this marker defaults to its current directory. Use a separate approved home for real records so fixtures cannot enter live exports. The bundled Windows edition needs no environment changes. For a custom data home, in PowerShell set `$env:LEADS_HOME = "$HOME\leaflume-live"`. In a POSIX shell use `export LEADS_HOME="$HOME/leaflume-live"`. Create the directory and keep that setting for future sessions, including suppression and purge jobs.

For a one-command illustration of the email use case, run `uv run python benchmarks/shortlist.py`. It temporarily creates 30 matched synthetic companies with mocked DNS results and reserved .test role addresses, runs the CLI and removes the database. No credentials or outbound requests are used. The ordinary demo above has no website checks, so blank contacts and the neutral review angle are expected.

## Configure real research

1. Windows starter users already have these files in Private. Only for a fresh standalone installation, copy `.env.example` to `.env` and `config.example.toml` to `config.toml` in the working home. Protect them with OS permissions. Relative configuration paths resolve against this home. Paths supplied directly on the command line resolve against the shell directory.
2. For live Companies House REST checks, set CH_API_KEY in the local .env with one [Companies House REST key](https://developer.company-information.service.gov.uk/). Set LEADS_CONTACT_URL to an actual public HTTPS page identifying Leaflume and offering a working contact and opt-out route. The crawler identifies itself as LeaflumeResearch/1.0 with that URL. Do not paste keys into commands, logs or chat.
3. Review data rights and the campaign assessment, then set `online = true` for network access. Leave `lia_approved = false` until the operator has checked subscriber identity, lawful basis, notices, objections and screening. Without approval every contact route is withheld. Corporate classification and MX checks cannot establish ownership of a particular mailbox.
4. Set `permitted_domains` to the exact business hostnames for which the operator has reviewed automated access and reuse terms. The www variant is treated as equivalent. No wildcards. An existing domain without approval is restricted. Approval never overrides robots rules or a block. DNS discovery alone cannot verify site ownership.
5. Optional PageSpeed needs PSI_API_KEY in .env and a positive `psi_shortlist`, for example 5. Review Google terms and disclosure first. Leave `allow_named` and `ni_licensed` false unless separately reviewed. The Google Places budget is fixed at zero.
6. Run `leads doctor`. It reports readiness flags, versions, remaining daily caps, snapshot date and incomplete imports without exposing keys. Review the data before enabling email, phone or post. Keep access restricted even when output is filtered.

## Ingest and refresh

```sh
leads ingest ch-bulk --latest --dry-run
leads ingest ch-bulk --latest
leads ingest osm --region UK --file united-kingdom-latest.osm.pbf
leads sync ch-new --trade roofing
leads find --trade roofing --near LS1 --radius 15 --channel email --site no_site --uncontacted --limit 30 --format tsv --fields id,name,town,score,angle,email
```

**Companies House.** Refresh on a monthly cadence or more frequently if appropriate. The official product guide now describes a daily register. The downloader tries dated official ZIP paths for today, yesterday, the first of the month and the previous month-end. It does not scrape the website. If those paths miss, download the current single-file ZIP from the official product page and run `leads ingest ch-bulk --file snapshot.zip --complete`. A full import needs several GB for SQLite, extraction, WAL and indexes. Start with 10 GB of free space plus room for OSM. On constrained machines set POLARS_MAX_THREADS to 4 before the first import.

Use --complete only with the **entire** register. Official BasicCompanyDataAsOneFile names imply it. A completed full refresh updates changed rows and deactivates missing companies within snapshot scope. A partial CSV import only upserts. Keep a dated YYYY-MM-DD filename for a historical snapshot. Without a date the import uses today. A content fingerprint prevents a completed file being imported twice. Resume an interrupted import with the same file and flags. Queries stop during an incomplete company import. Refreshing still reads the whole source file to identify changes.

**Daily gaps.** Online find checks active new incorporations by relevant SIC codes since the last sync or snapshot, defaulting to a week when neither exists. The explicit sync accepts --since YYYY-MM-DD, --trade and --location. Completed date windows are cached. Newly filed, late-indexed or changed records can require a later snapshot. `leads show ID --refresh` requests a profile subject to cache life. Officers require --officers and retain only current names and roles from the first response page. Leave this off unless necessary.

**Geography.** Postcode areas and districts and town text work locally. Radius is straight-line miles around a postcode or outcode, never driving distance. Online lookups batch up to 100 postcodes. For larger areas preload a licensed CSV using `leads ingest geo --file geo.csv`. Follow fixtures/geo.csv including its source column and centre row. A cold radius search may need many UK postcode batches. Reuse the same database after a cap. Missing geography can affect coverage, particularly counties, trading addresses and unincorporated businesses. Northern Ireland commercial postcode lookup and BT coordinate imports stay off pending a suitable licence.

**OpenStreetMap.** Use the automatic Greater London command above or load an authorised .osm.pbf or .osm file locally with --file. UK, GB and all process the supplied extract. Other region names match place tags, postal district or an extract filename prefix. Bounding boxes take west,south,east,north and cover nodes with coordinates. Named regions can retain ways and relations with address tags. OSM imports update encountered objects. They do not infer deletion from the absence of an object in a regional extract. Check stale records and maintain an appropriate refresh and retention policy. No Overpass queries are made.

**Phone screening.** Use `leads workbooks --file work/checked.csv` for the reviewed batch. For a standalone import of licensed, dated results, use `leads ingest tps --file checks.csv`. Follow fixtures/screening.csv. That file is synthetic and deliberately unsuitable for live clearance. Call eligibility requires both registers to be clear and current. The CLI cannot validate the provider's licence or the truth of a file. No provider subscription or paid lookup is enabled.

## How to interpret results

- Candidate selection combines up to four SIC codes, indexed name words, OSM tags and previous inferences. Active businesses are filtered against account classes and chain exclusions. Edit copies of the packaged data/trades.toml and data/exclusions.toml via trades_file and exclusions_file to change the 16 starting trades. Recheck broad codes such as 43999. Classification is a heuristic.
- Matching looks for a company number and name or a unique high-confidence combination of name, postcode or distance, phones and domains. Unmatched OSM records are treated as individuals. A registered office can be an accountant's address.
- Discovery checks an OSM link first, otherwise normalised domain candidates. A company number, or the name plus postcode, published phone or address, is needed to confirm ownership. Unconfirmed links produce no website contacts. No-site findings cover the candidates tested and cannot prove absence. Social and retired hosting links are classified without collecting content there.
- For permitted websites the crawler checks robots.txt and reads at most the home page and a linked same-host contact page. It uses one active audit per registrable domain, up to 48 concurrent leads by default, a 10-second request timeout, a 2 MB HTML cap, bounded redirects and one retry for transient errors. Unsupported content, access controls, blocked robots and unsafe redirects prevent collection. HTML bytes measure the document only. JavaScript is not run.
- The audit records reachability, HTTPS, redirects, viewport, HTML size, time, CMS signals, footer year, contact affordances, local schema, metadata and ageing indicators. Default scoring awards 40 for no site, 35 for a broken or social-only presence, 20 for missing mobile support, 15 for absent HTTPS and 10 each for slow, dated, recently incorporated or reachable. The total is capped at 100. A review angle avoids inventing a fault.
- The contact filter is applied again on each query. Only published details from matched OSM or confirmed sites are candidates. Email requires a permitted subscriber, syntax and DNS MX. There is no SMTP probing. A channel decision is a screening aid. Confirm all conditions before any manual contact.
- `leads explain ID --format jsonl` shows reason codes and evidence. Each source entry gives type, URL or local reference, and UTC time. The fields index maps results to source entries, including decisions and observations. Use `leads brief ID` for four lines and a summary. Incorporation age can differ from actual years of trading.

## Limits, recovery and retention

Every command supports --dry-run for a no-write plan. The plan estimates conservative request ceilings based on configured budgets and job scope. It does not promise the exact number of cache misses, redirects or retries. Built-in paid API spend is £0. External screening licences, optional provider charges and infrastructure costs are outside that estimate. See config.example.toml for the editable per-run and UTC-day limits. Keep all operations for one key on one database. The local limiter cannot see usage in other installations.

Companies House reservations use a rolling 600 per five minutes ceiling, persisted pauses, remaining and reset headers, Retry-After and 429 handling. The default run cap is 500. API jobs checkpoint completed pages. Bulk files and OSM checkpoint batches. Individual site results are cached as completed. On interruption rerun the same command. In-flight requests and partially downloaded archives may need to be repeated. Avoid concurrent writers, especially during objections, imports or exports.

| Cached evidence | Default validity |
|---|---:|
| Companies House profiles and optional officers | 30 days |
| Confirmed site audits and PageSpeed | 30 days |
| DNS and negative website findings | 7 days |
| Postcode data | 90 days |
| Robots rules | 1 day |

The default store is .leads/leads.sqlite with WAL and a JSON-lines activity log alongside it. Exports are point-in-time copies and should use fresh filenames. A repeat destination replaces the older file. Large offline exports sort via temporary SQLite storage. Protect temporary storage too. No daemon is installed. Schedule `leads purge --older-than 365d` in the same working home, for example once a week, and separately manage backups, downloaded source files, old exports and contacted leads. Suppressions are permanent in this database. Preserve them when restoring or migrating. See the compliance guide before live use.

## Official sources and terms

Checked **13 December 2026**. The date identifies the public documentation revision where the provider publishes no API version. Review current terms, applicable licences and site-specific restrictions again before production. The links below document the source decisions. They do not establish permission for every downstream use.

| Source and version | Documentation and implementation |
|---|---|
| Companies House Free Company Data Product, single-file CSV snapshot dated 2026-12-13 | [Product guide](https://www.gov.uk/guidance/companies-house-data-products), [official download](https://download.companieshouse.gov.uk/en_output.html), [personal information charter](https://www.gov.uk/government/organisations/companies-house/about/personal-information-charter) and [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/). Review exclusions for personal information and third-party rights. Reusers have independent obligations. |
| Companies House condensed UK SIC 2007 | [Current filing codes](https://resources.companieshouse.gov.uk/sic/). The trade table uses the five-digit filing codes. Several specialisms share broad codes and need additional evidence. |
| Companies House Public Data REST API, unversioned endpoints | [Developer guidelines](https://developer.company-information.service.gov.uk/developer-guidelines/), [advanced company search](https://developer-specs.company-information.service.gov.uk/companies-house-public-data-api/reference/search/advanced-company-search), [profile](https://developer-specs.company-information.service.gov.uk/companies-house-public-data-api/reference/company-profile/company-profile) and [officers](https://developer-specs.company-information.service.gov.uk/companies-house-public-data-api/reference/officers/list). HTTP Basic uses a single key as username and an empty password. |
| Postcodes.io, public unversioned API | [Bulk postcode lookup](https://postcodes.io/docs/api/bulk-postcode-lookup/), [outcode lookup](https://postcodes.io/docs/outcode/lookup/) and [data licences](https://api.postcodes.io/docs/licences/). Great Britain and Northern Ireland have different terms. Commercial use of BT data requires an appropriate LPS licence. |
| OpenStreetMap, ODbL 1.0, local PBF or XML | [Geofabrik UK extracts](https://download.geofabrik.de/europe/united-kingdom.html), [copyright](https://www.openstreetmap.org/copyright), [craft](https://wiki.openstreetmap.org/wiki/Key:craft), [shop](https://wiki.openstreetmap.org/wiki/Key:shop) and [office](https://wiki.openstreetmap.org/wiki/Key:office). Tags vary by contributor and area. Review attribution, share-alike and database obligations before any public use or onward distribution. |
| First-party HTTP and robots | [Robots exclusion protocol, RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html). The operator must review each site's terms before permitting its hostname. No directory, search, social or map-page scraping. |
| PageSpeed Insights v5 | [runPagespeed](https://developers.google.com/speed/docs/insights/v5/reference/pagespeedapi/runpagespeed) and [Google API terms](https://developers.google.com/terms). Optional mobile performance field only, shortlisted confirmed sites and a configurable rate cap. |
| Google Places API (New), disabled | [Places policies](https://developers.google.com/maps/documentation/places/web-service/policies) and [Maps Platform terms](https://cloud.google.com/maps-platform/terms). Persistent enrichment and export of contact details are outside this implementation. The place-ID exception does not supply reusable contact data. No Places requests or field masks are sent. |
| TPS and CTPS, local screening CSV v1 | [ICO live-call guidance](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/guidance-on-direct-marketing-using-live-calls/what-are-the-rules-on-live-direct-marketing-calls/) and [B2B marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/). Provider terms depend on the operator's contract. |

Keep the applicable credit notices with derived outputs. The CLI prints an OSM credit on relevant summaries. When exporting, include the attribution with the file and check what the chosen source edition requires.

- Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/) where applicable.
- © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), licensed under the [Open Database Licence 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- For postcode information use the [provider's current credit statements](https://api.postcodes.io/docs/licences/) for Ordnance Survey, Royal Mail, National Statistics and NRS, including the correct edition year and any additional licence-specific wording.

## Verification

```sh
uv run pytest -q
uv run ruff check
uv run mypy --strict src tests benchmarks
uv run python benchmarks/audit.py
uv run python benchmarks/batches.py
```

Tests block socket connections and DNS, use recorded synthetic inputs and mock HTTP responses. See the benchmarks for the separate real register import, timings and token-count procedure. The full suite does not require an API key.

## Installation proof

On 14 December 2026 a fresh local Git clone was installed with `uv sync --locked`, then the virtual environment was activated and LEADS_HOME pointed at an empty temporary directory. No key, enabled channel, OSM contact or pre-existing database was present. Each command below was run with piped stdout. The coordinates include the LS1 district centre. Stdout from the final find contained **30 data rows and one summary, 1,364 tokens** using o200k_base, including the last newline. The command text is excluded from that count.

```sh
leads doctor
```

```text
{"version":"1.13.0","python":"3.12.16","sqlite":"3.55.0","wal":"wal","fts5":true,"trades":16,"ch_key":"required_for_live","psi_key":false,"contact_url":false,"online":false,"lia":false,"places":"disabled","daily_remaining":{"ch":3000,"postcodes":1500,"bulk":8,"overture":192,"psi":50,"dns":50000,"web":12000,"places":0},"snapshot":"none","pending_bulk":false}
# 1 shown / 1 matched / 0 new / cache 0% / 0.33s / api ch=0 psi=0
```

```sh
leads ingest ch-bulk --file fixtures/companies.csv
```

```text
{"rows":37,"skipped":0,"changed":37,"cached":false,"linked":0}
# 1 shown / 1 matched / 0 new / cache 0% / 0.59s / api ch=0 psi=0
```

```sh
leads ingest geo --file fixtures/geo.csv
```

```text
{"postcodes":4}
# 1 shown / 1 matched / 0 new / cache 0% / 0.08s / api ch=0 psi=0
```

```sh
leads find --trade roofing --near LS1 --radius 15 --limit 30
```

```text
{"id":"ch:ZZ000001","name":"Demo Roof 01","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000002","name":"Demo Roof 02","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000003","name":"Demo Roof 03","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000004","name":"Demo Roof 04","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000005","name":"Demo Roof 05","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000006","name":"Demo Roof 06","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000007","name":"Demo Roof 07","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000008","name":"Demo Roof 08","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000009","name":"Demo Roof 09","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000010","name":"Demo Roof 10","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000011","name":"Demo Roof 11","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000012","name":"Demo Roof 12","trade":"roofing","town":"Leeds","score":10,"angle":"new_business","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000013","name":"Demo Roof 13","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000014","name":"Demo Roof 14","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000015","name":"Demo Roof 15","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000016","name":"Demo Roof 16","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000017","name":"Demo Roof 17","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000018","name":"Demo Roof 18","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000019","name":"Demo Roof 19","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000020","name":"Demo Roof 20","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000021","name":"Demo Roof 21","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000022","name":"Demo Roof 22","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000023","name":"Demo Roof 23","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000024","name":"Demo Roof 24","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000025","name":"Demo Roof 25","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000026","name":"Demo Roof 26","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000027","name":"Demo Roof 27","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000028","name":"Demo Roof 28","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000029","name":"Demo Roof 29","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
{"id":"ch:ZZ000030","name":"Demo Roof 30","trade":"roofing","town":"Leeds","score":0,"angle":"review","channels":"","website":"","phone":"","email":""}
# 30 shown / 30 matched / 0 new / cache 0% / 0.09s / api ch=0 psi=0
```

Recount with `leads find --trade roofing --near LS1 --radius 15 --limit 30 | python benchmarks/tokens.py`. Timing, dates, scores and token counts may vary on a later run.
