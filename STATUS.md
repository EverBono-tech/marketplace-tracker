# Project Status

## Tested Baseline

- **Version:** `0.1.0` (Python 3.10+ stdlib + SQLite + localhost web UI; zero external dependencies)
- **Demo & Fixtures:** Fictional CSV, pasted-listing, manual Facebook capture, synthetic watchlists (`00010`, `00020`), and offline synthetic eBay Browse snapshots (`*.example.test`)
- **Automated Tests:** `24` unittest cases passing (`python -m unittest discover -s tests -v`), JS syntax passing (`node --check marketplace_tracker/web/app.js`)
- **Privacy & Integration Boundaries:** No live scraping, logins, cookies, API credentials, GPS coordinates, or remote calls; `facebook-marketplace` is manual-only (`observed`); `ebay-browse` live calls remain disabled until approved access exists

## Work in Progress / Owner

- **Implementation:** Gemini completed ordinals 1–4 (MVP, ZIP watchlists, contributor handoff, and disclaimers).
- **Independent QA:** Codex passed the local fictional demo and verified the visible banner. See [QA_REPORT.md](QA_REPORT.md) for the pinned snapshot and verification limits.

## Branch / PR

- **Branch:** `main` (unborn branch — no commits yet, no remote configured, no PR opened, no collaborators invited)

## Open Decisions

1. **Multi-watchlist distances:** Keep one `distance_value`/`distance_unit` per listing for now, or add a `watchlist_listing_distances` join table if future live providers return distinct distances per watchlist postal code.
2. **Staleness threshold:** Default `stale_after_minutes` is `1440` (24h); decide whether to derive it from each watchlist's `refresh_interval_minutes`.
3. **Default currency option:** Bare `$80` currently stays `currency unknown`; decide whether to add an optional user/watchlist default currency flag.
4. **License & CI:** Choose a public repo license (e.g., MIT) and decide whether to add a GitHub Actions workflow running `python -m unittest discover -s tests -v` before publishing.
5. **Live eBay enrollment gate:** Agree on env-var-only credential handling and rate-limit budget before implementing approved OAuth access.

## Exact Next Action

1. Review the independent audit in [QA_REPORT.md](QA_REPORT.md) before the initial commit.
2. Choose a license and review open decisions above.
3. Make the initial commit on `main`, create the private or public GitHub remote when approved, then have each contributor claim separate issues on issue-scoped branches.

## Verification

- `python -m unittest discover -s tests -v` -> `Ran 24 tests — OK`
- `node --check marketplace_tracker/web/app.js` -> exit code `0`
- Clean fresh-copy check (32 publishable files only; excluded `.git`, `data/`, caches, `.db`/`.pyc`) -> `24` tests `OK`, `JS_EXIT=0`, `DEMO_EXIT=0`, `META_COUNTS: {'total': 17, 'favorites': 4, 'watching': 3, 'watchlists': 2}`, `DIGEST_TOTALS`: `17` active, `3` nearby confirmed, `13` distance unknown, `4` price drops, `1` other change, `4` watching, `6` sources (`0` stale/error/unsynced), `13` with unknowns; temp copy removed
- **Independent browser check:** All four tabs, Digest sub-tabs, the demo notice at desktop and narrow widths, and the stale/error warning. See the audit for remaining coverage limits.
