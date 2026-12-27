# Build Log

Short dated entries only. Keep durable decisions in `README.md`, `CONTRIBUTING.md`, or `AGENTS.md`. Do not include local paths, private settings, or personal data.

## 2026-12-26

- Added initial local MVP: CSV and paste parsers with URL canonicalization and PII-field rejection, SQLite persistence with dedupe and price history, Markdown/JSON digest, CLI (`demo`, `import-csv`, `paste`, `list`, `update`, `digest`, `serve`), localhost-only web UI, fictional fixtures, and 15 baseline tests.
- Extended MVP with saved named ZIP-based watchlists (multiple named regions, no GPS, placeholder postal codes), additive schema migration, idempotent `price_events`, Facebook manual-only observed capture with timestamp updates, eBay Browse local pickup filter contract (`pickupCountry`, `pickupPostalCode`, `pickupRadius`, `pickupRadiusUnit`, `deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}`) plus offline synthetic fake, capped retry/backoff, source freshness, Digest sub-tabs (`New nearby`, `Price drops`, `Watching`, `Source freshness`, `Unknowns`), and 9 additional tests (24 total passing).
- Added publishable-demo prep and collaborator governance docs: `AGENTS.md`, `STATUS.md`, `BUILD_LOG.md`, updated `README.md` with expected first-screen behavior, updated `CONTRIBUTING.md` for two-contributor issue-scoped PR workflow, and refreshed `HANDOFF.md` for independent Codex QA.
- Added user-requested disclaimers (no feature changes): plain `Disclaimers, Scope & Licensing Status` section in `README.md` (separating app-code license decision from upstream data permissions, with no license selected), compact visible demo notice across UI results (`web/index.html`, `web/styles.css`), and concise notice blockquote in Markdown digests (`digest.py`).
- Completed independent local demo QA, including browser verification of the demo notice and the stale/error warning. The public verification summary is in [STATUS.md](STATUS.md).

- Published the runnable fictional demo and re-verified it from a clean Windows clone. Added the roadmap, two first-contribution issues, public use and data notices, and a current handoff. No runtime changes.
- Consolidated contributor procedures in `CONTRIBUTING.md`, with `AGENTS.md` as the first stop and a short issue/PR handoff template.
- Isolated CLI `demo` database on PR #4 (`docs/isolate-demo-database`): normal commands still default to `data/marketplace.db` while `demo` defaults to `data/marketplace-demo.db`, added a read-only `check_demo_db_target` guard and durable `tracker_meta` demo marker so ordinary/unknown/legacy/unmarked DBs and default-DB aliases are refused byte-for-byte (with or without `--reset`), switched repeat `demo --reset` on marked demo DBs to a transactional rebuild without unlinking files or sidecars, added 8 regression tests (`tests/test_demo_isolation.py`; 32 total passing), and updated `README.md` and `STATUS.md`.
