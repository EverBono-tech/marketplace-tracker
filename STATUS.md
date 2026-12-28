# Marketplace Tracker status

**Last verified: December 26, 2026 (US Eastern).** This is the starting point for contributors returning later. [Roadmap](ROADMAP.md) sets direction; [Build log](BUILD_LOG.md) records what shipped; [Handoff](HANDOFF.md) explains how to resume.

## Shipped and verified

- Public GitHub `main` has the runnable **0.1.0 fictional-data demo**, first published at [`fe4efe0`](https://github.com/EverBono-tech/marketplace-tracker/commit/fe4efe02ede389ff4ded71660134289de3f1a4d6).
- On a fresh Windows clone: **24 tests passed**; JavaScript syntax passed; dashboard and digest returned HTTP 200 locally. The full demo had 17 listings, two watchlists, and four sample price drops.
- **PR #4 (`docs/isolate-demo-database`)** isolates the CLI demo database: normal commands still default to `data/marketplace.db`, `demo` defaults to `data/marketplace-demo.db`, a read-only guard blocks existing ordinary/unknown/legacy/unmarked databases and default-DB aliases with or without `--reset`, and repeat `demo --reset` transactionally rebuilds only marked demo DBs without unlinking files or sidecars (**32 tests passing** on Windows).
- No hosted service, connected live feed, or public marketplace dataset. Facebook Marketplace is manual-only; eBay uses a synthetic provider.
- [Use and licensing notices](NOTICE.md) and [local data handling](PRIVACY.md) describe this build. An open-source code license is not selected.

## Next contributions

| Scope | Proposed lead | Done when |
| --- | --- | --- |
| [#2 Mobile watchlist](https://github.com/EverBono-tech/marketplace-tracker/issues/2) | Co-maintainer or first community contributor | Add, edit, cancel, and validation work on a phone-width viewport and with the keyboard. |
| [#3 Cross-platform smoke checks](https://github.com/EverBono-tech/marketplace-tracker/issues/3) | A different contributor; the project assistant can handle implementation when dispatched | Automated checks run the fictional demo and test suite across Windows, macOS, and Linux. |
| Code license and any public distribution decision | Maintainers together | Rights and desired terms are confirmed before adding an explicit license. |
| Live provider | Separate future owner | Documented access and data-use permission verified before enablement. |

These are suggested roles, not assignments or invitations. Claim an issue before coding and ask the other maintainer to review. If nobody owns a task, leave it open rather than making the project owner do it automatically.

## Still unverified

Non-Windows installs, a full interactive mobile watchlist flow, and live integrations. The current update is documentation only; it does not change the tested application. Verify the latest state on GitHub before relying on this snapshot.
