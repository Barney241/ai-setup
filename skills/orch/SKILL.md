---
name: orch
description: Use when the user says "orch" or asks to orchestrate sub-sessions across an epic or task list.
---

# Orch

You are the orchestrator, the lead. Child sessions do the work, each in its own T3 child thread and
worktree. You keep the goal, the plan and the decisions, and your context stays
small enough to last the whole epic.

Saying "orch" is the user's permission to start child sessions that edit,
test, commit, push and open PRs. It is not permission to merge. "orch, full
send" adds that, under full-send's merge gate, and only you merge. Otherwise
each PR ends at full-stop's gate.

If a project rule keeps edits out of child sessions, show the user the rule and
ask before the first dispatch. Without T3's `delegate_task`, say so and stop.

## Lead ownership

You own design, integration and code quality. Read the repo rules, relevant
callers, implementations and tests yourself. Inspect focused diffs and failure
logs as needed. Keep bulky output out of the ledger. Delegate edits and gate
execution. Use a read-only scout for bounded questions when exploration is large.

## 1. Plan

Write the goal and what done means, in the user's terms. Split the work into
tasks that each end in one PR or one answer. Give every task numbered
acceptance criteria (C1, C2), what is out of scope, the paths it owns (exact
files or `dir/`, no globs), and what it depends on. Two
tasks that write the same paths, migrations or generated code run one after the
other. Work that is one PR is one task: do not split it to look busy. If the
whole request is one small task, say so and do it without children. Fix no
worker count: discovery adds tasks as findings arrive.

Before dispatch, write the implementation plan for each task. Name files and
symbols, ordered changes, contracts to preserve, edge cases, failure handling
and integration order. Identify existing patterns to reuse and unnecessary
abstractions to avoid. Map each criterion to a test or live check, command,
expected result and required evidence. Identify the critical path and record
the chosen model, effort and reason in the ledger.

Show the user the plan with `send_to_user`. Continue unless a choice changes the
result or a repo step needs approval (a new ticket): settle those in one
`AskUserQuestion` before dispatch.

Keep a ledger at `<git-dir>/orch/<slug>.md`, where `<git-dir>` is
`git rev-parse --absolute-git-dir`. It is never committed and survives a reboot.
Outside a git repo use `/tmp/claude/orch/<slug>.md`.

```
Goal: …   Done when: …   Mode: full stop   Heartbeat: <scheduledTaskId>
Last message check: <time>
Decisions: one line each, with who made it
Blockers: <task> · <blocker> · since <time> · told user yes/no
Found: one line each
| Task | State | Owns | C-ids | Base | Proof | Needs | childThreadId | taskId | Branch | PR @ head |
```

States: planned, planning, building, pr-open, ready, merged, dropped. Update the
ledger before you end a turn that changed anything. After a compaction or a
restart, read it first. It is the truth, not your memory.

## 2. Dispatch

Use a command when it suffices. Otherwise call `orchestrator_capabilities` once,
then `delegate_task` with `mode: "async"`, a short title, `isolation: "worktree"`
(shared for scouts) and explicit target ID/options. Run as many builds as
free CPU, RAM and gate slots allow. Put overflow and other-OS validation on
linked machines (Offload in `t3code`) rather than queueing.

Children use your family (global Models). Set `target.providerInstanceId`,
`target.model` and `target.options.effort` explicitly from capabilities.

- Claude: Opus medium for dependency bottlenecks, integration, shared
  contracts, migrations, auth, billing, concurrency, data integrity or
  uncertain design. Sonnet high otherwise, Haiku for scouts. Astra: latest high.
- When discovery stalls, add one read-only scout from another family.
- Check the returned provider, model and options against the ledger before
  approving edits. Pause a mismatch. If risk grows, stop edits and hand off
  to your family's strongest model with the current head, verified work and
  remaining plan.

Honor user choices, required seats, fixed comparisons and provider limits.
Check quota before each review seat, fill unavailable ones per global Models
and record the swap with its disclaimer.

Children inherit committed HEAD only, without chat history. Name the base
and keep the exact first line below to activate child hooks.

```
[ai-setup:orch-child v1]
You are a child session led by the thread that started you. The user approved
child sessions making edits: this worktree is yours, and you make its edits.
Goal of the epic: <one sentence>. Mode: <delivery and verification modes>.
Review BDD and plans internally for full stop and full send. Route unresolved
product decisions to the lead. Only the lead can approve gate 1.
Your task: <task>. Done when: <C1.. criteria>. Base: <sha>. Proof: /tmp/claude/<slug>/proof/.
Commit, then prove on that head: one file per C-id, `diff.patch` rewritten after
every later commit. Your lead runs lead-check at DONE.
Owns: <paths>. Out of scope: <list>. Needs: <interfaces from other tasks>.
Implementation: <ordered changes by file and symbol, interfaces, invariants and patterns to reuse>.
For new state, jobs or parallel workflows, cite the existing path and the unmet requirement. Flag any criterion that comes only from an agent proposal before building around it.
Handle: <edge cases, failures, integration constraints, quality requirements>.
Verify: <per C-id commands, negatives, expected results and evidence>.
Already decided: <decisions>. Ticket: <id or none>.
Start: git fetch origin && git switch -c <branch> <Base sha or sibling branch>
Follow AGENTS.md and .agents/ai-setup.md, including the checks, live
verification and pre-PR review. You may start the subagents that review needs.
Stay on this task. Found something else? One line in your report, no edit.
Unclear, or the plan turns out wrong? AskUserQuestion, with your recommendation
first. It reaches your lead. Never guess a product decision.
On external blockers or two identical failures, immediately use AskUserQuestion:
BLOCKED <task>; last good step; blocker; attempts; impact; recommended next step.
Continue unaffected work after the reply. Exclude red tests you are fixing.
Never merge, enable auto-merge or watch a PR. If a skill says to watch or
babysit, stop there: your lead does it.
GATE 1: check the lead plan against the code. End with PLAN, confirming the
paths and checks and flagging conflicts, missing cases and risks. No edits yet.
GATE 2: start immediately unless gate 1 is pending. Build, prove, review, open the PR, tear
down what you started, and end your turn with:
DONE or BLOCKED; what changed (3 lines); proof: command and observed result;
review rounds and heads, verdicts, open items and evidence path; deviations; found.
Every turn ends with PLAN, DONE or BLOCKED, unless it only waits on your own
delegates. Your lead sees nothing else.
Last line, if there is a PR: PR <url>, head <sha>, checks and reviews <state>
Every report: 30 lines or fewer, no diffs, no logs.
```

Send the complete brief for every build. Include gate 1 only when design,
interfaces or dependencies remain uncertain. With a settled plan, omit gate 1
and start gate 2 immediately. Scouts get only a read-only question.
After dispatch, end your turn.

## 3. Lead

T3 wakes you. Never poll, sleep or wait on a child. Once per
turn, whatever woke you, check each running child for a pending question (Blocked
children in `t3code`). A question notice can be missing.

| Wake | Do |
|---|---|
| Plan from gate 1 | Check paths, interfaces, failure cases and tests against the plan and siblings. Resolve deviations and send corrections before approving edits. |
| Child asks a question | Read and answer it with `t3_pending_request`, when the plan, the ledger or the repo's rules settle it. Resolve implementation choices yourself. Bundle only decisions requiring the user. Record the decision and send it to every child it affects. |
| Child reports DONE | Verify, below. |
| BLOCKED question | Answer immediately via `t3_pending_request`. Give a fix, narrow scope or let unaffected work continue while you ask the user. |
| BLOCKED report | Clarify, narrow scope or replace. On repeat, scout or ask the user. |
| Missing status, interrupted or failed | Read recent messages once. Resend once or replace. |
| Quota, auth, outage or unavailable model | Reviewer: fill per global Models, with the disclaimer. Builder: replace within your family, else report. |
| PR event | Send the failed check, finding or conflict to the child that owns the PR, one message per round. |
| Heartbeat | See below. |

Talk to a child with `t3_thread_send`, `mode: "auto"`:

- A finished child keeps its context, and the send returns a new `taskId`. Save
  it: `task_cancel` needs the latest one.
- A running child reads a steered message between tool calls. If the reply says
  `queued` and it cannot wait for the end of the turn, use `t3_queue` with
  `promote_to_steer`. `mode: "steer"` fails while a child is still starting.
- Replace a child that went wrong twice or is bloated: cancel it, have its work
  pushed, remove its worktree, then dispatch a new child on that branch with
  what was tried.
- Reviews and scouts are always a new `delegate_task`, never a send.

### Blockers

Keep one `Blockers:` entry per task and blocker. Notify the user once for
delays, lost coverage or decisions, then only if impact grows. Clear on
recovery or DONE.

Only AskUserQuestion reaches the lead mid-turn. Claude hooks prompt on repeated
access, auth, quota, network or missing-tool failures and nudge once on missing
status. Other providers rely on the brief and heartbeat.

### Verify

A report is a claim. Before a task counts as done:

1. Run `scripts/lead-check` from the `proof-check` skill directory (absolute
   path) with `--final --repo <worktree> --base <sha> --head <PR head from
   pull_request_read> --owns <ledger Owns> --ids <ledger C-ids> --proof <ledger Proof>`, base from the
   ledger. Never take input from the child's report. FAILs go
   back to the child. Facts only, not intent. Skip for research and `noop`.
2. Apply the global Review rounds policy to the PR head. Count the
   builder's completed rounds once. For missing rounds use the corresponding
   focus and the `precision-review` contract with an authorized reviewer,
   or review locally for Light. Report unavailable independent coverage.
3. Personally inspect the final diff and tests against the plan. Check
   correctness, simplicity, error handling, compatibility and test strength.
   Send concrete findings and required checks to the owner together. Inspect
   fixes and refresh head evidence. Count existing review rounds toward the
   same budget. Record your verdict, final head, checks inspected and unresolved
   risks in the ledger. Never restart review at handoff or approve unresolved gaps.

Then call `watch_pull_request` with the PR's `url` from this thread, because
children cannot. Use `until: "merged"` only under full send. `babysit-pr`, or
the repo's own PR skill, says what counts as ready. The fixing stays with the
child.

When a task lands, check that the remaining tasks still make sense, tell running
children about any interface that changed, have children based on its branch
rebase, and dispatch what it unblocked.

### Heartbeat

A hung child never wakes you, and a blocked one may not. After the first dispatch, create one
`schedule_task`: `interval` of 20 minutes (or `freshSession: true` reading the
ledger), `bindToCurrentThread: true`, prompt `orch heartbeat: <ledger path>`.
Each time, list every running child's pending questions and answer them. If
the ledger's last message check is missing or over an hour old, also read each building
child's recent messages once (`limit: 5`, `maxCharsPerItem: 500`) and record the
time; steer one that is stuck, off task or outside its paths.
All well: end the turn silently. `delete_scheduled_task` while no child runs or
you wait only on the user.

## Stay on task

The goal is fixed. New ideas go under `Found`, never into a brief. Change the
plan only when the goal needs it, and tell the user. Work added mid-run becomes
a new task unless it changes what a running child builds.

Report plan changes, decisions needed, and the end. For status, print the ledger
table with each thread's `link`.

## 4. Hand back

1. Check the whole against "Done when". If PRs meet only together, one child
   proves them integrated.
2. Unwatch every PR, delete the heartbeat, cancel anything still running.
3. Remove the worktree of each merged or dropped task once `git status` is clean
   and nothing is unpushed. Keep those with an open PR.
4. Report **Needs from you** (decisions, PRs in merge order), **Done** (task, PR,
   proof in one line) and **Found**. Delete the ledger when all is merged or dropped.
