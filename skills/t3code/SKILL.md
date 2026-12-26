---
name: t3code
description: Use under T3 Code before calling t3_background_wait or pull_request_create, when waiting on delegated children, starting a thread for bugs you found, starting a job that must outlive the turn, or running heavy work while the host is overloaded.
---

# T3 Code tools

T3 tools are deferred: load each with `ToolSearch` (`select:mcp__t3-code__<name>`) before the first call, or the call fails with "No such tool available".

## `t3_background_wait`

It never blocks. It marks the thread Working, returns `matched` at once, and T3 wakes you when the shell exits. After it returns, end the turn.

- Arguments are exactly `{"taskIds": ["<id>"]}` (1–20 ids), plus optional `waiting: false` to clear. `taskId`, `task_id`, `task_ids` and `reason` are rejected.
- Pass only the id that a `run_in_background: true` Bash call or a Monitor returned, while it is still running. If its completion notification already arrived, don't call it.
- Never pass an `Agent` subagent id (17 hex chars) or a `delegate_task` id; that fails with "Failed to update the awaited background work". Delegates wake you through their `next`; native subagents notify on completion.
- Never use it for dev servers or for anything you leave running after the turn.

## Blocked children

T3 normally sends "Delegated task … is blocked on a question". Do not rely on it alone. It has gone missing, mostly when the child asked right after its own delegate returned, and children waited up to 82 minutes.

Once per turn, before you end it with children running, check each running child. Use `t3_pending_request` with `action: "list"` and the child's `threadId`, plus `environmentId` for a child on another device. Never loop or sleep on it. The list does not show permission approvals: on the scheduled check, if it is empty and the child has reported nothing since the last check, read its latest messages once with `t3_thread_read`.

| Child state | Do |
|---|---|
| Pending question | `read` it, then `respond` when the task, the repo or the user's instructions settle it. Otherwise answer every other child first, then ask the user once with all open questions bundled, and respond. `t3_thread_send` does not answer it. |
| Waiting on a permission approval (`pendingApproval` in a delegate result) | You cannot approve it. Tell the user at once, with the child's `link`. |
| Ended its turn with a question or BLOCKED | It is not done. Answer with `t3_thread_send`, or replace it. |
| Has children of its own | It answers them. If it is stuck on one, tell it which. |

A native subagent cannot be answered while it runs. Brief it to return an open question as its result, then start it again with the answer.

If you end a turn with children running, a lost notice leaves you both waiting. Create one `schedule_task` every 20 minutes with `bindToCurrentThread: true` and the prompt `blocked-children check`, unless one (such as the `orch` heartbeat) already exists. Keep the id it returns. Brief read-only reviewers and scouts to ask nothing and return open questions in their report, then skip the check for them. Delete it by that id when the last child finishes. A check that finds no running child does the same and ends silently. Never pick the id from `list_scheduled_tasks`: other threads' checks have the same prompt.

## `pull_request_create`

It pushes the thread's own branch (the thread worktree's HEAD), not the branch your shell is in.

- It only serves this thread's repository. If you committed on another branch, pass `head: "<branch>"`, and that branch must be checked out in one of the repository's worktrees.
- For another repository or a separate clone, don't call it. Run `gh pr create --head <branch> --base <base>` there, then `link_pull_request` with the URL.
- `Pushed <branch> …, but could not record it as the branch's upstream`: the push worked, and a second call fails the same way. The sandbox holds `.git/config.lock`, so leave that file and the upstream alone. Run `gh pr create --head <branch> --base <base>`, then `link_pull_request` with the URL.
- Check first that `git log --oneline origin/<base>..<branch>` is not empty. A call without commits still pushes the branch, which leaves a stray remote branch.

## Thread for side findings

The global Side findings rule is the user's standing request for this thread. Use one thread and one PR per repo for everything you found, at the end of your own work:

1. Confirm each finding on the default branch, then look for an open PR, issue or thread about it: `gh pr list --search`, `gh issue list --search`, `t3_thread_search`.
2. Look for a findings thread that is still open: `t3_thread_search` for `Side findings`, then `list_thread_pull_requests` with the `threadId` of a match on the title. If its PR is open or it has none yet, send your message there with `t3_thread_send` and go to step 5. If its PR is merged or closed, start a new thread.
3. Get the default branch: `gh repo view --json defaultBranchRef -q .defaultBranchRef.name`. A wrong `baseRef` fails the launch, and some repos use `master`.
4. Call `t3_thread_launch` with the title `Side findings: <repo>`, a `message` and `workspaceStrategy: {"type": "worktree", "baseRef": "origin/<default>", "startFromOrigin": true}`. For another repo add its `projectId` from `t3_project_list`. If it is not set up there, only list the findings. The thread inherits your model and effort. Read them first with `t3_thread_configure` without arguments. If your effort is above medium, pass `modelSelection` with the same `instanceId` and `model` and `"options": {"effort": "medium"}`.
5. Do not wait for it or set `notifyOnCompletion`. Put its `link` in your report. If you find more later, send it to the same thread.

The thread knows nothing of yours. The message is a numbered list. Each finding gives what is wrong, the command and its output, `file:line`, the commit you saw it on and what should happen instead. End it with:

```
Build here, Light verification, stop at Green PR.
One PR for the whole list, one commit per finding. Show each failing first.
Not a bug, or already fixed? Say so and skip it. Nothing left? Stop without a PR.
More findings may arrive here. Add them to the same PR.
List anything else you find. Start no threads.
```

## Jobs that must survive a T3 restart

Every agent runs in T3's own systemd scope, and T3 stops leftover agent scopes when it restarts. `setsid`, `nohup` and `disown` don't leave that cgroup, so those jobs die with the scope. When a long job needs the sandbox bypass or must survive a restart, start it as its own user unit (with the sandbox bypass):

```
systemd-run --user --collect --quiet --unit=<job> --working-directory=<worktree> \
  -p StandardOutput=file:/tmp/claude/<job>.log -p StandardError=file:/tmp/claude/<job>.log \
  -- direnv exec <worktree> bash -c '<cmd>; touch /tmp/claude/<job>.done'
```

The unit starts with a clean environment from the user manager, so `direnv exec` loads the repo's env. Wait on the `.done` file with one `run_in_background: true` Bash until-loop, then call `t3_background_wait` with that Bash task's id. Stop it early with `systemctl --user stop <job>`.

## Offload when this host is overloaded

Overloaded means the 1-minute load in `/proc/loadavg` is above `nproc`. Check it before a full gate, a build, or a new delegate or review. Don't judge this host by `machine` in `t3_environment_read`: it has shown pressure `none` at four times that load.

Edits, searches, focused tests and gates that `local-gate` already routes to a worker stay as they are. A child works where its lead placed it and never offloads again.

1. `t3_environment_links`: keep the `reachable` devices.
2. `t3_environment_read` with each `environmentId`: drop any with pressure other than `none` or under 8 GB available memory. Prefer the lowest `cpuUsedPercent`, then the most CPUs.
3. `t3_project_list` on that device: match the repo by `repositoryIdentity.canonicalKey` and keep its `id`. Not there: try the next device and name the gap in your report. Don't set the project up unasked.
4. `orchestrator_capabilities` with that `environmentId`: provider instance ids differ between devices.
5. `delegate_task` with `target.environmentId`, `target.projectId`, provider and model from step 4, `isolation: "worktree"`, `mode: "async"`. Then follow its `next`.

The child's worktree starts from that device's own checkout, so your commits and edits are not in it. Commit and push your branch first, then start the task with `git fetch origin <branch> && git switch --detach <sha>`. If you may not push yet, paste `git diff --binary <base>` into the task, with the base commit to apply it on.

For a gate, also give the exact command. Ask for `git rev-parse HEAD`, the exit code, the skipped tests with reasons, and the failing output verbatim, with no edits. A result for another commit, or without an exit code, is unverified. So is a required test the device skipped, often because a tool is missing there: run that test here.

No device fits, or the delegate fails to start: run it here as usual and say so. Never start the same gate in both places.

When most of the remaining work is heavy, suggest moving the whole thread. Call `t3_thread_handoff` only once the user agrees.

## Sandbox flake on shared dirs

`bwrap: Can't find source path …/.t3/userdata/attachments/.claude/…` (or `~/go/.claude/…`) is a Claude Code race between concurrent sessions over a directory they all share. It is not a denial. Re-run the same command once, still sandboxed.
