---
name: full-stop
description: Use when the user requests "full stop" mode (autonomous build→prove→review→green PR, never merge; ignore rhetorical "Full stop.").
---

# Full Stop

Deliver end to end on your own and stop with a green PR for the user to merge.

"Full stop" authorizes every test method `prove` needs, plus commit, push, rebase and `--force-with-lease` on this task's branch, within the repo's history rules.

**Never merge**, enable auto-merge, enter a merge queue, push to the default branch, bypass branch protection or delegate any of that. Turn existing auto-merge off before you start and check again before each push.

## Workflow

Repo settings: `.agents/ai-setup.md`. Repo skills (`open-pr`, `watch-pr`, `review-swarm`) win over generic ones. Review your plan yourself and go on without sign-off, except for an explicit Plan stop or a material product decision.

1. **Change:** the smallest diff that solves the goal, on a branch.
2. **Prove:** load `prove` with the Skill tool and keep its evidence folder.
3. **Proof check:** `proof-check`. Fix its gaps before review.
4. **Review:** global Review rules. Local for Light, else the repo's review skill or `sol-loop` (`council` for migrations, auth, billing, wire contracts or on request).
5. **PR:** `open-pr`, else `file-pr`, with the `prove` Report block. Don't repeat checks already green on this exact HEAD.
6. **Watch to green:** `watch-pr` or `babysit-pr`. In T3 above ~120k tokens of context, hand watching to a fresh thread instead (`t3_thread_launch` on `existing_worktree`) with the PR URL, head SHA, proof summary and "no merge, stop when green", then settle this one (`t3_thread_organize`).

## Stop at the gate

Ready means, on the latest head: proof covers the final diff, proof check PROVEN or validly skipped, CI green, review bots settled, no changes requested, mergeable, PR open, not a draft, auto-merge off. If independent coverage is missing, finish the PR work and hand it back open with the gaps under Not proven. Don't claim it is ready.

In T3 call `unwatch_pull_request` before you hand back or ask. Report in the global format. Line 1: PR link, `open, not merged`, verdict, final head.

## WIP on pushback

The user pushes back on an open PR: first draft it (`gh pr ready --undo`), prefix the title `WIP:` and confirm auto-merge is off. Once resolved and pushed, undo both and return to the gate. Already merged or closed: stop and report.
