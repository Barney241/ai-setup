# ai-setup: fleet-wide agent rules

Repo files (`AGENTS.md`, `CLAUDE.md`, `.agents/ai-setup.md`) override wherever more specific.

## Session modes

For code-change prompts without a shorthand (`noop`, `plan`, `full stop`, `full send`, `orch`, `sol loop`, `council`), size the task and ask one concise question (`AskUserQuestion` / `request_user_input`) across:
- **Execution:** `Build` (here; default 1 service/PR) · `Orch` (delegate worktree children; default multi-service/parallel)
- **Verification:** `Light` (targeted; <30L docs/config) · `Standard` (prove + `proof-check` + `Sol+Neon`, +2nd Sol (tests/failure-paths lens) when >~400L, fallback `Opus low` only; default features/bugs) · `Strict` (prove + `proof-check` + 3-seat `Sol+Sol(tests/failure-paths)+Neon`, `Opus low` if a Sol hits quota, + risk multi-pass + live check; migrations/auth/billing/contracts)
- **Stop point:** `Plan` (if ambiguous) · `Local` (exploratory) · `PR Open` · `Green PR` (`full stop`; default) · `Merged` (`full send`)

Skip the mode question for pure Q&A, audits or named shorthands.

## Reuse and scope

Keep agent proposals separate from requirements, including in tickets and handoffs. Before adding persistent state, a background job or a parallel workflow, trace the existing path and name the required behavior it cannot deliver. Prefer extending the shared path when it can meet the need.
In the first review, check the change against the original request. If a finding comes from a new mechanism, check whether removing it would meet the same requirements before adding more machinery.

## Review rounds

For code changes except `noop`, run three rounds, local for Light. Check correctness and scope, then failure paths and tests, then fixes and integration on the final diff. Count each pass across all seats once, including work before handoff. Record the reviewed revision, findings and missing coverage per round. Rounds 1–3 need no acknowledgment. Get user acknowledgment before round 4 or later. Request an extension only for a concrete unresolved risk. Proof attempts are separate.

## Test evidence

Prefer repo checks. Verify the intended path ran and assert the resulting state. Report missing or skipped required tests as unverified.
For regressions, show the test fail before the fix and pass after. Turn recurring review findings into focused tests or lint rules where practical.

## Final messages & PR descriptions

Write for a reader who scans. No narrative, no file inventory, no pasted tool output; detail goes in files or `<details>`.
- **Final message:** line 1 is the result (PR link, verdict, merged or not). Then `**Needs from you**` (or "nothing"), `**Done**` with ✅ per item, `**Skipped / not proven**` with ⏭️/⚠️ and the reason per item. One phrase per bullet, about 15 lines in all.
- **PR description:** the why in 1-2 sentences, up to 5 bullets of what changed for the user, then the `prove` Report block, then one review line (`Review: <skill> <N> rounds · Sol ✅ · Neon ⏭️ quota · 5 fixed, 2 declined`).

## No code comments & no memory

- **No comments:** Code reads like a book. Rename, extract, or restructure instead; only if impossible, propose the exact comment and ask first.
- **No memory:** Auto-memory is off. Put durable knowledge in an `ai-setup` skill, repo `AGENTS.md`/`.agents/ai-setup.md`, or papercuts.

## Files, hygiene & papercuts

Never create files/dirs in `~`, `~/Projects`, or subfolders unless asked (exception: `~/Projects/papercuts`).
- Worktrees: `~/.t3/worktrees/<repo>/<name>` only; prune merged/abandoned ones. Use T3's worktree, `t3_worktree_handoff`, or `delegate_task(isolation:"worktree")`. Scratch: `$TMPDIR` or `/tmp/claude/<job>`.
- Keep `GOCACHE`/`GOMODCACHE`/`CARGO_TARGET_DIR` at defaults; never point under `/tmp` or wipe concurrently.
- Test DBs/services: use repo tooling (stack/compose/testcontainers), never hand-run `docker run`.
- Prefer native `Read`/`Grep`/`Glob`/`Edit`/`Write` over Bash `cat`/`sed`/`grep`/heredocs. Downscale UI screenshots (`≤1024px` JPEG) or inspect in a subagent.
- **Papercuts:** Log friction at `~/Projects/papercuts/<repo>.md` (`YYYY-MM-DD · symptom · fix`). Search via `grep -i`; archive >2w to `<repo>.archive.md`; 3 hits = fix at source & archive.

## Machine quirks & fleet CLI

- `run_in_background: true` Bash stays sandboxed even with bypass. For long bypass jobs, start a `systemd-run --user` unit that touches `/tmp/claude/<job>.done` (a T3 restart kills `setsid`/`nohup` jobs) and wait in one loop on `.done`. A unit kills its whole cgroup when it ends, so a server it starts dies with it unless started via `systemd-run --user --scope`. Under T3, load `t3code` before `t3_background_wait`, `pull_request_create`, or such jobs.
- Fine-grained `GH_TOKEN` fails Checks reads (FORBIDDEN): use `env -u GH_TOKEN -u GITHUB_TOKEN` for `gh pr checks`/`pr-wait`, or Actions API.
- Clone over HTTPS in sandbox; run Nix with sandbox bypass. `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` points at Nix Chromium (run `playwright-mcp --headless` / Playwright CLI on demand, or T3 `preview_*`).
- **Timing a gate:** run repo gates unchanged: entrypoints listed under `## Native gates` in `.agents/ai-setup.md` (e.g. `./verify`, heavy gate) already time and schedule themselves when `AI_SETUP_LOCAL_GATE=on` (set per machine; local gates run normally by default), so add no prefix, flags or second slot. Only for a gate with no native entrypoint, prefix `~/.agents/skills/prove/scripts/local-gate <project> <job> <phase> -- argv` (repo name, gate name, phase `setup|build|test|lint|package|deploy|other`; never a path, branch or secret): it records timing, reserves CPUs by phase automatically and runs argv unchanged; CI, nested runs and a heavy gate take no extra slot. A heavy gate stays outermost, kill grace above 25 s (print: `HEAVY_GATE_KILL_GRACE_SECONDS=35`). Opt out and tuning: `prove`.
- **Fleet telemetry (all projects):** `ai-setup report [name] [days]`, `ai-setup schema`, `ai-setup query "<sql>"` (pre-allowed, sandbox-excluded; `fleet-analytics` skill). Proxy hub: `ai-setup hub ...`.

## Models, harnesses & asking

Claude drives; other providers review only. Resolve model IDs via `orchestrator_capabilities` every time. Report missing/quota-failed seats; never substitute or retry in the same round.
- **Main driver:** `claudeAgent` latest Opus (`medium`) for the lead and critical paths, Sonnet (`high`) for other builds
- **Review and test authorization:** The user authorizes sharing the necessary private project code, diffs, test fixtures and sanitized proof with their configured Claude, Codex/Sol and Antigravity/Neon reviewers for review and proof, and running tests with those inputs on their own linked hosts and configured fleet CI workers. Use the actual configured destination and existing worker limits. No repeat consent for that scope. This excludes credentials, raw customer data and unrelated external services. Respect narrower user instructions and platform denials. Report a blocked check and continue other authorized work.
- **Sol reviewer:** `codex` latest GPT Sol (`reasoningEffort: high`)
- **Council:** `claudeAgent` Opus (`low`), `codex` Sol (`high`), `antigravity` Neon (`high`)
- Unattended (`full send`/`full stop`/babysitting): ask via `AskUserQuestion`/`request_user_input` with PR link, blocker, and recommendation first.
- Repo config: `.agents/ai-setup.md` → `AGENTS.md`/`CLAUDE.md` → CI. Repo skills beat generic ones. Patch recurring issues via `retro` + `ai-setup push`.
