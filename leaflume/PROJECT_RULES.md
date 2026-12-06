# Leaflume research rules (authoritative detail — read only the section you need)

## 1. Qualification (ALL required)
1 Target trade (builders, extensions, lofts, kitchens, bathrooms, renovation, landscaping, gardening, roofing,
  carpentry/joinery, painting/decorating, plumbing/heating, electrical, plastering, tiling, flooring, bricklaying,
  driveways/paving, fencing, other residential trades).
2 Independent UK business (sole traders, Ltds, partnerships; ~1-20 staff). Not franchise / national chain.
3 website_status = NO_WEBSITE_FOUND after reasonable checks.
4 Public UK business phone; 5 exact phone source URL; 6 identity+location corroborated by 2nd independent source URL.
7 Not duplicate. 8 Not large/franchise. 9 No credible evidence of permanent closure.
Optional: email (+source URL if kept), contact name, CH number, reviews, dated activity. NO 12-month activity rule.

## 2. Website check (most important)
Statuses: NO_WEBSITE_FOUND | WEBSITE_FOUND | WEBSITE_CHECK_INCONCLUSIVE | WEBSITE_CHECK_BLOCKED.
Checks: listing website field; search "name town"; "name trade"; phone number; inspect plausible matches.
Independent site of ANY quality/host (wix, wordpress.com, godaddy, one-page, outdated) => WEBSITE_FOUND, stop.
NOT websites: Facebook, Instagram, Google Business, Checkatrade, MyBuilder, Yell, TrustATrader, Rated People,
Bark, Nextdoor, Companies House, other directories/aggregators.
Broken/expired domain: investigate; if domain still registered to business and serving their content => FOUND;
if unresolvable, record and mark INCONCLUSIVE unless clearly dead and no other site.
Record at least two distinct searches (name and location, name and trade), relevant results, URLs and date. Use the
phone for ambiguous identities when appropriate. Search failures => BLOCKED/INCONCLUSIVE, never NO_WEBSITE_FOUND.
Keep inherited records with undocumented checks in the verification queue. Preserve their original evidence.

## 3. Reason codes
QUALIFIED DUPLICATE WEBSITE_FOUND PHONE_MISSING PHONE_SOURCE_MISSING SECOND_SOURCE_MISSING
WEBSITE_INCONCLUSIVE SOURCE_BLOCKED OUT_OF_SCOPE PERMANENTLY_CLOSED

## 4. Geography (leaflume.py GEO tables, by postcode district)
P1 Richmond, Kew, Twickenham, Teddington, Ham, Petersham, Kingston, Hampton(+Hill), St Margarets, immediate SW London/Surrey.
P2 Chiswick, Brentford, Hounslow, Isleworth, Barnes, Mortlake, East Sheen, Wimbledon, Putney, Fulham, Roehampton,
   New Malden, Surbiton, Tolworth, Chessington, Sutton, Esher, Epsom and neighbours.
P3 rest of Greater London. P4 Surrey, Berks, Bucks, Herts, Kent, Essex. P5 rest of UK.
Expand only when the earlier stage is reasonably exhausted (diminishing new qualifiers). Record actual location.

## 5. Sources
Use permitted access only; no CAPTCHA/login/paywall/anti-bot bypass; no paid services without approval.
Registry: `sources` table. Overture Maps = discovery. Web search = website check + corroboration.

## 6. Screening & compliance
Exports: out/Leaflume_TPS_CTPS_Upload.{csv,xlsx,txt} (header `Telephone`, national digits, unique, no DNC)
+ out/Leaflume_Screening_Mapping.csv (internal only). TPS/CTPS default PENDING. Call eligibility BLOCKED unless
screened OK, not expired (28 days), no DNC, no TPS/CTPS hit. Never fabricate results/certificates.
Import results: `python leaflume.py screening-import RESULTS_FILE --batch ID [--certificate PDF]`.

## 7. Completion
Exactly 1,000 QUALIFIED unique businesses with evidence; validated exports. Then write Leaflume_Master_1000_Leads.xlsx.
