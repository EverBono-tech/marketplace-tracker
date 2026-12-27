# Contributing

This repo is maintained by two contributors (Ever and a friend). Read [AGENTS.md](AGENTS.md) and [STATUS.md](STATUS.md) before starting work. Keep changes small, readable, source-neutral, and easy to review.

## Two-Contributor Workflow

- **Claim separate issues:** Before coding, assign/claim distinct issues so you are not editing the same files concurrently.
- **Review PRs before merging:** Open a PR for every meaningful change and wait for the other contributor to review before merging to `main`. Do not merge unresolved concurrent edits.
- **Keep personal data out of the repo:** Never commit real listings, personal CSVs, local databases, seller/contact details, real home ZIP codes, GPS coordinates, API credentials, or local machine paths.

## Branch & PR Steps

1. Run `git status` and pull the latest `main` before starting.
2. Create an issue-scoped branch: `git checkout -b feat/<issue-slug>` or `fix/<issue-slug>`. Never wipe, reset, force-push, or overwrite the other contributor's branch.
3. Make a focused change with tests covering the new behavior or bug fix.
4. Run the test suite:
   ```bash
   python -m unittest discover -s tests -v
   ```
   If you edit `marketplace_tracker/web/app.js`, also check syntax (if Node is installed):
   ```bash
   node --check marketplace_tracker/web/app.js
   ```
5. In the **same PR** as meaningful work, update [STATUS.md](STATUS.md) and add a short dated entry to [BUILD_LOG.md](BUILD_LOG.md) (no local paths, private settings, or stale claims).
6. Open a PR summarizing what changed, how you verified it, and any open decisions. Wait for the other contributor's review before merging.

## Data & Privacy Rules

- **Never commit real listings or personal data.** Keep local databases and personal imports inside `data/` or prefixed with `local_` (both ignored by `.gitignore`).
- **Fixtures must be fictional.** Use `*.example.test` URLs and omit seller names, phone numbers, email addresses, street addresses, and coordinates.
- **No unauthorized integrations.** Do not add scrapers, browser automation against marketplaces, login flows, cookies, or credential handling. Future source adapters should be documented, authorized, and optional.
- **No third-party runtime dependencies or remote calls** without both contributors agreeing first.

## Good Boundaries for Parallel Work

- `marketplace_tracker/parser.py` & `tests/test_parser.py` — new import formats, date/currency edge cases.
- `marketplace_tracker/db.py` & `tests/test_db_and_digest.py` — queries, export helpers, schema migrations.
- `marketplace_tracker/web/` — UI improvements and accessibility (keep DOM safe with `textContent` / `el()`, no `innerHTML` with user data).
- `marketplace_tracker/digest.py` — digest filters, grouping, or saved digest snapshots.
