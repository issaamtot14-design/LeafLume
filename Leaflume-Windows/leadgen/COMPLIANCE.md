# Leaflume campaign review

This is a working checklist for UK business marketing, not legal advice. Check current ICO guidance and the actual circumstances before the first campaign, before collecting personal data and whenever scope or law changes. Seek qualified advice where the position is unclear. A public record, a valid MX record or a score does not establish permission to contact someone.

## Overture Places and Greater London

Review the [Overture Places guide](https://docs.overturemaps.org/guides/places/) and [attribution page](https://docs.overturemaps.org/attribution/) for the release in use. Keep the release, provider, feature ID, licence, notices and a description of local filtering and changes. Check the [CDLA Permissive 2.0 text](https://cdla.dev/permissive-2-0/), [Apache 2.0 text](https://www.apache.org/licenses/LICENSE-2.0) and any applicable NOTICE files or [CC0 dedication](https://creativecommons.org/publicdomain/zero/1.0/). The boundary and OpenStreetMap extracts use [OpenStreetMap contributor attribution and ODbL](https://www.openstreetmap.org/copyright). Review applicable terms before external distribution. Keep Google Places disabled.

Confirm the identity, trading status and publication of the number before using a record. Suppression, screening and contact controls still apply. Check other listings sharing a number, related domains and alternate trading names before making any no-website claim. The operator supplies current TPS and CTPS results. A map listing cannot confer consent or establish subscriber type. Handle candidate records and review files within the operator's privacy and retention procedures.

## Decide before collection

Leaflume must identify the legal entity acting as controller and document a lawful basis. Research, matching, profiling, storage, disclosure and contact each need consideration. Treat sole traders, named employees, residential addresses and attributable phone numbers as personal data. Check whether the ICO data protection fee applies. Use the smallest practical geographic and sector scope. Evaluate whether the scale, linkage and scoring require a data protection impact assessment. Document why a full-register import would be necessary before using one in production.

Use a separate, access-controlled working home for each approved purpose. Maintain objections across all homes, tools and recipients. Protect the disk, backups, shell history and exports. This application uses ordinary local SQLite, without database encryption. Permissions and administrator access are the operator's responsibility. Check provider agreements, retention, international transfers and disclosure to third parties, including postcode lookups, DNS and optional PageSpeed submissions. Never send a secret, full lead record or personal query string to a testing service.

Leave `lia_approved = false` until an accountable operator signs off. This switch controls the outreach exports and eligible email. The separate reviewed prospects export can contain unscreened business numbers for private screening only. An initial review has no direct contact columns. It does not prevent collection during online research or discharge any transparency duty. Keep unrelated lists, officers, and sensitive or irrelevant personal information out of the workflow.

## Legitimate interests assessment template

Complete one assessment for each materially different use or audience. Retain it separately from the prospect database.

| Record | Complete before approval |
|---|---|
| Owner and scope | [Controller, contact, reviewer, campaign, purpose, start, review date and jurisdictions] |
| Data flow | [Sources, fields, data subjects, recipients, processors, locations and transfers] |
| Purpose test | [Specific legitimate benefit, expected gain, who benefits and what happens without this activity] |
| Necessity test | [Why each field and volume are proportionate, alternatives tried, whether a smaller selection or generic mailbox works] |
| Balancing test | [Reasonable expectations at the source, relationship, risk of home contact, incorrect linking, repeated approaches or distress, vulnerable people and effects on them] |
| Mitigations | [Role inboxes, frequency limit, contact checks, suppression, retention, human review, notice, security and access] |
| Separate PECR test | [Channel, actual subscriber, evidence and objection checks, TPS and CTPS source, date and result, consent if applicable] |
| Transparency | [Collection date, notice deadline, delivery method and record, any exception and its documented legal justification] |
| Assessment | [Remaining risks, DPIA decision, outcome for each purpose and channel, conditions, approver and date] |
| Review | [Review date and triggers such as a new source, objection pattern, policy change or evidence of poor matching] |

If the balancing test fails or a PECR condition is missing, do not proceed on that basis. Legitimate interests cannot replace a requirement for consent.

## Checks immediately before any contact

- **Email.** For ordinary business marketing, the corporate subscriber route can apply to limited companies, PLCs, LLPs and Scottish partnerships. Check who actually subscribes to the mailbox. A register match can be wrong. A worker's personal account remains unsuitable even if the employer is incorporated. Unmatched businesses, sole traders, ordinary non-Scottish partnerships and uncertain types are treated as individual. The CLI provides no individual-consent or soft-opt-in route. It withholds their email. It also withholds common consumer webmail and prefers published role addresses. Named addresses need separate review and an explicit configuration change. MX is a domain check only. Identify the sender, provide a working free opt-out and honour objections.
- **Before screening.** Use the private prospects workflow after individual review. Confirm the research purpose, publication, source terms and handling arrangements. The operator gets the minimum necessary file for screening. Save real results separately. Never use a research export to call anyone. Keep numbers as text and remove obsolete copies under the retention schedule.
- **Live calls.** Check both TPS and CTPS using a licensed, current source and the internal objection list. Require clear results for the same number on both registers. A screening file must have `phone,screened_at,tps,ctps,provider`. The date is YYYY-MM-DD and each status must be clear, listed or unknown. The default freshness window is strictly under 28 days. Shorten it if needed and re-screen before calling if uncertain. This window is an operational limit, no guarantee of permission. Use a displayed valid number, identify the organisation and provide contact details if requested. No automated calls, texts, special regulated sectors or consent overrides.
- **Post.** Confirm a relevant business address and an appropriate lawful basis. Check preferences, objections, home addresses, mail forwarding and agent flags. Do not send to an accountant, registration agent or someone's home solely because their address appears on the register.
- **Accuracy.** Recheck the company, audience, website ownership and current suppression status. Do not assert a site is missing based only on a limited domain search. Never use officer identities as contact data. The tool only records actions and has no sending function.

## First contact and Article 14

For indirectly collected personal data, provide the required privacy information within a reasonable time, at most one month from obtaining it, and earlier if first communication or first disclosure occurs sooner. Document any applicable exception individually. Do not assume public availability provides an exception. Plan for people who will never receive marketing too. The CLI does not issue notices or keep a delivery register.

Adapt the following layered notice and add a conspicuous, separate objection line. Fill in the actual sources from `leads explain ID --format jsonl`, including the correct contact page or OSM entry. A working full notice and a non-web alternative must be available.

> [Legal name] trading as Leaflume obtained your [data categories] from [specific source and date]. We use them to assess whether our website services may be relevant to your business and to contact you about them. We rely on [documented lawful basis and specific interest]. Our privacy notice at [URL] explains retention, sharing and your rights. You can also ask [contact] for a copy.
>
> **You can object to direct marketing at any time. Reply “stop” or contact [working free route] and we will stop.**

The full notice should cover controller and DPO or representative details where relevant, purposes, legal bases and interests, categories, actual sources and whether publicly accessible, recipients, transfers and safeguards, retention, rights and how to exercise them, consent withdrawal if relevant, ICO complaints and any applicable automated decision-making, logic and effects. Describe how lead scoring supports human review.

## Objections, corrections and retention

1. Pause all matching activity for the objector immediately. Record the request, date, scope and handler securely. Do not demand an explanation.
2. Add the most reliable identifiers with `leads suppress --company NUMBER` and separate `--phone`, `--email` or `--domain` calls as appropriate. Avoid suppressing a shared provider's entire domain. Protect the command history. The local list stores hashed identifiers and associated record keys. Treat these as pseudonymous personal data. No removal command is provided.
3. Verify the record is withheld with `leads show ID`. Cancel planned activity, inform authorised recipients and remove active records from existing exports, spreadsheets and other campaigns. Old files cannot be recalled by the CLI. Reapply the suppression list before using a restored backup. A status change to lost is insufficient.
4. Keep only enough information to prevent renewed contact and support the response. Refer access, erasure and correction requests to the controller promptly. Check provenance, correct the underlying records where possible and document the outcome. Never send a marketing follow-up to confirm an objection.
5. Schedule `leads purge --older-than 365d` regularly, or set a shorter reviewed retention period. The age runs from first local ingest. Purges log counts, retain objections and preserve marked records. Decide separate retention for marked records, licensed extracts, original downloads, exports, logs and backups. Review those independently. Re-ingestion from a later snapshot can reintroduce unmarked records, so review continued necessity before refresh.

## ICO references checked 13 December 2026

- [Business-to-business marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/business-to-business-marketing/)
- [Collect information and generate leads](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/direct-marketing-guidance/collect-information-and-generate-leads/)
- [Legitimate interests in practice](https://ico.org.uk/for-organisations/uk-gdpr-guidance-and-resources/lawful-basis/legitimate-interests/how-do-we-apply-legitimate-interests-in-practice/)
- [Rules for live direct marketing calls](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/guidance-on-direct-marketing-using-live-calls/what-are-the-rules-on-live-direct-marketing-calls/)
- [Plan direct marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/direct-marketing-guidance/plan-direct-marketing/)

Read the source and licensing section in README.md before using or distributing any data.
