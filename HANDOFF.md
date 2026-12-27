# Contributor handoff

Start with [STATUS.md](STATUS.md) for verified evidence and active issues and [ROADMAP.md](ROADMAP.md) for milestones. The historical publish-prep snapshot is not the current branch state. Work from a new checkout of public GitHub `main` or a verified, clean worktree. Do not reuse an unlinked local staging folder.

## Split the load

- The first two independent tasks are [mobile watchlist verification](https://github.com/EverBono-tech/marketplace-tracker/issues/2) and [cross-platform checks](https://github.com/EverBono-tech/marketplace-tracker/issues/3). One person leads each. Claim tasks in the issue so the other person can see what's taken.
- The implementer owns the branch, tests and PR. The other contributor reviews the changes and test evidence. Routine reproducible bugs and test coverage can go to an AI contributor; reserve maintainer decisions for licensing, credentials, platform access, and new public releases.
- Never force-push or overwrite a collaborator's work. Open a small PR with test commands and remaining gaps. Update status and build log when the change is material.

## Resume checklist

1. Read the issue, [AGENTS.md](AGENTS.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
2. Follow the [README](README.md) with a disposable database. The named demo reset is for fictional demo databases only.
3. Keep fixtures fictional. Do not attach personal imports, real seller details, home locations, session data or secrets to issues and PRs.
4. Read [NOTICE.md](NOTICE.md) and [PRIVACY.md](PRIVACY.md) before proposing a data source or public build.
