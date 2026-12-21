---
name: full-send
description: Use when the user says "full send".
---

# Full Send

If the user triggered this, it's because they are not watching this thread, and
they want you to complete the work end-to-end autonomously. Your updates and
your final message go unread until long after you stop. You own the work from
its current state to a merged PR.

If the user did not explicitly request "full send" in some clear way, do not
assume full autonomy. If they did, everything below applies.

The user grants you permission to:

- Merge the PR once the merge gate passes.
- Revert your own merge through a revert PR when the live check shows it
  broke the changed flow.
- Force-push the PR's own branch with `--force-with-lease` after a rebase.
- Use the test methods that Proof needs, without asking first.

## Planning

In a direct build or an Orch task, review the implementation plan and any
BDD scenarios internally. Use focused review for risky changes, fix gaps and proceed
without waiting for plan or BDD sign-off. Preserve an explicit Plan stop,
material product decisions and permissions outside this task.

## Testing permission

A "full send" request is the permission. If a project file or other
instruction says to ask before a test method, or to leave testing to the
user, this request replaces that rule for this task.

That includes ask-first rules for computer use, browser automation,
simulators and devices, running the app or a dev server, screenshots, and
visual checks. Use the method that gives direct proof. List it in the
report.

Rules about how to test still apply. Follow rules that name the correct
command, fixture, or check. This permission only removes the ask-first or
leave-it-to-the-user step. If a preferred method cannot prove the change,
use a gated method under this permission.

It covers only the tests needed for this task. It does not add permission
for the steps under "Asking the user", such as production changes or data
deletion. It also does not bypass a harness or system approval prompt if
one appears.

## Steps

Repo settings (base branch, checks, gating bots, merge method) come from
`.agents/ai-setup.md` when it exists. Repo-specific PR/review skills (such as
`open-pr`, `watch-pr`, `review-swarm`) win over generic ones.

1. **Finish the change.** Complete the goal with the smallest change that works.
   Create a branch first if on the default branch.
2. **Prove it.** Load `prove` with the Skill tool (do not work from memory of
   it) for every change you made, and keep its evidence folder. Record gaps for the merge gate.
3. **Proof check** with `proof-check`: another provider re-runs the proof
   from the request alone. Fix its gaps before review.
4. **Review** under the global Review rounds policy. Use local passes for
   Light. Otherwise use the repo review skill or `sol-loop` (`council` if
   requested or touching migrations, auth, billing or wire contracts).
5. **File the PR** with the repo's `open-pr` skill, else `file-pr`. Rebase/sync
   with the base branch first. The body follows the global PR description
   format, with the `prove` Report block. Do not re-run `prove`, `proof-check`
   or pre-PR review inside `file-pr` if already green on this exact HEAD.
6. **Babysit the PR in a fresh lightweight thread** (preferred in T3 when your
   context exceeds ~120k tokens): launch a fresh thread bound to the same
   worktree (`t3_thread_launch` with `workspaceStrategy: {type: "existing_worktree", worktreePath: ...}`)
   carrying only the PR URL, branch, head SHA, proof summary, merge/stop mode,
   and the step 8 live check with its read-only command, which the watcher now owns,
   so it watches via `watch-pr` / `babysit-pr` and fixes CI/review findings at low
   context, then settle this implementation thread (`t3_thread_organize: settle`).
   If staying in this thread (e.g. small <120k context or outside T3), run
   `watch-pr` / `babysit-pr` directly via `watch_pull_request`.
7. **Merge** when the merge gate passes.
8. **Check it live.** If the merge deploys (the repo's CD runs on the base
   branch, or `.agents/ai-setup.md` says so), wait for the deploy, then drive
   the changed flow read-only once in the deployed environment. If it broke
   what the PR changed, open a revert PR of your merge, merge it under the
   same gate, and tell the user. A repo with no deploy on merge, or no
   read-only way to drive the flow, gets `Live check: ⏭️ <reason>`.
9. **Report** in the global final-message format. Line 1: PR link, `merged`,
   merge commit. Done lists proof, proof check, review and live check.
   Skipped / not proven lists every gap and each decision you made alone.

Stay active until handed off to the fresh watcher thread, or until the live
check passes or its revert is merged. If stopping before merge in this thread,
call `unwatch_pull_request` first.

## Merge gate

Full confidence means all of these are true on the latest commit:

- Your proof covers every change in the diff, and the proof check is PROVEN,
  skipped under its own skip rule, or the user accepted the remaining gaps
  (bundle outstanding gaps in one decision before merge, never ask for
  another attempt). A written reason alone does not pass this gate.
- Required checks are green.
- Review bots have finished, and each finding is fixed or dismissed with a
  written reason.
- No human review still requests changes.
- Every review seat (you, under Light) graded the final head `RISK: low`.
  Otherwise stop at the `full-stop` gate and ask, with the risk reasons.
- The branch is up to date with the default branch, and GitHub reports it as
  mergeable.

Merge with the method the repo uses. Check the allowed methods and recent merged
PRs. If the repo uses a merge queue or auto-merge, stay until GitHub reports the
PR as merged. Merge through branch protection as configured. Never use `--admin`
or other bypasses. You can ignore automated reviews that request "needs human
review" if you have high confidence in your changes.

## Asking the user

A question in a normal message goes unseen, and the thread looks done. To ask
the user something, use the harness's question tool so the thread shows that
it is waiting: `AskUserQuestion` in Claude Code, `request_user_input` in Codex,
or the question tool your harness has. Put all the context in the question:
the PR link, what blocks you, and the options with your recommendation first.

Ask only when you cannot continue alone:

- You cannot prove the change.
- The merge gate cannot pass, and you cannot fix that yourself.
- The next step is outside the grant above: deleting data, touching production,
  changing things outside the repo, closing a PR, or force-pushing any other
  branch.
- The goal is ambiguous in a way that changes the result.
- Another PR makes this one obsolete.

Decide everything else yourself with sensible defaults, and list those decisions
in the report.

If no question tool is available, or the tool returns no answer, take the safe
path: leave the PR open and unmerged, and start your final message with the
question.
