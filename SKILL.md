---
name: ai-startup-funding-and-credits-directory
description: Maintain and query a machine-readable directory of official startup cloud credits, AI API programs, non-dilutive Grants.gov opportunities, and community free-tier lists.
---

# ai-startup-funding-and-credits-directory

Read zero-credential startup credit, grant, and free-tier catalogs from `index.json` and formula-safe `catalog.csv`, or refresh them from official keyless Grants.gov and GitHub Search API endpoints using Python stdlib only.

## Guardrails
- Never fabricate dollar amounts, credit caps, or deadlines; verify live eligibility and terms directly on each official program page.
- Neutralize formula-leading CSV cells via `csv_formula_prefixes` in `config/directory_grid.json` before writing `catalog.csv`.
- Preserve cached entries with `stale_preserved` when an upstream API request fails instead of silently dropping records.
- Read `GITHUB_TOKEN` only from the environment when higher GitHub API rate limits are needed; never embed tokens in files.

## Workflow
1. Query the committed dataset offline via `index.json` (structured JSON) or `catalog.csv` (spreadsheet-safe export).
2. Inspect or tune query limits, minimum stars, request delay, and Grants.gov search terms in `config/directory_grid.json`.
3. Rebuild `index.json`, `catalog.csv`, and `README.md` with: `python3 scripts/update_index.py` (calls `scripts/grants_gov_client.py` for `api.grants.gov/v1/api/search2`).
4. Run the updater unit tests: `python3 -m pytest -q tests/test_updater.py`.
5. Pair opportunity discovery with `startup-credits-and-application-skills` before drafting any cited application.
