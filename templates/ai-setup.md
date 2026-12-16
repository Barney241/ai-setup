# ai-setup settings for this repo

Copy to `.agents/ai-setup.md` and keep only the sections that differ from the
defaults. Generic ai-setup skills read this file. Anything that is true only of
this repo belongs here or in a project skill, never in ai-setup.

## Branches

- Base branch: `main`
- Merge method: squash
- Rebase or merge the base into PR branches: rebase

## Checks

Run every row whose path matches the change. Narrowest first while iterating,
the full row before calling the work done.

| Changed path | Must pass |
|---|---|
| `**` | `make lint test` |

New project started from `templates/verify/`: use `./verify fast` while
iterating and `./verify full` before calling the work done. Exit 3 means a
required check did not run, so the result is incomplete.

## Native gates

Entrypoints that already time and schedule themselves; agents run them unchanged,
with no prefix or flags. Gates run normally by default; scheduling happens only on machines that set `AI_SETUP_LOCAL_GATE=on`; elsewhere they run plainly. Delete the section if none (see `docs/native-gates.md`).

- `./verify fast`, `./verify full`

## Live verification

How to run the app or stack, the test user, and what to drive by hand.

- Start: `…`
- Test user: `…` (local only)
- UI proof: which screens, locales, themes

## Pull requests

- Draft first: no
- Ticket pattern: `[A-Z]{2,}-\d+` in branch and title
- Title convention: conventional commits
- Pre-PR review command: none
- Gating review bots: greptile, macroscope
- Advisory review bots: coderabbit

## Review blockers

What blocks a merge in this repo, beyond the generic rules in
`precision-review`. Risk paths that always get the deepest review.

## Consumers

What uses this repo and where its deployed config lives, if anywhere: other
repos, client apps, a config or infra repo, and how to search them.

## Release

- Version source: git tag `vX.Y.Z`
- Gates that mirror the prod build: `…`
- Deploy target: Coolify / GitHub release / none

| App | Deploy id | Order | Health check |
|---|---|---|---|
| api | `…` | 1 | `curl -fsS https://…/healthz` |

Post-deploy checks, run at every checkpoint (now, 10–15 min, 30 min, 1 h):

- Logs: `…` (how to read errors since a timestamp)
- Error rate / latency: `…`
- Real user action: `…`
