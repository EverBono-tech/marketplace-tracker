# Marketplace Tracker

A local-first, source-neutral tracker for secondhand marketplace listings built with the Python standard library and SQLite.

This project is designed for personal organization using **pasted listing details** and **CSV imports**. Facebook Marketplace is manual-only, and eBay refresh is simulated. Documented, authorized integrations can be added later.

**Start here:** [Collaborator and agent quick start](AGENTS.md) · [Status](STATUS.md) · [Roadmap](ROADMAP.md) · [Contribute](CONTRIBUTING.md) · [Use and licensing notices](NOTICE.md) · [Local data handling](PRIVACY.md)

## Non-Goals & Privacy Boundaries

- No live scraping, site logins, session cookies, or bypassing platform restrictions.
- No API credentials, remote logging, analytics, or external CDN assets.
- No seller names, phone numbers, email addresses, exact street addresses, or GPS coordinates. Structured imports automatically ignore disallowed personal/contact fields and emit a warning.
- Local databases and personal import files live under `data/` (or `local_*.csv` / `local_*.txt`) and are ignored by Git.

## Quickstart

Requires Python 3.10+ (tested on Python 3.14.6). No third-party packages or system installs needed.

### 1. Load the fictional demo and print a digest

**Dedicated demo database by default.** Normal commands still default to `data/marketplace.db`, while `demo` defaults to `data/marketplace-demo.db`. For safety, `demo` refuses to alter or reset `data/marketplace.db` (including aliases) or any existing ordinary, unknown, or legacy/unmarked database — with or without `--reset` — and asks you to choose a new path. New demo databases are marked in `tracker_meta`, so repeat `demo --reset` safely rebuilds the marked demo database in a SQLite transaction without unlinking the file or its `-wal`/`-shm` sidecars. If you have an older unmarked `data/marketplace-demo.db`, pass a fresh path with `--db` (for example `data/marketplace-demo-2.db`).

```bash
# Base CSV + paste demo (defaults to data/marketplace-demo.db)
python -m marketplace_tracker demo --reset --since 2026-12-20

# Full demo including synthetic watchlists, Facebook manual sample (observed),
# and offline SYNTHETIC eBay Browse local pickup snapshots
python -m marketplace_tracker demo --reset --with-watchlists --since 2026-12-20
```

This creates `data/marketplace-demo.db` (ignored by Git), imports fictional fixtures from `fixtures/`, verifies deduplication, idempotent price events, watchlist matching, source freshness, and prints a Markdown digest.

### 2. Run the local web UI

```bash
python -m marketplace_tracker --db data/marketplace-demo.db serve
```

Open `http://127.0.0.1:8765/` in your browser. The server binds strictly to localhost (`127.0.0.1`, `localhost`, or `::1`).

### Expected First-Screen Behavior (after `demo --reset --with-watchlists`)

When you open `http://127.0.0.1:8765/` right after loading the demo:
- **Header counters:** `17 tracked`, `2 watchlists`, `4 favorites`, `3 watching`.
- **Default tab (`Listings`):** Shows `Showing 17 listings.` with a search bar, status/source/area/sort filters, favorites toggle, and `Include archived` checked.
- **Sample cards visible:**
  - Observed fictional items (e.g. `Conical Burr Espresso Grinder` at `145 CAD` with `↓ was 180 CAD` and expandable `Price history (2 observations)`, `Steel Gravel Bike (Medium)` at `590 CAD`, `Fictional Workbench Vise 5-Inch` from `facebook-marketplace` tagged `OBSERVED` + `missing distance`).
  - Clearly labeled synthetic eBay Browse fake items tagged `SYNTHETIC` (e.g. `Synthetic Single-Dose Espresso Grinder` at `149 USD`, `6.4 mi`, `North Coffee Gear: nearby`; `Synthetic Electric Gooseneck Kettle` tagged `distance unknown`).
  - Items with missing fields explicitly show amber `missing ...` badges (`missing currency`, `missing source link`, `missing coarse area`, `missing listing date`, `missing distance`).
- **`Watchlists & Sources` tab:** Shows `Coastal Bikes & Tools` (`US 00020 / 30 mi`) and `North Coffee Gear` (`US 00010 / 20 mi`), source freshness rows (`fresh` for imports/synthetic eBay, `manual_only` for `facebook-marketplace`), and the design-only scheduled refresh plan.
- **`Digest` tab:** Opens on `New nearby` with `3` confirmed within-radius listings and `13` `distance unknown` listings; switching sub-tabs shows `4` `Price drops`, `4` `Watching`, `6` `Source freshness` rows, and `13` items under `Unknowns` (plus copyable Markdown).

No marketplace sign-in, cookies, browser extensions, or API keys are needed to run the demo or tests.

From the UI you can:
- **Listings**: search title/notes/area/source, filter by status/source/area/favorites/archived, sort, toggle favorites, edit status/notes, inspect `SYNTHETIC` vs `OBSERVED` badges, distance (`distance unknown` when absent), watchlist region matches, expandable price history, and missing-field badges.
- **Watchlists & Sources**: create/edit/delete saved named watchlists by region (editable country, ZIP/postal code, radius + `mi`/`km`, keywords, price cap + currency, optional source filter, refresh interval — **no GPS**), load synthetic placeholder watchlists (`00010`, `00020`), inspect source freshness (`fresh`, `stale`, `error`, `manual_only`, `never_synced`), and view the design-only scheduled refresh plan.
- **Import**: paste listing blocks (`Key: value` or freeform, separated by `---`), capture **Facebook Marketplace** listings manually (**observed only**; updates timestamps, no burner/login/scraping/auto-polling), upload a local CSV file, load fictional CSV demo fixtures, or run the clearly labeled offline **SYNTHETIC eBay Browse** fake (with optional transient-failure simulation to exercise retry/backoff).
- **Digest**: switch between **New nearby** (confirmed within radius vs `distance unknown`), **Price drops** (plus other price changes), **Watching**, **Source freshness**, and **Unknowns**, view stale-source warnings, and copy Markdown output.

### 3. CLI commands

```bash
# Manage saved named local watchlists (ZIP/radius/keywords/price cap; no GPS)
python -m marketplace_tracker watchlists load-demo
python -m marketplace_tracker watchlists list
python -m marketplace_tracker watchlists add --name "West Tools" --region "West Synthetic Region" --country US --postal-code 00030 --radius 15 --radius-unit mi --keywords "drill, saw" --max-price 150 --currency USD

# Import a CSV file or pasted text (use --facebook for manual observed capture)
python -m marketplace_tracker import-csv fixtures/sample_listings.csv
python -m marketplace_tracker paste --file fixtures/sample_paste.txt
python -m marketplace_tracker paste --file fixtures/sample_facebook_manual.txt --facebook

# Inspect source freshness & design-only scheduled refresh plan
python -m marketplace_tracker sources
python -m marketplace_tracker refresh --plan
python -m marketplace_tracker refresh --snapshot update --simulate-failures 2

# Search, update, and generate a concise digest
python -m marketplace_tracker list -q grinder --sort price_asc
python -m marketplace_tracker update 1 --status considering --favorite --notes "Check pickup window"
python -m marketplace_tracker digest --since 2026-12-20
python -m marketplace_tracker digest --since 2026-12-20 --json
```

## Provider Contract (eBay Browse Local Pickup — Offline Only)

- Reference documentation: <https://developer.ebay.com/api-docs/buy/ref-buy-browse-filters.html>
- `EbayLocalPickupFilter` in `marketplace_tracker/providers/ebay_browse.py` enforces eBay Browse's 5-parameter dependency rule: `pickupCountry`, `pickupPostalCode`, `pickupRadius`, `pickupRadiusUnit` (`mi`/`km`), and `deliveryOptions:{SELLER_ARRANGED_LOCAL_PICKUP}`.
- `SyntheticEbayBrowseProvider` reads `fixtures/synthetic_ebay_browse.json` offline and marks every row `data_kind="synthetic"` (`[SYNTHETIC]`).
- `DisabledLiveEbayBrowseProvider` validates filters and raises `NotImplementedError`; **no live eBay API calls, enrollment, or credentials exist** until approved access is available.
- `facebook-marketplace` is permanently **manual-only** (`observed`); automated polling is rejected by `run_provider_refresh`.

## Disclaimers, Scope & Licensing Status

- **Independent project:** Marketplace Tracker is an independent project and is **not affiliated with, endorsed by, or sponsored by Meta/Facebook or eBay**.
- **Demo & simulated data:** Included fixtures are fictional and the eBay Browse local pickup provider is an offline simulated refresh (`SYNTHETIC`). Facebook Marketplace support is **manual share/paste/import only** (`observed`). Any future live source requires documented, authorized access and explicit owner approval.
- **Verify at the source:** Asking prices, currency, distance, availability, listing dates, and status can be incomplete, inaccurate, or stale. Always verify details directly at the original source before making any decision or transaction.
- **No endorsement or guarantee:** Do not treat listings, filters, price deltas, or digests as an endorsement, valuation, authentication, safety check, or guarantee of any item or source.
- **Personal data & credentials:** Do not collect, store, or commit personal data, seller/contact details, account details, session cookies, tokens, API keys, or private listings.
- **Code license vs. upstream data permissions:** No open-source license has been selected yet for this repository's **application code** (public source does not by itself grant an open-source license). Separate from any code license, this project does **not** grant permission to access, reuse, copy, or redistribute third-party marketplace data, trademarks, or APIs — upstream sources remain governed by their own terms and permissions.
- **Scope & limits:** This section states the project's intended scope and known limits transparently; it is informational only and does **not** constitute legal advice or create legal protection.

Pass `--db path/to/file.db` before the subcommand to use a different SQLite file.

## Deduplication, Price History & Merge Rules

- **Canonical URL key (preferred)**: normalizes `http`/`https` scheme and host, removes default ports (`:80`, `:443`), drops fragments, strips common tracking query parameters (`utm_*`, `fbclid`, `gclid`, `ref`, `mc_cid`, `mc_eid`, `igsh`, `igshid`, `si`, `spm`, `share`), sorts remaining query params, and trims trailing slashes. Two different URLs with the same title remain separate.
- **Fallback key (when URL is missing)**: normalized `source | title | coarse_area`. If an entry without a URL matches a unique entry later imported with a URL, the existing row is upgraded with the URL.
- **Unique area-less match**: if `source` and `title` match a *single* existing row and one side is missing `coarse_area`, they merge cleanly; ambiguous matches are inserted separately with a warning.
- **Price observations**: stored in `price_observations` as integer minor units (`price_cents`) with `currency`, `observed_at`, and `origin`. Re-importing the exact same `(price_cents, currency)` does not add duplicate rows. Currency changes are preserved and flagged instead of calculating bogus deltas.
- **User edits win on re-import**: re-importing a listing never overwrites an existing `favorite`, `status`, or non-empty `notes`. Missing descriptive fields (`source`, `coarse_area`, `listed_at`, `url`) are backfilled.
- **Clear unknowns**: missing `price`, `currency` (for non-free prices), `source link`, `source`, `coarse area`, and `listing date` are kept as `None` and surfaced explicitly. A bare `$80` never guesses `USD` vs `CAD`.

## Tests

```bash
python -m unittest discover -s tests -v
```

## Project Layout

- `marketplace_tracker/models.py` — dataclasses, statuses, privacy field list, price formatting, unknown computation.
- `marketplace_tracker/parser.py` — CSV & paste parsing, URL canonicalization, price/date parsing, PII guard.
- `marketplace_tracker/db.py` — SQLite schema, upsert/dedupe, price history, search/filter/sort, updates.
- `marketplace_tracker/digest.py` — digest builder and Markdown renderer.
- `marketplace_tracker/server.py` — localhost-only HTTP server and JSON API with CSP and Origin check.
- `marketplace_tracker/web/` — static HTML/CSS/vanilla JS UI (no external requests).
- `marketplace_tracker/cli.py` — `python -m marketplace_tracker` entry point.
- `fixtures/` — synthetic, RFC-reserved (`*.example.test`) fixtures only.
- `tests/` — unit and end-to-end tests.
