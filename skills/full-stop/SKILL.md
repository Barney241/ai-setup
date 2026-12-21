---
name: full-stop
description: Use when the user requests "full stop" mode (autonomous build→prove→review→green PR, never merge; ignore rhetorical "Full stop.").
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

## Planning

In a direct build or an Orch task, review the implementation plan and any
BDD scenarios internally. Use focused review for risky changes, fix gaps and proceed
without waiting for plan or BDD sign-off. Preserve an explicit Plan stop,
material product decisions and permissions outside this task.

## Workflow

Read repo specifics from `.agents/ai-setup.md`. Repo skills (`open-pr`,
`watch-pr`, `review-swarm`) win over generic ones.

1. **Finish the change** with the smallest diff that solves the goal. Branch
   first if on the default branch.
2. **Prove it.** Load `prove` with the Skill tool (do not work from memory of
   it) and keep its evidence folder.
3. **Proof check** with `proof-check`: another provider re-runs the proof
   from the request alone. Fix its gaps before review.
4. **Review** under the global Review rounds policy. Use local passes for
   Light. Otherwise use the repo review skill or `sol-loop` (`council` if
   requested or touching migrations, auth, billing or wire contracts).
5. **Open the PR** with `open-pr` (else `file-pr`). The body follows the global
   PR description format, with the `prove` Report block. Do not re-run
   `prove`, `proof-check` or review if already green on this exact HEAD.
6. **Babysit to green PR:** in T3, if this thread's context exceeds ~120k
   tokens, hand off watching & CI/review fixes to a **fresh lightweight thread**
   (`t3_thread_launch` on `existing_worktree`) with the PR URL, head SHA, proof
   summary, and strict "no merge, stop when green" instructions, then settle
   this thread (`t3_thread_organize: settle`). Otherwise watch directly with
   `watch-pr` / `babysit-pr` (`watch_pull_request`).

## Stop at the gate

Readiness requires on the latest head: proof covers the final diff, proof
check PROVEN or legitimately skipped. If independent coverage is missing,
finish permitted PR work and hand back open with gaps under Not proven,
without claiming readiness or asking for more attempts. Readiness also requires CI
green, gating review bots settled, no human changes requested, branch mergeable
and not behind conflicting base commits, PR open, non-draft, auto-merge off.

- **Ready / waiting for human approval / blocked:** in T3 call
  `unwatch_pull_request` before handing back or asking via `AskUserQuestion`.
- Report in the global final-message format. Line 1: PR link, `open, not
  merged`, verdict, final head. Done lists proof, proof check and review
  outcome. Skipped / not proven lists every gap and remaining risk.

## WIP on pushback

When the user pushes back on an open PR, before anything else: draft it
(`gh pr ready --undo`), prefix the title `WIP:`, confirm auto-merge is off.
Already merged or closed: stop and report. Once resolved and pushed, drop
`WIP:`, mark it ready and return to the gate.
