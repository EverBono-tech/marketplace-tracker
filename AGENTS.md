# AGENTS.md

Instructions for every human or AI contributor working in this repository.

## Before You Start

1. Read [STATUS.md](STATUS.md) and run `git status`.
2. Pull the latest `main` before starting new work, then create an issue-scoped branch (e.g. `feat/<issue-slug>` or `fix/<issue-slug>`).
3. Claim a separate issue from the other contributor to avoid overlapping edits.

## Safety & Git Rules

- Never wipe, reset, force-push, or overwrite another contributor's branch.
- Do not merge unresolved concurrent edits or bypass PR review.
- Keep local databases (`data/`), real listings, personal imports (`local_*`), local paths, private settings, credentials, API keys, and caches out of Git.
- Never add live scraping, burner accounts, marketplace logins, cookie reuse, or restriction bypasses. Use documented, authorized integrations only after explicit approval.
- Keep all committed fixtures fictional (`*.example.test` URLs, placeholder non-real postal codes, no seller/contact/GPS data).

## Finishing Meaningful Work

- Run `python -m unittest discover -s tests -v` (and `node --check marketplace_tracker/web/app.js` if UI JS changed).
- Update [STATUS.md](STATUS.md) and add a short dated entry to [BUILD_LOG.md](BUILD_LOG.md) in the **same PR** as meaningful code or doc changes.
- Keep durable design decisions in `README.md` or `CONTRIBUTING.md`, not buried in `BUILD_LOG.md`.
- Keep `BUILD_LOG.md` entries short, with no local absolute paths, private settings, or stale claims.
