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

## Stay small

You do not edit project files, run gates, read diffs or CI logs, or explore
code; those are child tasks. You may read:

- the ledger, the ticket or spec, and child reports
- `pull_request_read`, and `git log --oneline` or `git diff --stat` of a child
  branch
- a child's recent messages: `t3_thread_read` with `limit: 5` and
  `maxCharsPerItem: 500`

If you need to know how the code works before you can plan, send a scout: one
`delegate_task` with `role: "research"`, sized as in Dispatch, that answers
your questions in under 40 lines. The same goes for a failure you cannot place.

## 1. Plan

Write the goal and what done means, in the user's terms. Split the work into
tasks that each end in one PR or one answer. Give every task numbered
acceptance criteria (C1, C2), what is out of scope, the paths it owns (exact
files or `dir/`, no globs), and what it depends on. Two
tasks that write the same paths, migrations or generated code run one after the
other. Work that is one PR is one task: do not split it to look busy. If the
whole request is one small task, say so and do it without children.

Show the user the plan with `send_to_user`. Continue unless a choice changes the
result or a repo step needs approval (a new ticket): settle those in one
`AskUserQuestion` before dispatch.

Keep a ledger at `<git-dir>/orch/<slug>.md`, where `<git-dir>` is
`git rev-parse --absolute-git-dir`. It is never committed and survives a reboot.
Outside a git repo use `/tmp/claude/orch/<slug>.md`.

```
Goal: …   Done when: …   Mode: full stop   Heartbeat: <scheduledTaskId>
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
(shared for scouts) and explicit target ID/options. Max three builds, two with heavy gates.

Pick the smallest capable model. Use Haiku for scouts and simple tasks, Sonnet
for builds, Opus only for demonstrated need at minimum sufficient effort.
Honor user choices, required seats, fixed comparisons and provider limits.
Report unavailable models or quota failures without retries or substitutions.

Children inherit committed HEAD only, without chat history. Name the base
and keep the exact first line below to activate child hooks.

```
[ai-setup:orch-child v1]
You are a child session led by the thread that started you. The user approved
child sessions making edits: this worktree is yours, and you make its edits.
Goal of the epic: <one sentence>
Your task: <task>. Done when: <C1.. criteria>. Base: <sha>. Proof: /tmp/claude/<slug>/proof/.
Commit, then prove on that head: one file per C-id, `diff.patch` rewritten after
every later commit. Your lead runs lead-check at DONE.
Owns: <paths>. Out of scope: <list>. Needs: <interfaces from other tasks>.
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
GATE 1: read the code, then end your turn with PLAN and a plan of 15 lines or
fewer: approach, files, tests, how you will prove it, risks. Edit nothing yet.
GATE 2: once approved, build it, prove it, get it reviewed, open the PR, tear
down what you started, and end your turn with:
DONE or BLOCKED; what changed (3 lines); proof: command and observed result;
review outcome; deviations from the plan; found.
Every turn ends with PLAN, DONE or BLOCKED, unless it only waits on your own
delegates. Your lead sees nothing else.
Last line, if there is a PR: PR <url>, head <sha>, checks and reviews <state>
Every report: 30 lines or fewer, no diffs, no logs.
```

Drop gate 1 only for mechanical tasks: it is where drift is cheapest to stop.
After dispatch, end your turn.

## 3. Lead

T3 wakes you. Never poll, sleep or wait on a child.

| Wake | Do |
|---|---|
| Plan from gate 1 | Check it against the goal, the criteria and the other tasks. Reply "approved", or say what to change. |
| Child asks a question | Read and answer it with `t3_pending_request`, when the plan, the ledger or the repo's rules settle it. Otherwise ask the user first. Record the decision and send it to every child it affects. |
| Child reports DONE | Verify, below. |
| BLOCKED question | Answer immediately via `t3_pending_request`. Give a fix, narrow scope or let unaffected work continue while you ask the user. |
| BLOCKED report | Clarify, narrow scope or replace. On repeat, scout or ask the user. |
| Missing status, interrupted or failed | Read recent messages once. Resend once or replace. |
| Quota, auth, outage or unavailable model | Report the missing seat. Never retry or substitute. |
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
2. Unless the task is mechanical, a fresh read-only reviewer child checks the PR
   against the criteria under the `precision-review` contract, without seeing
   the builder's report. It returns APPROVE or numbered findings. Skip it if the
   repo's pre-PR review, `sol-loop` or `council` already covered this head.
3. Real findings go back to the builder. After three rounds, the user decides.

Then call `watch_pull_request` with the PR's `url` from this thread, because
children cannot. Use `until: "merged"` only under full send. `babysit-pr`, or
the repo's own PR skill, says what counts as ready. The fixing stays with the
child.

When a task lands, check that the remaining tasks still make sense, tell running
children about any interface that changed, have children based on its branch
rebase, and dispatch what it unblocked.

### Heartbeat

A hung child never wakes you. After the first dispatch, create one
`schedule_task`: `interval` of 60 minutes (or `freshSession: true` reading the
ledger), `bindToCurrentThread: true`, prompt `orch heartbeat: <ledger path>`.
Each time, read every building child's recent messages once (`limit: 5`,
`maxCharsPerItem: 500`); steer one that is stuck, off task or outside its paths.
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
