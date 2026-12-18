# Benchmarks for Leaflume

## Version 1.13 contact and screening regression tests

Offline tests used synthetic businesses, including seven sharing four lines. Each cleared number appeared once. Two businesses used an eligible email and one stayed on the shared-contact report. Tests also covered an expired review followed by a newer listing and replay of an older clearance, late positive and uncertain results, migrated marks, contact file replay, callback dates, mixed-channel history and rollback after a malformed update. These tests do not validate any live provider.

## Version 1.12 business and number evidence

Offline cases use synthetic entries. They check a correct name and number, a similar name, the wrong phone, an ambiguous entry, a registered number, expired evidence, a code transferred between businesses and an unverified older clearance. Other cases cover independent email eligibility, preservation of public references, review upgrades and missing optional details. They test matching and exports. Evaluating a live source still requires individual review.

## Version 1.11 workbook updates

Offline tests used eight fictional businesses. Seven started in Researched and one went straight to Email only. The first partial return left three pending, two on Phone, two on Email only and one on Do Not Interact. Replaying it produced the same counts. A later return cleared the remaining three. A subsequent listing moved one Phone record to Email only. Additional tests covered changed reviews, new batches, expiry, manually edited files and rollback after an interrupted replacement.

## Version 1.10 phone removal

On 14 December 2026 offline tests used fictional businesses to verify erasure of phone values and phone-source entries from local findings and linked map records, followed by reinsertion attempts. A current review remained usable after removing a number, while changing the email invalidated it. Tests also inspected worksheet XML and CSV headers, verified removal from earlier calling lists, checked that edits are preserved and flagged, and tested migration of a restricted email lead.

## Version 1.9 permanent exclusions

On 14 December 2026 the offline tests in `tests/test_restrictions.py` checked both registers using synthetic records. The three-business example included two firms that each had a listed number and a second cleared line. One retained an eligible email and one went to Do Not Interact. Only the third business appeared on Phone. No restricted or alternate number appeared in the new Excel file or any delivered CSV.

Repeat runs covered ordinary result expiry, same-day conflicts, obsolete results, malformed returns, linked map IDs, same-name businesses, a retention purge, reimport and a mocked online refresh. The excluded business generated no individual website request after reimport.

## Version 1.8 screening returns and Excel files

On 14 December 2026 the offline tests in `tests/test_finalize.py` processed a fictional batch of 501 cleared businesses from a reversed CSV. The Excel Phone tab held all 71 High and 430 Standard entries in rank order. A separate mixed batch of 12 confirmed businesses produced two phone leads, five email-only leads and five withheld businesses. Both workbook tabs were checked against the corresponding CSVs.

The tests cover listed, unknown, incomplete, expired and missing checks, same-day conflicts, a newer result, an alternate number, suppression after export, changed businesses, review holds, leading zeroes, rejected unrelated numbers, empty tabs and protection against overwriting files. No live register or screening provider was queried.

## Version 1.7 research before screening

On 14 December 2026 the offline tests in `tests/test_prospects.py` exercised 1,100 fictional businesses with no TPS or CTPS records. The draft preserved all 1,100, with 157 High and 943 Standard at the default threshold. Synthetic confirmations produced 1,100 private research rows and 1,100 distinct screening numbers. The screening table remained empty. The mock reviews are only test inputs.

A separate eight-record test held back a blank decision, a conflict and an uncertain decision. Five confirmed records appeared in the private file. The simulated results contained one current double clearance, one TPS listing, one CTPS listing, one unknown and one expired clearance. A separately cleared record without a confirmed review stayed outside the campaign. With operator approval only the single eligible number appeared in the reviewed calling list. Two businesses qualified separately by email. Other tests covered changed details, expired audits, duplicate numbers, re-screening, suppressions, a simulated London map refresh without a register key and a review with no automatic audit.

A separate read of a private copy of the earlier London roofing research found 37 independent no-site findings without current automated checks. The cached prospects run reported all 37 as awaiting automated checks. No phone numbers were released. No live marketing, screening provider calls or new external campaign checks were performed. The package contains no campaign data or credentials.

## Version 1.6 resumable website checks

On 14 December 2026, an offline run on a private copy of the London test database identified 4,694 candidates across trades. The broader review queue includes map records still awaiting checks on identity and conflicting data. Fifteen had existing decisions from the 1.5 test. The 4,679 outstanding records filled 188 files of up to 25 rows. Every row and field matched the original single-file queue in order. No ID occurred twice. Reopening the folder gave the same counts and resume point.

In a second copy, we replayed the 15 existing decisions against the 436 original roofing candidates using the ID and identity key. The first save recorded 15 decisions. Repeating it added zero. The 421 remaining rows matched the original outstanding roofing queue. The 12 uncertainties are held separately. This repeated earlier evidence without conducting any new web checks, screening or outreach. These are research counts and do not establish contact eligibility.

For a reproducible workload run `uv run python benchmarks/batches.py`. It builds and removes a separate fictional database. In one run, 5,000 synthetic candidates filled 200 files. Preparation took 0.75 seconds. Saving 75 simulated reviews took 0.67 seconds and resuming took 0.67 seconds. Saving the remaining 4,925 took 0.91 seconds. Replaying the finished folder added zero entries in 0.82 seconds. All 5,000 eligible IDs appeared once in the final test ranking, with 714 High and 4,286 Standard. These timings measure local file and database work only. They exclude external research, model time, fixture generation and export.

## Version 1.5 website checks

On 14 December 2026, the local check covered all 3,922 numbers in the prior single-listing open group. It found 66 records with one or more domain clues from other local records or business email domains. A clue alone never confirms a website. The full review queue was larger because it included other map records and cases still needing identity checks.

A separate web check used 15 of the 376 roofing entries. The test sorted the stable IDs by SHA-256 and used the first 15. It checked the name, area and trading variants. One website was matched by business name and listed phone. Two searches found no matching standalone website. Twelve cases were held for unresolved identity, trading status, geography or website evidence. No result established contact eligibility. These counts measure a small test and cannot be extrapolated to the remaining records. No one was contacted.

The test used local, private copies of the prior London import. No user credentials, contact approvals or screening results were added. The release archive includes no live lead records. Overture and OpenStreetMap source details are below.

## Version 1.4 Greater London discovery

On 13 December 2026 the test used [Overture Maps Places](https://docs.overturemaps.org/guides/places/) release 2026-11-18.0 and the 12 December London OpenStreetMap extract below. The London administrative boundary contained 694,014 place records. An independent scan and the packaged importer gave the same roofing counts. The importer test replayed the original public catalogue and Parquet responses locally. It used the verified boundary extract. A second run reused the imported release.

### Where the numbers came from

| Trade | Listings | With phone | Phone and no site listed | Distinct numbers in that group | Open, single listing | Unknown, single listing |
|---|---:|---:|---:|---:|---:|---:|
| Electrical | 3,156 | 2,916 | 1,159 | 1,148 | 1,032 | 25 |
| Plumbing | 2,906 | 2,767 | 1,153 | 1,136 | 1,025 | 31 |
| Painting | 1,204 | 1,137 | 475 | 472 | 427 | 10 |
| Roofing | 1,540 | 1,470 | 418 | 415 | 376 | 15 |
| Building | 1,509 | 1,459 | 378 | 378 | 336 | 0 |
| Joinery | 1,156 | 1,104 | 317 | 313 | 256 | 20 |
| Handyman | 496 | 463 | 206 | 199 | 162 | 13 |
| Plastering | 258 | 252 | 125 | 125 | 116 | 0 |
| Flooring | 532 | 515 | 81 | 81 | 73 | 0 |
| Fencing and paving | 222 | 212 | 66 | 63 | 49 | 4 |
| Tiling | 178 | 171 | 51 | 51 | 45 | 0 |
| Landscaping | 387 | 382 | 43 | 43 | 21 | 17 |
| Kitchens | 112 | 110 | 5 | 5 | 4 | 0 |
| All mapped trades | 13,656 | 12,958 | 4,477 | 4,420 | 3,922 | 135 |

The first column of counts includes named records with open or missing status in the mapped categories. The last two columns count UK numbers associated with just one record across the London scan. That record had no website in its website field. The number was absent from all 654 imported OpenStreetMap trade records. Unknown refers to operating status. Totals use distinct numbers across trades, so column sums may differ from the total. Coverage varies by place and trade. The importer has no dedicated category for glazing, scaffolding or loft conversions. These can still use the other sources.

### Roofing checks

Of 418 listings with a number and an empty website field, 402 were marked open. These had 399 different numbers. Of those, 376 appeared once across the scan and had no overlap with the local OSM trade database. Another 15 distinct numbers passed the same comparison on records with unknown status. The other numbers remain available for review. Possible duplication, shared numbers and contradicting records need investigation.

This is a coverage test. It does not verify current operation, site absence, company size, number ownership, contact eligibility or sales potential. No leads were contacted. Counts precede screening, suppression, independent website checks and Codex review.

Source credits are detailed in the [Overture attribution guide](https://docs.overturemaps.org/attribution/). The administrative boundary uses © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. The archive contains aggregate statistics only for this test.

## Version 1.3 Greater London map coverage

On 13 December 2026 the [Geofabrik Greater London snapshot](https://download.geofabrik.de/europe/united-kingdom/england/greater-london/greater-london-261212.osm.pbf) dated 12 December at 21:21:21 UTC passed the published checksum. Importing the file into an empty database matched 654 named records across the configured trade tags. A second import used the cache. The database integrity check passed.

| Map records | Total | With a phone | With a phone and no website recorded |
|---|---:|---:|---:|
| All matching trade tags | 654 | 190 | 48 |
| Roofer tag only | 12 | 6 | 2 |

These are map entries. They do not establish business identity, coverage of all traders, site absence, staff count or eligibility to call. The test used no Companies House key, live screening or outbound contact. The data source is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. The release contains no live map file or contact database.

## Version 1.2 phone and email routing

On 13 December 2026 the 150 offline tests included a synthetic 500-company routing case. It returned 397 businesses with eligible phone numbers and 52 with email only. The other 51 had no usable route. All 449 exported IDs appeared once in the contact-free review queue. Another 1,100-row test checked sorting across database batches. Tests cover equal-score ordering across the full range of staff counts, a stronger score outranking a smaller firm, reported zero and the 20-employee ceiling, missing size, missing and expired screening, website exclusions, social profile checks, suppression, joined sources, supported tagged filings and invalid evidence.

These cases exercise software behaviour on invented data. They do not predict conversion rates, prove website absence or estimate the fraction of UK firms that will qualify. The workbook and individual review remain separate Codex tasks. No live contact details or licensed screening results are included.

## Version 1.1 ranked export (historical)

The 13 December 2026 offline test used 500 eligible fictional companies and five excluded cases covering a lack of cleared channels, dissolution, dormancy, an excluded chain and suppression. The same eligible set was exported at each boundary.

| High begins at | High | Standard | Total |
|---:|---:|---:|---:|
| 10 | 500 | 0 | 500 |
| 45 | 214 | 286 | 500 |
| 50 (default) | 71 | 429 | 500 |
| 51 | 0 | 500 | 500 |

The test also checked 1,100 eligible records across two processing batches, zero eligible phone results and a 250-row email filter with a simulated refresh. The master and contact-free working CSVs had identical IDs and order. The tests cover the software exports. Individual Codex verification and the final Excel workbook run separately when a campaign is requested. Version 1.1 passed 142 offline tests. Run `uv run pytest tests/test_ranked.py -q` for the nine ranking cases.

## Version 1.0 baseline

Measured 13 December 2026 on a Linux workspace with Python 3.12.16, SQLite 3.53.1, Polars 1.44.2 and uv 0.13.13. The workspace had about 9.7 GiB available memory and a 20 GB filesystem. Performance depends on processor, disk, caches, source mix and access permissions. The machine was not a physical laptop.

## Register and search

| Workload | Measurement | Interpretation |
|---|---:|---|
| Complete register, empty SQLite database | 147.58 s | Includes file hash, ZIP decompression, parsing, inserts, FTS5 and indexes. Excludes download. |
| Imported rows | 5,696,487 | Two malformed fragments were skipped by identifier or name validation. |
| Peak resident memory | 3,123,140 KiB | Four Polars threads, Linux process high-water mark |
| SQLite after import | 2,006,814,720 bytes | Excludes source ZIP and temporary storage |
| Kent roofing, first invocation in final series | 2.372 s | 331 matches, top 20 returned |
| Warm repeats with interpreter startup | 1.037 s and 0.961 s | Both under the two-second target |
| Earlier cold and warm series | 3.980 s, 1.081 s, 1.337 s | 333 matches before final trade weighting changes |

The search used the real register, no network, no OSM or commercial screening data and no preloaded website audits. It filters registered county data, which may be missing or different from the trading location. These counts describe candidate businesses, without an assertion that their websites are poor or that they may be contacted. The first run of each series is process-cold. OS disk caches were not forcibly cleared. The CLI's cache percentage tracks enrichment lookups, so an offline register-only result can show 0% even when SQLite pages are hot.

The [Companies House file](https://download.companieshouse.gov.uk/BasicCompanyDataAsOneFile-2026-12-13.zip) occupied 493,139,254 compressed bytes and contained a 2,807,330,602-byte CSV. Its SHA-256 was `02c12b60cb45662e64b2ccf553238d5c006148082630f1c60fd77ac850a5ab26`. Use a current authorised snapshot if the dated link has rotated. No register data is bundled.

## Website audits

| Input | Wall time | Equivalent throughput |
|---|---:|---:|
| 500 independent mock sites, empty cache | 2.183 s | 13,745 sites/minute |
| Same test after packaging changes | 1.945 s | 15,426 sites/minute |

The harness runs the application's fetch, robots, parsing, ownership, contact, MX, budget and SQLite audit path. It simulates 1,500 HTTP responses at 50 ms each and 1,000 DNS responses at 5 ms each, with 48 concurrent tasks. Every site has a known URL, synthetic linked contact page and valid matching number. The figures are extrapolated from a short test. They exclude public internet latency, TLS handshakes, discovery permutations, crawl delays, rate-limit waits, PageSpeed and real failures.

**The live 500-site target remains unverified.** No set of 500 approved domains was available. A live run needs at least 100 completed sites per minute to meet five minutes. Test only with sites cleared for automated access. Check actual completions and errors before extrapolating. Do not increase the rate to bypass restrictions.

## Agent output

The counts below use tiktoken 0.14.0 with o200k_base on piped UTF-8 text, including headers where present, the summary and final newline. Examples are synthetic.

| Output | Rows | Tokens |
|---|---:|---:|
| Default JSONL for LS1 within 15 miles | 20 | 924 |
| Exact installation proof, same fields | 30 | 1,364 |
| Same search with id, name, score and channels in TSV | 30 | 428 |
| IDs only | 30 | 212 |
| Brief for the first company, including summary | 1 | 82 |
| Cached role-email shortlist with no site found, six TSV fields | 30 | 771 |

The last case preloads simulated OSM and DNS evidence in an isolated temporary database and exercises the real CLI. The contact gate is enabled only for those invented businesses. The first five examples use the register and coordinate fixtures with contact output disabled. Token counts vary with dates, text lengths, field selection, encoding and timings. For a tight budget request narrow TSV fields or IDs. The CLI enforces a row limit and does not silently truncate individual records.

## Repeat locally

Use the virtual environment from the README. Keep the full register test in a dedicated, approved working directory. Set POLARS_MAX_THREADS to 4 before import to replicate the thread count. Measure wall time around `leads ingest ch-bulk --file snapshot.zip --complete` on a fresh database. The recorded ingest measurement times the Python ingest function itself, so command startup adds a small amount.

```sh
python benchmarks/county.py
python benchmarks/audit.py
python benchmarks/shortlist.py | python benchmarks/tokens.py
```

The county script prints only timings and aggregate counts from the configured database. The other two workloads are synthetic. First use of the optional tokenizer may download its public vocabulary. Token counting processes text locally. Pytest never downloads the vocabulary. Use the README fixture database to reproduce the base result.

```sh
leads find --trade roofing --near LS1 --radius 15 --limit 30 | python benchmarks/tokens.py
```

A clean local clone installed with `uv sync` and left the lockfile unchanged. All 133 offline tests passed, including 1,201 simulated Companies House reservations, blocked and eligible contact cases, cache reuse, a 30-company mock shortlist, suppression and refresh checks. Ruff and strict mypy passed across application, tests and benchmarks. No authenticated external API or paid service was exercised in those tests.
