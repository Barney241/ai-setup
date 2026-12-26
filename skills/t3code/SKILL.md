---
name: t3code
description: Use under T3 Code before calling t3_background_wait or pull_request_create, when waiting on delegated children, starting a thread for bugs you found, starting a job that must outlive the turn, or running heavy work while the host is overloaded.
---

# T3 Code tools

Load each T3 tool with `ToolSearch` (`select:mcp__t3-code__<name>`) before its first call.

## `t3_background_wait`

Call it with exactly `{"taskIds": ["<id>"]}`, the id of a `run_in_background` Bash call or Monitor that still runs. It returns at once. Then end the turn, and T3 wakes you when the shell exits. `waiting: false` clears it. Not for `Agent` or `delegate_task` ids, finished tasks or dev servers.

## Blocked children

The notice that a child is blocked can go missing. Once per turn, before you end it with children running, call `t3_pending_request` with `action: "list"` and the child's `threadId` (plus `environmentId` on another device). Never loop on it.

| Child state | Do |
|---|---|
| Pending question | `read` it, then `respond` if the task, repo or user settles it. Else ask the user once, all open questions bundled. `t3_thread_send` does not answer it. |
| Permission approval (`pendingApproval`; not in the list) | You cannot approve it. Send the user the child's `link` at once. |
| Turn ended with a question or BLOCKED | Not done. Answer with `t3_thread_send` or replace it. |
| Silent since the last check | Read its latest messages once with `t3_thread_read`. |

Before you end a turn with children running, create one `schedule_task` every 20 minutes with `bindToCurrentThread: true` and the prompt `blocked-children check`, unless one exists. Keep its id and delete it by that id when the last child finishes, never by one from `list_scheduled_tasks`: other threads use the same prompt. Brief read-only reviewers and native subagents to return open questions in their report, and skip the check for them.

## `pull_request_create`

It pushes this thread's branch in this thread's repository, not the branch your shell is in.

- Another branch: pass `head: "<branch>"`; a worktree must have it checked out.
- Another repository or clone: `gh pr create --head <branch> --base <base>` there, then `link_pull_request` with the URL.
- `could not record it as the branch's upstream`: the push worked. Don't call it again or touch `.git/config.lock`. Use `gh pr create`, then `link_pull_request`.
- Check first that `git log --oneline origin/<base>..<branch>` is not empty.

## Thread for side findings

The global side findings rule is the user's standing request for this thread. One thread and one PR per repo for everything you found, at the end of your own work:

1. Confirm each on the default branch. Look for existing work: `gh pr list --search`, `gh issue list --search`, `t3_thread_search`.
2. Look for an open findings thread: `t3_thread_search` for `Side findings`, then `list_thread_pull_requests` with the `threadId` of a title match. PR open or none yet: send your message there with `t3_thread_send` and go to step 6.
3. Get the default branch: `gh repo view --json defaultBranchRef -q .defaultBranchRef.name`.
4. Read your own model and effort: `t3_thread_configure` without arguments.
5. Call `t3_thread_launch` with the title `Side findings: <repo>`, `message` and `workspaceStrategy: {"type": "worktree", "baseRef": "origin/<default>", "startFromOrigin": true}`. If your effort is above medium, add `modelSelection` with the same `instanceId` and `model` and `"options": {"effort": "medium"}`. Another repo: add its `projectId` from `t3_project_list`, or only list the findings if it is not there.
6. Don't wait for it. Put its `link` in your report. Send later findings to the same thread.

The message must stand alone: a numbered list with, for each finding, what is wrong, the command and its output, `file:line`, the commit, what should happen. End it with:

```
Build here, Light verification, stop at Green PR.
One PR for the whole list, one commit per finding. Show each failing first.
Not a bug, or already fixed? Say so and skip it. Nothing left? Stop without a PR.
More findings may arrive here. Add them to the same PR.
List anything else you find. Start no threads.
```

## Jobs that must survive a T3 restart

T3 stops leftover agent processes when it restarts, `setsid` and `nohup` included. Start such a job as its own unit, with the sandbox bypass:

```
systemd-run --user --collect --quiet --unit=<job> --working-directory=<worktree> \
  -p StandardOutput=file:/tmp/claude/<job>.log -p StandardError=file:/tmp/claude/<job>.log \
  -- direnv exec <worktree> bash -c '<cmd>; touch /tmp/claude/<job>.done'
```

Wait on the `.done` file with one `run_in_background: true` Bash until-loop and pass its id to `t3_background_wait`. Stop it with `systemctl --user stop <job>`.

## Offload when this host is overloaded

Overloaded: the 1-minute load in `/proc/loadavg` is above `nproc`. Check it before a full gate, a build or a new delegate. Edits, focused tests and gates that `local-gate` already routes stay here. A child never offloads again.

1. `t3_environment_links`, then `t3_environment_read` per reachable device: need pressure `none` and 8 GB free. Prefer the lowest `cpuUsedPercent`.
2. `t3_project_list` there: match `repositoryIdentity.canonicalKey`. Not set up: next device, and don't set it up unasked.
3. `orchestrator_capabilities` with that `environmentId`, because ids differ.
4. Push your branch, then `delegate_task` with `target.environmentId`, `target.projectId`, `isolation: "worktree"`, `mode: "async"`. Start the task with `git fetch origin <branch> && git switch --detach <sha>`. May not push: paste `git diff --binary <base>` and the base commit.

For a gate give the exact command and ask for `git rev-parse HEAD`, exit code, skipped tests with reasons and failing output verbatim, no edits. Another commit or no exit code is unverified; run a test skipped there here. No device fits: run it here and say so. Never run one gate in both places. `t3_thread_handoff` only when the user agrees.

## Sandbox flake on shared dirs

`bwrap: Can't find source path …/.claude/…` is a race between sessions, not a denial. Re-run the command once, still sandboxed.
