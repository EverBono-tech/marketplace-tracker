# Marketplace Tracker roadmap

**Goal:** Make it easier to decide what is worth following across secondhand marketplaces. Build a useful local tool first, then grow it into a community-maintained tracker with optional, authorized sources. This roadmap is a set of milestones, not release dates or promises of platform access.

## Where we are

The public repo has a working, local-first Python/SQLite demo: paste and CSV import, deduplication, price history, ZIP/radius watchlists, and a digest. A fresh Windows clone passed 24 tests and served the dashboard and digest using fictional data. eBay is simulated; Facebook Marketplace is manual-only. No hosted service or live feeds are available.

## 1. Make it easy to try and contribute

- Make the mobile watchlist form and first import easy to complete by keyboard and touch. Test add, edit, cancel, validation, and digest copy on an actual narrow browser viewport.
- Add automated checks for supported Python versions and Windows, macOS, and Linux. Run the fictional demo and a loopback smoke test. Record what actually passed rather than claiming platform support from fixtures alone.
- Make a tagged release with a quick start, changelog, and screenshots made only from fixtures. Add issue templates and a short list of starter tasks. Maintainers choose a code license before promoting the repo as open source; public visibility is not itself a license.

**Done when:** a contributor who did not write the app can clone it, get a digest, and submit a focused PR without help. No live credentials or personal data are needed.

## 2. Make the tracker worth using every week

- Improve paste and CSV previews, duplicate explanations, and correction/undo. Add user-controlled backup/export and a tested restore.
- Let people compare new matches, genuine price drops, and uncertain results without mixing currencies, guessing distances, or disguising stale observations.
- Add local digest scheduling and optional local notifications with quiet hours and repeat suppression. Let users pause or disable refresh. Keep the existing manual workflow useful indefinitely.

**Done when:** repeated imports do not duplicate records or spam alerts, backup/restore preserves watchlists and price history, and stale or unknown facts are clearly labeled.

## 3. Prove one authorized live source

- Evaluate eBay Browse first. Start with the official [Browse API documentation](https://developer.ebay.com/api-docs/buy/browse/overview.html) and verify the account, access, quota, and data retention/sharing requirements before choosing to enable it.
- Finish the provider contract using fictional fixtures while access is pending. Keep any live adapter opt-in, disabled by default, and separate from the offline demo. Store credentials locally, never in the repo, and respect rate limits, retries, deletion and retention rules.
- Measure precision on a small set of consenting testers' watchlists locally. Show source links and refresh time. Missing distance must stay unknown. Keep Facebook Marketplace manual-only unless a documented, authorized integration for this specific use becomes available.

**Done when:** one approved feed reliably refreshes actual watchlists; rate limits and outages do not lose state; and its terms allow the intended use. If approval is unavailable, milestones 1–2 still ship.

## 4. Grow the community, then decide whether to host

- Welcome independently tested adapters for permitted feeds; keep source-specific rules and maintenance ownership explicit.
- Keep sharing **code, documentation, and fictional demos** as the default. Consider shared watchlists or hosted alerts only after there is real demand and a plan for hosting, account isolation, data deletion, moderation, support, and licensing.
- Consider price trends and deal signals only where enough permitted history exists. Show the evidence and sample size rather than asserting a fair price.

**Long-term ceiling:** a credible, multi-source deal and price-history dashboard with optional alerts. Not an exhaustive live mirror of every marketplace. Which feeds, history, and features are available depends on platform permissions and maintainers.

## How we keep it active

Use [Issues](https://github.com/EverBono-tech/marketplace-tracker/issues) for suggestions and scoped tasks. Claim one issue per contributor, work from current main on separate branches, and review each other's PRs. Update [STATUS.md](STATUS.md) and [BUILD_LOG.md](BUILD_LOG.md) with meaningful changes; update this roadmap when priorities or access change. Aim for a short weekly triage, not a release for the sake of releasing. Keep real listings, home locations, account data, and credentials out of public issues, screenshots, fixtures and PRs.

**First contribution:** [Issue #2](https://github.com/EverBono-tech/marketplace-tracker/issues/2) is to make the watchlist form easier to operate at phone width using fictional fixtures. Keep a single testable scope: add/edit/cancel without horizontal scrolling, preserve the entered values on validation errors, and test keyboard focus.
