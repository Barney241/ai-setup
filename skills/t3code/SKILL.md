---
name: t3code
description: Use under T3 Code before calling t3_background_wait or pull_request_create, starting a job that must outlive the turn, or running heavy work while the host is overloaded.
---

# T3 Code tools

T3 tools are deferred: load each with `ToolSearch` (`select:mcp__t3-code__<name>`) before the first call, or the call fails with "No such tool available".

## `t3_background_wait`

It never blocks. It marks the thread Working, returns `matched` at once, and T3 wakes you when the shell exits. After it returns, end the turn.

- Arguments are exactly `{"taskIds": ["<id>"]}` (1–20 ids), plus optional `waiting: false` to clear. `taskId`, `task_id`, `task_ids` and `reason` are rejected.
- Pass only the id that a `run_in_background: true` Bash call or a Monitor returned, while it is still running. If its completion notification already arrived, don't call it.
- Never pass an `Agent` subagent id (17 hex chars) or a `delegate_task` id; that fails with "Failed to update the awaited background work". Delegates wake you through their `next`; native subagents notify on completion.
- Never use it for dev servers or for anything you leave running after the turn.

## `pull_request_create`

It pushes the thread's own branch (the thread worktree's HEAD), not the branch your shell is in.

- If you committed in another worktree or branch, pass `head: "<branch>"`.
- Check first that `git log --oneline origin/<base>..<branch>` is not empty. A call without commits still pushes the branch, which leaves a stray remote branch.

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
