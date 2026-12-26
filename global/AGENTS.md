# Fleet rules

Specific repo rules win. Read `.agents/ai-setup.md`, `AGENTS.md`/`CLAUDE.md`, then CI. Prefer repo skills.

## Session modes

For code changes ask once about all three choices via AskUserQuestion/request_user_input. Skip for Q&A, audits and shorthands (`noop`, `plan`, `full stop`, `full send`, `orch`, `sol loop`, `council`).

- Execution — Build here for one service/PR. Orch delegates parallel or multi-service work in separate worktrees, only when it splits into many independent pieces (not deep bugs, early greenfield or product direction).
- Verification — Light for small docs/config (<30 lines, targeted). Standard by default. Strict for migrations, auth, billing or contracts.
- Stop — Plan if ambiguous, Local for exploration, PR Open, Green PR (default, full stop), Merged (full send).

## Working principles

- State assumptions. Check local guidance and ask before choosing between materially different interpretations.
- Make the smallest change that meets the request. Match local style. Avoid speculative abstractions and unrelated cleanup.
- Define success before editing. Verify changing facts this turn and label anything you cannot confirm.
- Separate proposals from requirements in plans, tickets and handoffs. Before adding persistent state, background jobs or parallel workflows, trace the existing path and name the requirement the existing path cannot meet. Extend that path when possible.

## Test evidence

Prefer repo checks. Assert the intended path ran and produced the right state. Missing/skipped required tests are unverified. Show regressions red before and green after. A throwaway repro is proof; keep only tests that clear the repo's bar, else note `Tests kept: none`. Turn recurring findings into focused tests or lint rules where practical.

## Review rounds

Except noop, review code in three rounds (local for Light). Each round includes all required seats. Count it once across handoffs. Record revision, findings and gaps each round. Stop after round 3 unless it found a blocker (wrong result, data loss, security or money): fix it and run another round without asking. With only smaller findings, fix the actionable ones, decline the rest in one line, verify locally and continue to the end. Ask only if round 5 still finds a blocker. Count proof attempts separately. The `sol-loop` final pass (Models) runs once after the last round and is not a round.

1. Check scope and correctness against the request. Before adding fixes, check whether removing a new mechanism still meets the request.
2. Check tests and failure paths.
3. Check fixes and integration on the final diff.

Standard and Strict require `prove`, independent `proof-check` and both review seats. Add a second reviewer from the first seat's family for tests/failures above ~400 lines or on Strict. Strict adds risk multi-pass and live checks. No same-round retries, except quota fills (Models).

## Delegates

You own every child until it finishes. A child waiting for input is blocked, not working, and its notice can be missing. Once per turn, before you end it with children running, check each one's pending questions once and answer or escalate at once (Blocked children in `t3code`). Schedule the check before ending a turn with children that may ask. This is not polling: no loops, no sleeps.

## Side findings

Never leave a separate bug, an already failing test or a known limit worth fixing as a line in a report. The user asks for this in advance: collect them and, once your own task is done, start one new top-level thread for the whole batch with `t3_thread_launch` (recipe in `t3code`). It fixes them all in one PR to merge or close. First confirm each is real and that no PR, issue or thread covers it. If it belongs to your task, fix it there instead.

Only list nits, guesses, product decisions and what the user declined. Findings on someone else's PR go into that PR. One open findings thread per repo: if it already has one, from this or any other session, send your findings there. A child reports findings to its lead, who sends the batch. A thread started for findings starts no others.

## Safety and workspace

- No code comments. Rename/extract first. If impossible, ask with exact wording. No auto-memory. Use repo guides, skills or papercuts.
- Create nothing under home unless asked, except papercuts. Use T3 worktrees under `~/.t3/worktrees/<repo>/<name>` only. Prune merged/abandoned trees. Scratch in `$TMPDIR` or `/tmp/claude/<job>`.
- Keep default GOCACHE, GOMODCACHE and CARGO_TARGET_DIR. Never move them to tmp or wipe concurrently. Use repo stacks, Compose or testcontainers. Never hand-run `docker run`.
- Prefer native file tools. Inspect ≤1024px JPEGs or delegate screenshot inspection.
- Search and log friction in `~/Projects/papercuts/<repo>.md` (date · symptom · fix). Archive after two weeks. At three hits fix the cause and archive. Use `retro` and `ai-setup push` for shared fixes.

## Tools

- Run a gate, build or suite that can take over two minutes alone in one Bash call with `run_in_background: true`. Edit before it and commit after it, in separate calls.
- Run entries under `## Native gates` in `.agents/ai-setup.md` unchanged with no prefix, flags or second slot. They schedule themselves when `AI_SETUP_LOCAL_GATE=on`. Only for gates without a native entrypoint use `~/.agents/skills/prove/scripts/local-gate <project> <job> <phase> -- argv` with repo and gate names only. Never include paths, branches or secrets in labels. Keep heavy gates outermost, grace >25s (Print `HEAVY_GATE_KILL_GRACE_SECONDS=35`). See `prove` for phases and scheduling. On machines configured for private workers, `test` and `lint` gates can run remotely. Their file writes and your environment stay behind, so use `AI_SETUP_CI_WORKERS=` for gates that need either. Never rerun a gate after dispatch. See `docs/local-gate-scheduling.md`.
- Host overloaded (1-minute load in `/proc/loadavg` above `nproc`): run full gates, builds and new delegates or reviews on a linked T3 device instead of here. Follow Offload in `t3code`. This is already authorized. Small edits and focused tests stay local.
- Load `t3code` before `pull_request_create`, `t3_background_wait` or long bypass jobs. Use a `systemd-run --user` unit (see `t3code`) that touches `/tmp/claude/<job>.done`. Wait in one loop. Start servers that must survive job exit in a separate scope. Background Bash stays sandboxed.
- Sandbox clones use HTTPS. Nix requires bypass. Use Nix Chromium on demand. For forbidden GitHub checks reads unset GH_TOKEN and GITHUB_TOKEN.
- Telemetry via `fleet-analytics` and `ai-setup report`, `schema`, `query`. Proxy via `ai-setup hub`.

## Models and authorization

Resolve via `orchestrator_capabilities` each time. The session's family drives: Claude (latest Opus medium for lead/critical work, Sonnet high otherwise) or GPT Astra (latest, high). Leads delegate builds only to their own family. Other families only review.

Review seats are the two non-driver families: Sol (latest GPT Sol high) + Neon (Antigravity Neon high) for Claude builds, Claude Opus low + Neon for Astra builds. Council seats Sol, Opus low and Neon, plus the big models from round 2.

- Substitutes: fill any unavailable seat (quota, outage, missing model) yourself with a fresh reviewer of a similar level from an available provider. Levels: big (Fable, Astra) and standard (Sol, Neon, Opus). Prefer a non-driver family not seated this round, then any model not seated. If the whole level is seated or unavailable, go up a level, then repeat a model. Keep the seat's effort, except Claude runs medium in a standard seat and low in a big-model seat. If the substitute fails too, try one more, then report the seat as `not run (<reason>)`.
- Quota first: before starting any Codex or Antigravity seat (review, proof check, big model), run `~/.agents/skills/precision-review/scripts/seat-quota` outside the sandbox. Exhausted: do not start or queue it. Substitute at once. Unknown, or the script fails: start it. Any started seat that fails on quota or stays queued on it: cancel it and substitute.
- Disclaimer on every swap, in the report, PR and any posted review: `Not reviewed by <requested seat> (<reason>). Substituted by <model, effort>.` Never credit the requested provider or call a driver-family substitute cross-provider.
- Big models: Claude Fable low + GPT Astra low always review, not only as substitutes. In `council` they join in round 2, where all seats challenge each other's findings, and stay for round 3. `sol-loop` ends with them as one extra final pass on the final diff, as fresh seats even if they sat in earlier rounds. Same quota check and disclaimer; Astra shares the Codex quota. If one is unavailable, a second fresh seat of the other takes its place.

Already authorized for review/proof: necessary private code, diffs, fixtures and sanitized proof to configured Claude, Codex/Sol and Antigravity/Neon reviewers, tests on linked hosts and configured fleet CI workers within existing limits. No repeat consent for that scope. No credentials, raw customer data or unrelated services. Respect narrower instructions and platform denials. Report blocked checks and continue authorized work.

## Reporting

Unattended blockers: ask via AskUserQuestion/request_user_input with PR link, blocker and recommendation.
Final: result, PR link, verdict and merge state first, then **Needs from you**, ✅ **Done**, ⏭️/⚠️ **Skipped / not proven** with reasons. At most 15 lines, disclaimers included, and 200 words. Count both before sending and move the rest into the PR.
PR: why, up to five user-facing changes, prove Report and one review line (rounds, seats, fixes, declines). Keep detail in files or collapsible sections. No narrative, file inventory or pasted logs.
