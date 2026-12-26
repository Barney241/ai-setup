---
name: harness-guards
description: Use when Bash fails with sandbox, worktree guard, permission, dcg, or E2BIG errors.
---

# Harness guards

A rejection is expensive: the whole rejected command comes back into
context. Getting it right the first time is cheaper than a clever retry.

## Worktree guard

In a worktree session the harness must statically prove a command stays
inside the worktree. It rejects commands that mix paths with constructs it
cannot resolve: `$(…)`, indirect `$VAR` paths, `for`/`while` loops and
heredocs that touch paths. Chaining with `;` and `&&`, pipes, plain `$HOME`
and literal absolute paths for reads are fine.

- If a simple command is rejected, split it into plain separate calls.
- Anything with a loop, a heredoc, or more than two path-touching steps:
  write it to a script with the Write tool, then `bash <script>`. Do that
  first, not after a rejection.
- The guard cannot see inside the script, so its confinement becomes yours:
  every path the script writes stays inside the worktree or the session's
  scratch dir.
- Never use a script to get a rejected command past a guard. That is the
  one case where the rejection was telling you something true.
- Write and Edit are confined to the session's worktree.

## dcg (destructive-command guard)

dcg blocks by what a command would destroy, and blocks what it cannot read.
It sees the outer command string, and the file behind `psql -f`.

- `rm -rf`, `git checkout -- <path>` and `git reset --hard` are blocked.
  Reach the same state another way: re-run the generator, write into a fresh
  directory, commit first, or hand the user the exact command.
- `cmd > "$TMPDIR/out"` works. A truncating redirect under `$HOME` or `/etc`
  or into `.git` stays blocked.
- A rule ending in `unverified` or `dynamic` means dcg could not read the
  command. Spell it out: literal paths and branch names, the script in a file
  written with the Write tool, SQL in a file that exists before `psql -f`.
- `DCG could not complete safety evaluation` means the host was busy. Run the
  same command once more.
- Everything dcg forbids stays forbidden inside a script.

## Kubeconfigs and secret output

The secrets guard blocks Read, Edit, Write and dumping readers (`cat`, `jq`,
`yq`, `base64` …) on kubeconfigs: `k3s.yaml`, anything under `rancher/k3s`
or `rancher/rke2`, and files directly in a `.kube` dir (`.kube/cache/` is
fine). It also blocks `kubectl config view --raw|--flatten` and
`kubectl get secret(s)` with `-o yaml|json|jsonpath|go-template`. The
sandbox cannot read `/etc/rancher/k3s` or `/etc/rancher/rke2`.

- List names, never values: `kubectl config get-contexts`,
  `kubectl config view` (redacted), `kubectl get secrets`. Printing secrets
  with `-o yaml|json|jsonpath|go-template|template|custom-columns` is
  blocked, including key listings through `jsonpath` and `jq`.

## Sandbox

- Never disable the sandbox preemptively. Most commands work sandboxed. Use
  the bypass only after a real sandbox error (`Operation not permitted`,
  `Read-only file system`, a blocked host), and name the error.
- `bwrap: Can't find source path` or `Can't open source` is a start-up race
  between sessions, not a denial. Run the same command once more, sandboxed.
- TCP to localhost is blocked. A local database or dev server that "refuses
  connections" is usually up. Check `docker ps` before concluding it is down,
  then run the client with the bypass.
- Bash cannot write `.claude/` config, skills or `.mcp.json`. The Edit and
  Write tools can. To delete one, hand the user the exact `rm` line.
- A sandboxed command has its own PID namespace and cannot see processes
  started with the bypass. Watch the job's log file, not `pgrep`.
- Long jobs that need the bypass: a `systemd-run --user` unit (recipe in
  `t3code`), then one `run_in_background: true` Bash loop until its `.done`
  file exists.
- A `cd` outside the working directories moves later calls there, and "no such
  file" then looks like a missing file. Run a command elsewhere in a subshell:
  `(cd <dir> && …)`.

## E2BIG on every Bash call

Each Bash call carries two things in one argument, capped near 128KB: the
session's env files (`~/.claude/session-env/<session>/*.sh`, written by
SessionStart hooks) and the sandbox profile. The error prints the size. Find
which one grew before changing anything:

- The size climbs after each restart, resume or compaction, or the call fails
  with the sandbox bypass too: a hook is appending to `CLAUDE_ENV_FILE`.
  `wc -c ~/.claude/session-env/<session>/*.sh` shows it, and
  `ai-setup doctor` flags it on any host. Never read those files: they hold
  exported tokens. Restarting adds another copy. Fix the hook so it writes
  the same small content on every start, then keep only the last line of the
  large file.
- Only sandboxed calls fail and the size tracks the number of registered
  worktrees: prune finished worktrees, then start a fresh session.

A hook that loads a dev shell writes the export to a file of its own and
leaves one `source` line in `CLAUDE_ENV_FILE`, as `load-project-direnv.sh`
does, so its share of the argument stays constant.

## Processes

`pgrep -f` and `pkill -f` match their own shell. Bracket one character:
`pgrep -f '[m]y-job'`. Never `pgrep -fa`: it prints full command lines,
exported secrets included.

## Scratch files

Use the Write tool or a per-session scratch path (`$TMPDIR/<task>/`). The
shared `/tmp/claude/` is used by every session: fixed names collide, and
`python /tmp/claude/x.py` imports any module another session left there.

## Approval prompts

A prompt nobody answers within 10 minutes is refused. Do the work that does not
depend on it and end with the exact command that needs a yes.

## Git

- `git -C <dir> …` for another checkout. `cd <dir> && git …` can stop the session
  for an approval, because Claude Code distrusts hooks in a new directory.
- Never bare `git stash` / `git stash pop`. The stash stack is shared across
  every worktree. Prefer a WIP commit. If you must stash:
  `git stash push -u -m "<unique-tag>"`, capture the SHA from
  `git stash list --format='%H %gs'`, restore with `git stash apply <sha>`.
- Delete only branches you created or that are merged, by literal name.
  Deleting an unmerged branch orphans its commits.
- When the user asked for or allowed a merge, run `gh pr merge`. `--admin` or
  red checks need the user to say so for that PR. Delete a remote branch with
  `git push origin --delete <branch>`. Merges and deletes through `gh api` are
  blocked because nothing checks them, so use these two instead.
- Worktrees share refs, so fetch from your own. `FETCH_HEAD: Read-only file
  system` means you fetched in a sibling worktree or another checkout. For
  another repository, run that fetch with the bypass.
- After a PR squash-merges, branch follow-ups from the updated base.
- Before copying files across branches, check `git diff origin/<base>`.
- Push over HTTPS when SSH fails, without repointing `origin`.

## Worktrees

- A missing `config.worktree` makes bwrap fail. Fix it with `touch`, never
  `git worktree prune`.
- `direnv` does not reach non-interactive shells. The ai-setup plugin's
  session hook loads it and links `.env.local` from the main checkout.
- Lint and build caches can replay paths from sibling worktrees. Clear the
  tool's cache when findings point outside the current worktree.
- A wildcard in the directory part of a permission rule can walk
  `/nix/store` on every start. Anchor permission rules to literal prefixes.
