---
name: t3code
description: Use under T3 Code before calling t3_background_wait or pull_request_create, or starting a job that must outlive the turn.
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
- If the push succeeded but recording upstream failed, fetch that branch and verify `origin/<branch>` matches the intended local head. With no existing upstream, run `git branch --set-upstream-to=origin/<branch> <branch>`, check for an existing PR and retry creation once if needed. Stop on a mismatch or denied write.

## Jobs that must survive a T3 restart

Every agent runs in T3's own systemd scope, and T3 stops leftover agent scopes when it restarts. `setsid`, `nohup` and `disown` don't leave that cgroup, so those jobs die with the scope. When a long job needs the sandbox bypass or must survive a restart, start it as its own user unit (with the sandbox bypass):

```
systemd-run --user --collect --quiet --unit=<job> --working-directory=<worktree> \
  -p StandardOutput=file:/tmp/claude/<job>.log -p StandardError=file:/tmp/claude/<job>.log \
  -- direnv exec <worktree> bash -c '<cmd>; touch /tmp/claude/<job>.done'
```

The unit starts with a clean environment from the user manager, so `direnv exec` loads the repo's env. Wait on the `.done` file with one `run_in_background: true` Bash until-loop, then call `t3_background_wait` with that Bash task's id. Stop it early with `systemctl --user stop <job>`.

## Sandbox flake on shared dirs

`bwrap: Can't find source path …/.t3/userdata/attachments/.claude/…` (or `~/go/.claude/…`) is a Claude Code race between concurrent sessions over a directory they all share. It is not a denial. Re-run the same command once, still sandboxed.
