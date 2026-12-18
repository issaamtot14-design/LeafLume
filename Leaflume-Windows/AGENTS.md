# Leaflume Windows project

Read `leadgen/AGENTS.md`, `leadgen/AGENT_USAGE.md` and `leadgen/README.md` before running a campaign. Run the project commands inside `leadgen`. Treat the user's current task as the scope of authorisation. Setup requests never trigger live research.

The supplied Windows layout defaults to `Private` for settings and the database. Excel and CSV outputs use `Leads`. Preserve both locations. A previously configured LEADS_HOME overrides the portable defaults. Report any conflicting location before using a different database or initiating a campaign. Never replace a live .env, config.toml, database or exclusion list with a template. Do not read or print .env values in chat, commands, diagnostics or logs. The application loads them internally. Keep Private and all real contact data out of source control.

For installation use `uv sync --locked --python 3.12` followed by `uv run --no-sync python check_setup.py` inside `leadgen`. Leave live mode and contact permissions as the operator set them. Do not start searches, make calls, email businesses or send files to a provider as part of setup. A blank API key is valid during setup. Keep tests and demo fixtures in separate temporary data homes.
