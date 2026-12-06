# Decisions (settled — reopen only with new evidence)

- 2026-12-06 Existing independent websites always exclude, regardless of quality/host.
- 2026-12-06 Email, contact name, dated trading activity, Companies House: optional.
- 2026-12-06 Sole traders eligible. Local areas prioritised (P1..P5, see leaflume.py GEO).
- 2026-12-06 Latest master = OneDrive/Leaflume_500_New_No_Website_Leads_Interim.xlsx (139 leads, Sources sheet has URLs).
  The Downloads CSV is the same 139 rows without sources. Originals never modified.
- 2026-12-06 OneDrive/Leaflume_500_Lead_Contact_List.xlsx = 500 businesses WITH websites -> imported as EXCLUDED (dedup only).
- 2026-12-06 Earlier website-free sets also imported: batch_2 (50) and Downloads/Leaflume_London_Lead_Research.xlsx (13 + queue + excluded).
- 2026-12-06 Discovery source: Overture Maps Places (open data, CDLA-Permissive-2.0 / ODbL / Apache sources; commercial use OK with attribution).
  Pulled via DuckDB from public S3. Phone source URL = explore.overturemaps.org place link (as in prior research).
- 2026-12-06 Not used for automated extraction: Yell, Checkatrade, MyBuilder, TrustATrader, Google Maps (ToS forbid scraping).
  They may be cited as corroboration URLs when found via normal web search.
- 2026-12-06 Deterministic pre-check: custom-domain email whose domain serves a web page => WEBSITE_FOUND.
- 2026-12-06 Website check + 2nd-source corroboration done together by Haiku subagent using WebSearch, batches of ~15.
- 2026-12-06 Screening export excludes DNC numbers; one-to-many mapping kept when distinct businesses share a number.
- 2026-12-06 Pre-check also tries name-slug domains (.co.uk/.com/.uk); a live site matching name or phone => WEBSITE_FOUND.
  Rare false exclusions accepted (safe direction). P1+P2 run: 341/1557 rejected without any model call.
- 2026-12-06 Discovery and phone-source steps are deterministic (Overture); no discovery/contact agents needed.
- 2026-12-06 Agent NO_WEBSITE_FOUND needs >=2 searches (name+town, phone) or it is downgraded to INCONCLUSIVE in apply.
- 2026-12-06 Phone-number web searches matched 0/110 candidates; replaced by name+trade+district query.
- 2026-12-06 Within a geo stage, batch order: CH-corroborated, then Microsoft/Meta/Foursquare-sourced (25% yield vs 11% BrightQuery-only), then confidence.
- 2026-12-06 QC1 (12 random new leads, Sonnet): 10 PASS, 2 UNSURE, 0 website fails. HaMuch "/near/" radius pages and search
  URLs no longer count as second sources. LL-005960, LL-006294 returned to queue.
- 2026-12-06 Correction: on 218 P2 checks, source type did not predict yield (BQ-only 15%, rich 9%). Ordering kept but no longer relied on. Overall agent yield ~12%.
- 2026-12-06 Codex recovered this workspace from the ZIP and made a checked SQLite backup before applying changes.
  The 204 inherited qualifying flags matched the workbook. The 139-row original and other workbooks remain intact.
  Inherited flags with missing search records cannot enter Screening Leads until documented checks are available.
- 2026-12-06 Stage 1 Overture rerun at the original confidence cutoff added zero records. A lower-cutoff pass
  added 47 raw candidates, held to the same qualification standard. Manual profile searches uncovered additional
  Feltham and Teddington candidates. Repeat earlier searches only when a changed query or distinct source can add evidence.
- 2026-12-06 P1's initial Overture pool, lower-confidence pass and manual source trials showed diminishing returns.
  Continue through P2 with the unresolved P1 records retained. An Environment Agency register trial corroborated
  local landscaping identities, but still needed a separate public source for the phone and returned about one lead in eight.
- 2026-12-06 The inherited Overture `layers=place` parameter disabled the current place layer. Explorer's
  `mode=inspect&feature=places.place.<GERS ID>` links work for the tested feature. The supplied November Parquet
  confirmed exact phone and postcode for all 199 checked inherited map-phone rows. Prefer a corroborated direct public
  phone listing when the Explorer pin conflicts with the operating address.
- 2026-12-06 Screening exports keep a batch-specific archive. Each changed mapping has its own batch ID.
  Provider reference confirms single-column CSV, TXT and Excel support:
  https://www.tpsservices.co.uk/tps-services-for-businesses/how-screening-works.aspx
