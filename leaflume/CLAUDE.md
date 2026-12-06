# Leaflume lead research

Goal: **1,000 qualifying UK trade businesses with NO independent website** (total, not additional).
Leaflume sells first websites only. Research + database prep only: never call, email, text, upload to screening services or buy anything.

## Hard rules (detail: PROJECT_RULES.md)
- Any independent website (any quality, free host, one-pager) = exclude. Social/directory-only is fine.
- Website status must be NO_WEBSITE_FOUND to qualify. Errors/blocked searches are never evidence of no website.
- Mandatory: target trade, independent (no franchise/national), public UK phone + exact source URL,
  identity+location corroborated by a 2nd independent source URL, not duplicate, not closed.
- Optional (never block): email, contact name, Companies House, reviews, dated activity.
- Never invent/guess contact data. TPS/CTPS default PENDING; nothing is "ready to call" until screened.
- Geographic order: P1 Richmond/Kingston + immediate surrounds -> P2 neighbours -> P3 rest of London -> P4 home counties -> P5 rest of UK.

## Token efficiency
- Python + SQLite do everything deterministic (`leaflume.py`). Only website checks / corroboration need a model.
- Website checks: batch ~15 candidates per Haiku subagent (`website-check-agent`), results -> `staging/*.jsonl`, then `python leaflume.py apply`.
- Query the DB; never load whole spreadsheets or DB into context.

## Files
- `leaflume.py` CLI (status | import | discover | precheck | batch | apply | export | screening-import | test)
- `data/Leaflume_Research.db` authoritative DB. `out/` exports. `staging/` agent results. `screening_audit/` evidence.
- `STATE.md` (auto, read first), `DECISIONS.md`, `PROJECT_RULES.md`, `README.md`.

## Resume
1. `python leaflume.py status`  2. `python leaflume.py batch --priority N --n 15` (use the stage from STATE.md)
3. run website-check-agent on it  4. `python leaflume.py apply`  5. `python leaflume.py export`

## Compact Instructions
Preserve: qualified count/1000, strict no-website rule, mandatory criteria above, current geo stage,
blockers, current task, paths above, next action. Before compacting: `python leaflume.py apply && python leaflume.py export` (updates STATE.md).
