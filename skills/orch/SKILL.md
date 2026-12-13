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

You do not edit project files, run gates, read diffs, read CI logs or explore
code. Each of those is a child task. You may read:

- the ledger, the ticket or spec, and child reports
- `pull_request_read`, and `git log --oneline` or `git diff --stat` of a child
  branch
- a child's recent messages: `t3_thread_read` with `limit: 5` and
  `maxCharsPerItem: 500`

If you need to know how the code works before you can plan, send a scout: one
`delegate_task` with `role: "research"` that answers your questions in under 40
lines. The same goes for a failure you cannot place.

## 1. Plan

Write the goal and what done means, in the user's terms. Split the work into
tasks that each end in one PR or one answer. Give every task acceptance
criteria, what is out of scope, the paths it owns, and what it depends on. Two
tasks that write the same paths, migrations or generated code run one after the
other. Work that is one PR is one task: do not split it to look busy. If the
whole request is one small task, say so and do it without children.

Show the user the plan with `send_to_user`. Continue unless a choice changes the
result or a repo step needs their approval, such as a new ticket. Settle those
in one `AskUserQuestion` before you dispatch.

Keep a ledger at `<git-dir>/orch/<slug>.md`, where `<git-dir>` is
`git rev-parse --absolute-git-dir`. It is never committed and survives a reboot.
Outside a git repo use `/tmp/claude/orch/<slug>.md`.

```
Goal: …   Done when: …   Mode: full stop   Heartbeat: <scheduledTaskId>
Decisions: one line each, with who made it
Blockers: <task> · <blocker> · since <time> · told user yes/no
Found: one line each
| Task | State | Owns | Needs | childThreadId | taskId | Branch | PR @ head |
```

States: planned, planning, building, pr-open, ready, merged, dropped. Update the
ledger before you end a turn that changed anything. After a compaction or a
restart, read it first. It is the truth, not your memory.

## 2. Dispatch

Call `orchestrator_capabilities` once, then one `delegate_task` per task:
`isolation: "worktree"`, `mode: "async"`, a short `title`, and `target` omitted
so the child inherits your model. Use another model only if the user asked. At
most three children build at once, two if their gates are heavy. A scout uses
the shared checkout.

The worktree starts at your HEAD, which is rarely the right base, and leaves
uncommitted edits out. So the brief names the base. Children get no history.
Keep the brief's first line exactly as written: it turns on the child hooks.

```
[ai-setup:orch-child v1]
You are a child session led by the thread that started you. The user approved
child sessions making edits: this worktree is yours, and you make its edits.
Goal of the epic: <one sentence>
Your task: <task>. Done when: <criteria>.
Owns: <paths>. Out of scope: <list>. Needs: <interfaces from other tasks>.
Already decided: <decisions>. Ticket: <id or none>.
Start: git fetch origin && git switch -c <branch> <origin/base or sibling branch>
Follow AGENTS.md and .agents/ai-setup.md, including the checks, live
verification and pre-PR review. You may start the subagents that review needs.
Stay on this task. Found something else? One line in your report, no edit.
Unclear, or the plan turns out wrong? AskUserQuestion, with your recommendation
first. It reaches your lead. Never guess a product decision.
Blocked by something outside your code (access, auth, quota, a missing tool or
service), or the same failure twice? AskUserQuestion at once, not at the end:
BLOCKED <task>; last good step; blocker; attempts; impact; next step you
recommend. Keep working on what it does not block. A red test you are fixing
is not a blocker.
Never merge, enable auto-merge or watch a PR. If a skill says to watch or
babysit, stop there: your lead does it.
GATE 1: read the code, then end your turn with PLAN and a plan of 15 lines or
fewer: approach, files, tests, how you will prove it, risks. Edit nothing yet.
GATE 2: once approved, build it, prove it, get it reviewed, open the PR, tear
down what you started, and end your turn with:
DONE or BLOCKED; what changed (3 lines); proof: command and observed result;
review outcome; deviations from the plan; found.
Every turn ends with PLAN, DONE or BLOCKED. Your lead sees nothing else.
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
| Child asks BLOCKED | Resolve it, re-scope, or ask the user. Add a `Blockers:` line keyed by task and blocker unless that key is already there. |
| Child reports BLOCKED or fails | Clarify, re-scope or replace it. The same failure twice means the task is wrong: send a scout or ask the user. |
| Child ends with no PLAN, DONE or BLOCKED, ends `interrupted` or `failed`, or its provider fails (quota, auth, outage, `model_unavailable` at dispatch) | Treat it as BLOCKED. Read its recent messages once, then resend once or replace it. A quota failure is a missing seat: report it, never substitute a model. |
| PR event | Send the failed check, finding or conflict to the child that owns the PR, one message per round. |
| Heartbeat | See below. |

Talk to a child with `t3_thread_send`, `mode: "auto"`:

- A finished child keeps its context, and the send returns a new `taskId`. Save
  it: `task_cancel` needs the latest one.
- A running child reads a steered message between tool calls. If the reply says
  `queued` and it cannot wait for the end of the turn, use `t3_queue` with
  `promote_to_steer`. `mode: "steer"` fails while a child is still starting.
- Replace a child that went wrong twice or whose context is bloated. Cancel it,
  have its work committed and pushed, remove its worktree so the branch is free,
  then dispatch a new child on that branch with what was tried.
- Reviews and scouts are always a new `delegate_task`, never a send.

### Blockers

Tell the user about a blocker when it delays "Done when", drops planned
coverage, or needs their decision, once per `Blockers:` key. The rest stays in
the ledger. Delete the line when the child reports progress past it or DONE.

What reaches you while a child runs is its AskUserQuestion. Anything else
arrives only when its turn ends. In a Claude child the ai-setup plugin backs
the brief: a second identical access, auth, quota, network or missing-tool
failure prompts it to ask you, and a turn that ends without a status is sent
back once. Codex, Antigravity and other children have only the brief, so the
heartbeat is what catches them.

### Verify

A report is a claim. Before a task counts as done:

1. The PR is at the reported head, its files stay inside the task's paths, and
   the proof covers each acceptance criterion.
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
On each one, read every building child's recent messages once (`limit: 5`,
`maxCharsPerItem: 500`). Is it moving, on its task, and inside its paths? Steer
it if not. If all is well, end the turn without a message. Delete the heartbeat
with `delete_scheduled_task` while no child is running or you wait only on the
user.

## Stay on task

The user's goal is fixed. A new idea or finding goes under `Found`, never into a
brief. Change the plan only when the goal cannot be met without it, and tell the
user. Work the user adds mid-run becomes a new task, unless it changes what a
running child is building.

Report when the plan changes, when you need a decision, and at the end. Asked
for status, print the ledger table with each thread's `link`.

## 4. Hand back

1. Check the whole against "Done when", not only each task. If the PRs meet only
   together, one child proves them integrated.
2. Unwatch every PR, delete the heartbeat, and cancel anything still running.
3. Remove the worktree of each merged or dropped task, once `git status` there
   is clean and nothing is unpushed. Keep those with an open PR.
4. Report **Needs from you** (decisions, PRs in merge order), **Done** (task, PR,
   proof in one line) and **Found**. Delete the ledger once every task is merged
   or dropped.
