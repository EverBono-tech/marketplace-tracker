# Contributor rulebook

This is the single source for **how** we work, whether you're a maintainer, a community contributor, or an AI agent. The [roadmap](ROADMAP.md) is **what** we might build, not a restriction on ideas. Start with [AGENTS.md](AGENTS.md) and [STATUS.md](STATUS.md).

## The workflow

1. **Propose and claim.** Check open issues and PRs for overlap. Use one issue to state the problem, expected result, scope, and proposed owner. A maintainer or contributor claims it before implementation. For work outside the roadmap, propose it in an issue; small fixes may go straight into a clearly scoped PR if no one owns the area. Get agreement before major feature work, new dependencies, data-source integrations, or breaking changes.
2. **Split by ownership.** One lead per issue and one person or agent editing an overlapping area at a time. Every agent has a human point of contact and an explicit scope. A second agent can review in parallel without editing the author's branch. If scopes collide, stop, compare diffs, agree who owns the shared files, and sequence the changes rather than replacing each other's work.
3. **Branch from current main.** Use a fresh checkout, fork, or clean worktree and an issue-scoped branch such as `fix/2-mobile-watchlist`. Never directly push to `main`, wipe local changes, force-push, or overwrite another branch. Use a separate issue for unrelated cleanup or features.
4. **Build and verify.** Use only fictional fixtures and a disposable local database. Run `python -m unittest discover -s tests -v`. For JavaScript changes also run `node --check marketplace_tracker/web/app.js` and try the real flow in a browser with keyboard and touch where relevant. Keep regressions reproducible; disclose skipped checks and environments. Reference exact commands rather than saying “tested.”
5. **Open a focused PR.** Link the issue, describe user-visible changes, list the verification and gaps, and call out data, permissions, dependencies or compatibility effects. Update [STATUS.md](STATUS.md) and append to [BUILD_LOG.md](BUILD_LOG.md) when a meaningful milestone changes. Coordinate shared doc edits instead of letting two branches overwrite each other.
6. **Review, merge, and hand off.** Someone other than the author reviews scope, the diff and the evidence. Resolve concerns and check required CI before a maintainer merges. AI review helps, but doesn't replace human sign-off for breaking changes, platform access, licenses or a release. Leave the issue/PR with current state, next action and owner if work pauses.

## Boundaries

- Keep real listings, credentials, account/session data, private imports, database files, home locations, and identifying screenshots out of Git and public discussion. Use fictional fixtures and `*.example.test` links. See [privacy](PRIVACY.md) and [notices](NOTICE.md).
- No unauthorized scraping, account automation, cookie/session reuse, or bypasses. Do not add live providers or transmit data without maintainer approval and verified platform permissions. Local-first and offline demo behavior should keep working.
- Do not change access settings, publish a release, enable live integrations, or select a license on another person's behalf without explicit authorization.
- Share the workload: split implementation and review, rotate triage when possible, and leave tasks unclaimed when no one has capacity. The project owner isn't the automatic fallback.
