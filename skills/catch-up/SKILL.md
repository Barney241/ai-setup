---
name: catch-up
description: Use when the user says "catch up" or "catch me up" on an old thread.
---

# Catch up

Bring the user back into an old thread fast, or clear it out.

"Catch up" authorizes closing this thread's own PRs and issues, one handoff
comment, `--force-with-lease` rebases, stopping what this task started, and
settling. Never merge or close a teammate's PR. Comments follow
`leaving-pr-comments`.

## 1. Still needed?

After `git fetch`, check live GitHub and the default branch: is our PR merged
or closed, is the problem already fixed or obsolete, is a teammate further
along, does it still deserve attention? Drop only on clear evidence.

## 2a. Drop

1. Close our PRs and obsolete issues with a one-line reason. If a teammate's
   open PR supersedes ours, leave the shared issue open and comment on their
   PR linking ours.
2. Stop what this task started by recorded handle only (task ID, checked
   PID, DB or branch name), never by port or pattern. Leave shared data and
   the user's dirty files; note them. Unwatch any watched PR.
3. All succeeded: short receipt, then `t3_thread_organize` `settle`. Any
   failure: report it and stay unsettled.

## 2b. Continue

1. Run `modernize`. With no PR, rebase a clean branch and leave dirty edits.
2. Stay unsettled and give a 15-second summary, no logs or diff narration:
   **What** (problem, why it matters), **Where** (links, built, rebase, CI
   and review state), **Left** (1–3 blockers), **Next** (one step,
   recommendation first).
