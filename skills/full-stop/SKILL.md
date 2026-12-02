---
name: full-stop
description: Trigger when the user explicitly requests "full stop" mode (autonomous build, prove, review, open PR, babysit until green, never merge). Do not trigger on rhetorical closing emphasis like "That's wrong. Full stop."
---

# Full Stop

Autonomous end-to-end delivery that stops with the PR green and ready for the
user to merge. Never merge it.

## Permissions & overrides

An explicit "full stop" request authorizes testing methods needed for `prove`
(dev servers, browser/Playwright, simulators, live checks) without asking first,
plus commit, push, rebase/sync, and `--force-with-lease` on this task's branch
(respect repo history rules in `.agents/ai-setup.md` / `watch-pr`).

**No merging:** Never merge, enable auto-merge, enter a merge queue, push to
the default branch, bypass branch protection, or delegate those actions.
Disable existing auto-merge before starting and check again before each push.

## Workflow

Read repo specifics from `.agents/ai-setup.md`. Repo skills (`open-pr`,
`watch-pr`, `review-swarm`) win over generic ones.

1. **Finish the change** with the smallest diff that solves the goal. Branch
   first if on the default branch.
2. **Prove it** with `prove` (direct observed evidence).
3. **Review** with the repo's review skill or `sol-loop` (`council` if requested
   or touching risk paths). Skip only for trivial format/rename/doc diffs (<30L,
   no risk paths).
4. **Open the PR** with `open-pr` (else `file-pr`), noting proof in the body.
   Do not re-run `prove`/review if already green on this exact HEAD.
5. **Babysit to green PR:** in T3, if this thread's context exceeds ~120k
   tokens, hand off watching & CI/review fixes to a **fresh lightweight thread**
   (`t3_thread_launch` on `existing_worktree`) with the PR URL, head SHA, proof
   summary, and strict "no merge, stop when green" instructions, then settle
   this thread (`t3_thread_organize: settle`). Otherwise watch directly with
   `watch-pr` / `babysit-pr` (`watch_pull_request`).

## Stop at the gate

Readiness requires on the latest head: proof covers the final diff, required CI
green, gating review bots settled, no human changes requested, branch mergeable
and not behind conflicting base commits, PR open, non-draft, auto-merge off.

- **Ready / waiting for human approval / blocked:** in T3 call
  `unwatch_pull_request` before handing back or asking via `AskUserQuestion`.
- Report: PR link, final head, verdict, proof, reviewer outcome, remaining
  risks, and confirm the PR is still open and unmerged.
