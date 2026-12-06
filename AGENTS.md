# Leaflume

Reach exactly 1,000 unique qualifying UK residential construction and home-improvement businesses in total. The primary deliverable is the SQLite research database and validated interim or final exports.

- Follow [PROJECT_RULES.md](PROJECT_RULES.md). Require an eligible independent UK business, valid publicly listed UK phone with exact source URL, identity and actual location corroborated by an independent second public source, no credible closure, and no duplicate. Email and dated activity are optional. Keep any email with its exact source.
- Any independent website excludes, including free and one-page sites. Qualify only recorded `NO_WEBSITE_FOUND` checks. Check name and location, name and trade, profile links and plausible matches. Record queries, evidence and date. Failed or ambiguous checks stay in the queue.
- Finish SW London and nearby Surrey (P1), adjoining areas (P2), the rest of London (P3), Home Counties (P4), then the UK (P5). Retain supported earlier leads throughout the UK.
- Use the SQLite queue, Python, existing source registry and cached evidence first. Batch only unresolved research across lightweight workers with distinct assignments. Stage compact JSONL and let one writer apply changes and export. Use permitted public sources and respect access, reuse and attribution terms.
- Leave screening pending unless genuine TPS/CTPS results exist. Preserve objections and screening audit history. Never call, message, submit screening files or purchase credits.
- Resume from [STATE.md](STATE.md), [DECISIONS.md](DECISIONS.md) and [README.md](README.md). Open `data/Leaflume_Research.db`, inspect `staging/` for unfinished batches, run the existing `leaflume.py` CLI, and refresh `out/` and `STATE.md` at checkpoints. Preserve the original workbooks and `.claude/`.
