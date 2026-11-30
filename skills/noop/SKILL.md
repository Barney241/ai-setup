---
name: noop
description: Trigger this if the user says 'noop', or asks for a PR with no gates, no reviews and no ticket.
---

# Noop

Put the change up as a PR with no operations around it. Saying "noop" is the
user's permission to skip the steps below, even where a project file or skill
requires them. It covers the change at hand, not the rest of the session.

## Skip

- Local gates: format, lint, tests, security, e2e, live verification.
- Reviews: review skills, `sol-loop`, `council`, CodeRabbit, reviewer children.
- The ticket. Do not mint one, propose one, or reuse an unrelated id.
- Watching: no `watch_pull_request`, `babysit-pr` or CI triage.

## Do

1. Work on a branch from the fresh default branch, in a worktree if the repo
   works in worktrees. Make the smallest change that does what was asked.
2. Read `git diff` once. Stage explicit paths. Nothing unrelated and no secrets.
3. Commit and push. Leave git hooks on: never `--no-verify`.
4. Open the PR ready for review, not as a draft, with a title in the repo's
   convention and a body of one to three lines. Say in it: `Opened without local
   gates, review or ticket, at the author's request.` Claim no check you did not
   run.
5. Report the PR link and any required check that will stay red without a ticket.
   Remove the worktree if you made it for this and it is clean and pushed.

## Limits

- Never merge, enable auto-merge, force-push or bypass branch protection. "noop,
  full send" still needs full-send's merge gate, except its proof and review.
- Stop and ask first if the diff turns out to delete data, or touch a database
  migration, auth, payments or production config.
- "orch, noop" applies this to every child: drop gate 1, the checks, the reviews
  and the watch from the brief, and put this skill's rules in.
