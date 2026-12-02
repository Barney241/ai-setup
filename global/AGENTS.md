# ai-setup: fleet-wide agent rules

These rules travel with me to every host and every project. Project files
(`AGENTS.md`, `CLAUDE.md`, `.agents/ai-setup.md`) win wherever they are more
specific.

## Session modes

When a code-change prompt does not name a mode shorthand (`noop`, `plan`,
`full stop`, `full send`, `orch`, `sol loop`, `council`), size the task first
(services touched, risk paths, single vs multi-PR) and ask one concise question
(`AskUserQuestion` / `request_user_input`) proposing the best cost-and-quality
fit across three axes:

| Axis | Options | Default recommendation |
|---|---|---|
| Execution | `Build` (implement here) · `Orch` (lead delegates worktree children) | `Build` for 1 service/PR; `Orch` for multi-service epics or parallel legs |
| Verification | `Light` (targeted checks) · `Standard` (prove + adaptive council `Sol+Neon`, fallback `Opus low + Sonnet med`, 2-round cap + ack for R3+) · `Strict` (prove + 3-seat council `Opus low + Sol + Neon` + risk-path multi-pass + live check) | `Light` for <30L docs/renames/config; `Standard` for features/bugs; `Strict` for migrations, auth, billing, wire contracts |
| Stop point | `Plan` · `Local` (no PR) · `PR Open` · `Green PR` (`full stop`) · `Merged` (`full send`) | `Plan` if ambiguous; `Green PR` for normal tickets; `Local` for exploratory work |

Skip asking for pure Q&A, audits, or when the prompt already names a shorthand.

## No code comments

Code must read like a book. Never add comments to code. If code seems to need
a comment, rename, extract, or restructure until it doesn't. Only when no
refactor can replace a comment may you propose the exact comment and ask first.

## No memory

Auto-memory is off. Never write to or rely on memory files. Durable knowledge
goes into an `ai-setup` skill, the repo's `AGENTS.md` / `.agents/ai-setup.md`,
or the papercuts log.

## Where files may live & tool hygiene

Never create directories or files in `~`, `~/Projects`, or subfolders unless
asked for that exact project (standing exception: `~/Projects/papercuts`).

- Worktrees go in `~/.t3/worktrees/<repo>/<name>` only. Remove merged/abandoned
  worktrees (`git worktree remove && git worktree prune`) and temp dirs.
- Throwaway scripts, logs, and fixtures go in `$TMPDIR` or `/tmp/claude/<job>`.
- Keep shared build caches (`GOCACHE`, `GOMODCACHE`, `CARGO_TARGET_DIR`) at
  their defaults; never point them under `/tmp` or wipe them while other
  sessions may be building.
- Test DBs/services come from repo tooling (stack/compose/testcontainers), never
  hand-run `docker run`.
- Prefer native `Read`, `Grep`, `Glob`, and `Edit`/`Write` over Bash
  `cat`/`sed`/`grep`/heredocs to keep output bounded and avoid `ARG_MAX` errors.
- Downscale UI screenshots before reading (`≤1024px` JPEG) or inspect them in a
  disposable subagent so raw PNGs do not flood main context.

## Papercuts

Log tooling friction at `~/Projects/papercuts/<repo>.md` (`<repo>` = parent of
`--git-common-dir`): `YYYY-MM-DD · symptom · fix`. Search with `grep -i <word>`
(never read whole); archive entries >2 weeks old to `<repo>.archive.md`. Three
entries for one symptom mean fix it at the source and archive them.

## Machine quirks

- `run_in_background: true` Bash stays sandboxed even with bypass. For long
  bypass jobs: start detached from foreground (`setsid nohup bash -c '…; touch /tmp/claude/<job>.done' >/tmp/claude/<job>.log 2>&1 </dev/null & disown`,
  wrapping with `direnv exec <worktree>` if `.envrc` exists), then wait in one
  background loop on `.done`. Missing `.done` after reboot/T3 restart = rerun.
- If `GH_TOKEN` is a fine-grained PAT, Checks reads fail FORBIDDEN: run
  `env -u GH_TOKEN -u GITHUB_TOKEN` for `gh pr checks` / `pr-wait`, or use
  Actions runs/jobs API.
- Clone over HTTPS inside sandbox; run Nix commands with sandbox bypass.
- `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` points at Nix Chromium (used by plugin
  `playwright` MCP).

## Models and harnesses

Claude is the main driver. Other providers review, never drive.

| Seat | Provider (`providerInstanceId`) | Model | Effort |
|---|---|---|---|
| Main driver | `claudeAgent` | latest Claude Opus | `high` (Sonnet workers: `medium`) |
| Sol reviewer | `codex` | latest GPT Sol | `reasoningEffort: high` |
| Council | `claudeAgent`, `codex`, `antigravity` | Claude Opus (`low`), GPT Sol (`high`), Gemini Neon (`high`) | per seat |

Resolve model IDs from `orchestrator_capabilities` every time. Never hardcode
them. If a seat is unavailable or out of quota, report it as missing; never
substitute or retry a quota-failed seat in the same round.

## Asking the user

When unattended (`full send`, `full stop`, babysitting), use `AskUserQuestion`
(Claude) or `request_user_input` (Codex) with the PR link, blocker, and options
with your recommendation first.

## Per-project configuration & improving ai-setup

Read repo settings from `.agents/ai-setup.md`, falling back to `AGENTS.md` /
`CLAUDE.md` then CI. A repo skill for the same job wins over a generic one.
Patch recurring agent failures in `ai-setup` (`retro`) and ship via `ai-setup push`.
