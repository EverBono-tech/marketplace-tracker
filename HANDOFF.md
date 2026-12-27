# Handoff — Publishable Demo & Independent Codex QA

**Date:** 2026-12-26  
**Scope:** Same project (no duplicate repo). Added publishable-demo / collaborator governance docs (`AGENTS.md`, `STATUS.md`, `BUILD_LOG.md`), updated `README.md` with exact expected first-screen behavior, updated `CONTRIBUTING.md` for two-contributor issue-scoped PR workflow, audited all publishable files for private/local strings, and verified from a fresh copy containing only proposed publishable files.  
**Git state:** Working tree has uncommitted files on unborn `main`; no remote, no push, no collaborator invites. `data/` and `__pycache__/` remain ignored.

**Audit outcome:** Gemini completed ordinals 1–4. Codex independently passed the local fictional demo, including the visible notice and stale/error warning. See [QA_REPORT.md](QA_REPORT.md) for the pinned input inventory, results, and remaining checks. The owner still needs to decide the code license and approve public release.

## Pre-Audit Publishable File Set (32 files)

- Governance & docs: `.gitignore`, `AGENTS.md`, `BUILD_LOG.md`, `CONTRIBUTING.md`, `HANDOFF.md`, `README.md`, `STATUS.md`, `pyproject.toml`
- Fictional fixtures (`*.example.test`, placeholder ZIPs `00010`/`00020`, no PII/GPS): `fixtures/sample_listings.csv`, `fixtures/sample_listings_update.csv`, `fixtures/sample_paste.txt`, `fixtures/sample_facebook_manual.txt`, `fixtures/synthetic_watchlists.json`, `fixtures/synthetic_ebay_browse.json`
- Package & UI: `marketplace_tracker/__init__.py`, `__main__.py`, `cli.py`, `db.py`, `digest.py`, `models.py`, `parser.py`, `server.py`, `providers/__init__.py`, `providers/base.py`, `providers/ebay_browse.py`, `web/index.html`, `web/styles.css`, `web/app.js`
- Tests: `tests/test_parser.py`, `tests/test_db_and_digest.py`, `tests/test_cli_and_server.py`, `tests/test_watchlists_and_providers.py`

## Fresh-Copy Verification Evidence

1. **Private/local string audit** across all publishable files: zero user/home paths, zero real emails or phone numbers, zero API keys/secrets/tokens, zero real ZIP codes, zero GPS/coordinates. Only fictional RFC-reserved assertions (`fake@example.test`, `555-0100`, `555-0199`) appear inside `tests/test_parser.py` to test PII rejection.
2. **Fresh publishable copy** (32 files copied to an isolated temp directory; no `.git/`, `data/`, `__pycache__/`, `.pyc`, or `.db` files):
   - `python -m unittest discover -s tests -v` -> **`Ran 24 tests in 3.278s — OK`** (`TEST_EXIT=0`)
   - `node --check marketplace_tracker/web/app.js` -> **`JS_EXIT=0`**
   - `python -m marketplace_tracker demo --reset --with-watchlists --since 2026-12-20` -> **`DEMO_EXIT=0`**
   - `/api/meta` -> `{'total': 17, 'favorites': 4, 'watching': 3, 'watchlists': 2}` (matches `README.md` expected first-screen behavior exactly)
   - `/api/digest?since=2026-12-20` -> `{'active_listings': 17, 'newly_seen': 17, 'new_nearby_confirmed': 3, 'new_nearby_distance_unknown': 13, 'price_changes': 5, 'price_drops': 4, 'other_price_changes': 1, 'watching': 4, 'followed': 4, 'sources_total': 6, 'sources_stale': 0, 'with_unknowns': 13}`
   - Temp directory removed after verification.

### Coverage Before Independent QA

- Interactive browser click-through, visual styling, responsive mobile layout, Digest sub-tab switching, Watchlist edit form UX, failure-simulation banner in UI, and clipboard copy button.
- Non-Windows OS/shells (macOS/Linux) and `pip install -e .` console script wrapper.
- Live eBay Browse API responses (disabled by design until approved access exists).

## Original Independent QA Checklist

**Before starting:** follow [AGENTS.md](AGENTS.md) — read [STATUS.md](STATUS.md) and run `git status`.  
**Scope:** Independent QA, browser walkthrough, and publishability sign-off. **Do not edit implementation files**; write your report to a new file `QA_REPORT.md` so edits stay strictly separated.

1. Run `python -m unittest discover -s tests -v`, `node --check marketplace_tracker/web/app.js`, and `python -m marketplace_tracker demo --reset --with-watchlists --since 2026-12-20`.
2. Verify all 4 UI tabs (`Listings`, `Watchlists & Sources`, `Import`, `Digest`) in a real browser against the expected first-screen numbers documented in [README.md](README.md).
3. Exercise:
   - Watchlist create / edit / pause / delete + invalid radius/country/postal validation messages.
   - Facebook manual capture twice -> `OBSERVED`, `captured_at` updated, `distance unknown` explicit, `manual_only` status, never scheduled for polling.
   - Synthetic eBay `initial` -> `update` -> replay `update` -> idempotent `price_events`, `[SYNTHETIC]` badges, `New nearby` split, `Price drops` excludes increases/currency changes.
   - Synthetic eBay `simulate_failures=5` -> error state, `consecutive_failures`, `next_retry_at`, `backoff_wait`, and visible stale/error badge on Digest.
   - Digest sub-tabs and Copy Markdown button.
4. Confirm `git status --short --ignored` keeps `data/` and caches ignored and no real/private data appears in any publishable file.
5. Output Pass / Fail / Blocked per item, repro steps for any defects, and a go/no-go recommendation for the first commit (no push, no collaborator invite).
