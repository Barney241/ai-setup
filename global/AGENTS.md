# ai-setup: fleet-wide agent rules

These rules travel with me to every host and every project. Project files
(`AGENTS.md`, `CLAUDE.md`, `.agents/ai-setup.md`) win wherever they are more
specific.

## No code comments

Code must read like a book. Never add comments to code. If code seems to need
a comment, it is not clean: rename, extract, or restructure until it doesn't.

Only when no refactor can make the code self-explanatory may you propose a
comment. Ask first, showing the exact comment and why refactoring can't
replace it. Add it only after confirmation.

## No memory

Auto-memory is off. Never write to or rely on memory files. Knowledge worth
keeping goes into a skill in ai-setup (if it holds in any repo), into the
project's `AGENTS.md` or `.agents/ai-setup.md` (if it is specific to one repo),
or into the papercuts log. Propose the exact edit instead of writing memory.

## Where files may live

Never create directories or files in the home directory, `~/Projects`, or any
of its subfolders unless the user asks for that exact project. Sessions must
not scatter clones, scripts, scratch repos, or `<repo>-worktrees` folders
there. The one standing exception is the papercuts log in `~/Projects/papercuts`.

- Git worktrees go in `~/.t3/worktrees/<repo>/<name>`, the folder T3 uses. Never
  next to the repo, inside `~/Projects`, or in the repo's own `.claude/worktrees`.
- Throwaway work (scripts, experiments, clones for inspection, downloads,
  build output, test fixtures) goes in `$TMPDIR` or `/tmp/claude/<job>`.
- Build caches are shared and stay where the toolchain puts them. Never point
  `GOCACHE`, `GOMODCACHE` or `CARGO_TARGET_DIR` at a private folder under
  `/tmp`: each copy grows to tens of GB and nothing removes it. A worktree's
  build output stays inside the worktree, so removing the worktree removes it.
- Never wipe a shared cache while other sessions may be building
  (`go clean -cache`, deleting `~/.cache/go-build`, `cargo clean` in a main
  checkout). Their builds fail on the missing files. Hosts trim these caches on
  their own; if a cache looks corrupt, tell the user instead.
- Test databases and services come from the project's own tooling (its stack
  tool, testcontainers, its compose file), never from a hand-run `docker run`.
  Only what the tooling made is cleaned up automatically.
- Anything meant to outlive the session and not tied to a repo is a question
  for the user, never a new folder in `~/Projects`.
- Remove worktrees and temp folders you created once their work is merged or
  abandoned: `git worktree remove`, then `git worktree prune`.

## Papercuts

Each project has a log at `~/Projects/papercuts/<repo>.md` of anything that
slowed development down. `<repo>` is the main checkout's directory name, the
parent of `git rev-parse --path-format=absolute --git-common-dir`, so all
worktrees of a repo share one file.

- When you lose time to tooling mid-session, append one line (create the file
  if missing): `YYYY-MM-DD · symptom · fix`.
- When tooling fails mysteriously, `grep -i <symptom keyword>` this file first.
  Never read it whole: it costs tens of thousands of tokens and stays in
  context. Entries older than the last two weeks move to
  `~/Projects/papercuts/<repo>.archive.md`, searched the same way.
- Three entries with the same symptom mean the fix belongs in a skill or
  AGENTS.md: patch it there and archive the entries.

## Machine quirks

- `run_in_background: true` Bash calls stay sandboxed even with
  `dangerouslyDisableSandbox`. For a long job that needs the bypass, start it
  detached from a foreground call
  (`setsid nohup bash -c '…; touch /tmp/claude/<job>.done' >
  /tmp/claude/<job>.log 2>&1 < /dev/null & disown`), then wait with one
  `run_in_background: true` Bash call that loops until the `.done` file exists
  (not Monitor: the sleep-poll hook sees it as foreground Bash and blocks it).
  Under T3, pass the id that call returned to `t3_background_wait` as
  `taskIds: ["<id>"]`. Skip it when the task has already finished: it rejects finished,
  Agent and delegate ids. In a repo with an `.envrc`, run the job as
  `direnv exec <worktree> …` inside that `bash -c`: a detached shell does not inherit the
  dev shell, so tools like linters are missing or stale. Never poll from a foreground Bash call with `sleep`, `until` or
  `for i in $(seq …)` loops: they keep the session alive for hours and re-read
  its whole context on every turn. A T3 restart or reboot kills detached jobs,
  so a missing `.done` after a restart means rerun, not wait.
- An exported `GH_TOKEN` may be a fine-grained PAT. Fine-grained PATs cannot be
  granted Checks access, so CheckRun and `statusCheckRollup.contexts` reads come
  back FORBIDDEN. Run those reads (including `pr-wait` and `gh pr checks`) with
  `env -u GH_TOKEN -u GITHUB_TOKEN` so gh uses the classic token in
  `hosts.yml`, or use the Actions runs/jobs API.
- `gh repo clone` can fail inside the sandbox on SSH config permissions. Clone
  over HTTPS instead.
- zsh aborts on an unmatched glob: quote `--include='*.go'` and any `find` or
  `grep` pattern. `uv` downloads a Python that NixOS cannot run: set
  `UV_PYTHON_DOWNLOADS=never` and `UV_PYTHON="$(which python3)"`.
- Nix commands need the daemon socket, which the sandbox blocks. Run them with
  the sandbox bypass.
- Playwright: `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` points at a Nix-built
  Chromium that runs on NixOS. The `playwright` MCP server (ai-setup plugin)
  already uses it.

## Models and harnesses

Claude is the main driver. Other providers review, never drive.

| Seat | Provider (T3 `providerInstanceId`) | Model | Effort |
|---|---|---|---|
| Main driver | `claudeAgent` | latest Claude Opus | as set by the thread |
| Sol reviewer | `codex` | latest GPT Sol | `reasoningEffort: high` |
| Council | `claudeAgent`, `codex`, `antigravity` | latest Claude Opus, latest GPT Sol, latest Gemini Neon | high |

Resolve model IDs from `orchestrator_capabilities` every time. Never hardcode
them. If a seat's provider is unavailable, unauthenticated or out of quota
(a usage-limit error), report the seat as missing. Never substitute another
model, and never retry a seat that failed on quota in the same round.

## Asking the user

When you are working unattended (full send, full stop, babysitting), a
question in a normal message goes unseen. Use the harness question tool
(`AskUserQuestion` in Claude Code, `request_user_input` in Codex) with the PR
link, the blocker, and options with your recommendation first.

## Per-project configuration

Generic skills read repo-specific settings from `.agents/ai-setup.md` when it
exists: base branch, gate and check commands, review blockers, gating review
bots, draft policy, ticket pattern, release and deploy table. Fall back to
`AGENTS.md` / `CLAUDE.md`, then to what CI runs. A repo that ships its own
skill for the same job (its own release or PR-watch skill) wins over the
generic one.

## Improving ai-setup

Skills are code. When an agent behaves badly, ask why, find the gap in the
skill, and patch the skill (`retro`). Edits go to the ai-setup checkout
(`ai-setup path`) and ship with `ai-setup push`, which syncs every host.
