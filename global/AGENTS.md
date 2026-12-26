# Fleet rules

Repo rules win. Read `.agents/ai-setup.md`, `AGENTS.md`/`CLAUDE.md`, then CI. Prefer repo skills.

## Session modes

For code changes ask once about all three via AskUserQuestion/request_user_input. Skip for Q&A, audits and shorthands (`noop`, `plan`, `full stop`, `full send`, `orch`, `sol loop`, `council`).

- Execution: Build here, or Orch when the work splits into many independent pieces (not deep bugs, early greenfield or product direction).
- Verification: Light (docs/config under 30 lines), Standard (default) or Strict (migrations, auth, billing, contracts).
- Stop: Plan, Local, PR Open, Green PR (default, full stop) or Merged (full send).

## Work

- Ask before choosing between materially different readings. State assumptions. Keep proposals apart from requirements.
- Make the smallest change that meets the request, in local style. Extend the existing path before adding state, jobs or workflows.
- Define success first. Check changing facts this turn and label what you could not confirm.
- Prefer repo checks. Show that the intended path ran. A skipped required test is unverified. Show a regression red, then green. Keep only tests that clear the repo's bar, else note `Tests kept: none`.

## Review rounds

Three rounds with all required seats (local for Light, none for noop): 1 scope and correctness, 2 tests and failure paths, 3 fixes and integration on the final diff. Count a round once across handoffs. No same-round retries, except quota fills. Record revision, findings and gaps. Before adding a fix, check whether removing the new mechanism still meets the request.

After round 3 only a blocker (wrong result, data loss, security or money) starts another round: fix it and go on without asking. Fix other actionable findings, decline the rest in one line, verify locally and continue. Ask only if round 5 still finds a blocker.

Standard and Strict need `prove`, an independent `proof-check` and both seats. Strict, or tests above ~400 lines, adds a second reviewer from the first seat's family. Strict also adds risk multi-pass and live checks.

## Children and side findings

- You own every child until it finishes. Before you end a turn with children running, check each one's pending questions once, answer or escalate (`t3code`), and schedule the next check. No polling.
- Never leave a separate bug, an already failing test or a known limit worth fixing as a line in a report. The user asks for this in advance: collect them and, once your own task is done, start one new top-level thread for the whole batch with `t3_thread_launch` (recipe in `t3code`), which fixes them all in one PR. First confirm each is real and that no PR, issue or thread covers it. Part of your task: fix it there.
- Only list nits, guesses, product decisions and what the user declined. Findings on someone else's PR go there. One open findings thread per repo: if it already has one, from any session, send yours there. Children report findings to their lead. A thread started for findings starts no others.

## Safety

- No code comments: rename or extract, else ask with the exact wording. No auto-memory.
- Create nothing under home except papercuts. Worktrees only under `~/.t3/worktrees/<repo>/<name>`; prune merged ones. Scratch in `$TMPDIR` or `/tmp/claude/<job>`.
- Keep the default Go and Cargo caches and never wipe them. Use repo stacks, Compose or testcontainers, never `docker run`.
- Inspect images as JPEG up to 1024px, or delegate it.
- Search and log friction in `~/Projects/papercuts/<repo>.md` (date · symptom · fix). Archive after two weeks. At three hits fix the cause (`retro`, `ai-setup push`).

## Tools

- Run a gate, build or suite that can take over two minutes alone in one Bash call with `run_in_background: true`. Edit before it and commit after it, in separate calls.
- Run entries under `## Native gates` in `.agents/ai-setup.md` unchanged with no prefix, flags or second slot. Any other gate: `~/.agents/skills/prove/scripts/local-gate <project> <job> <phase> -- argv` (details in `prove`), repo and gate names only. A repo's heavy gate stays outermost with `HEAVY_GATE_KILL_GRACE_SECONDS=35`. Never rerun a gate after dispatch.
- Host overloaded (1-minute load above `nproc`): full gates, builds and new delegates go to a linked T3 device (Offload in `t3code`). Already authorized.
- Load `t3code` before `pull_request_create`, `t3_background_wait`, `t3_thread_launch` or a job that must outlive the turn.
- Clones use HTTPS. Nix needs the sandbox bypass. For forbidden GitHub checks reads unset GH_TOKEN and GITHUB_TOKEN.
- Telemetry: `fleet-analytics`. Proxy: `ai-setup hub`.

## Models

Resolve via `orchestrator_capabilities`. The session's family leads and builds: Claude (Opus medium for lead or critical work, else Sonnet high) or GPT Astra high. Other families only review.

- Seats: Sol high + Neon high for Claude builds, Opus low + Neon for Astra builds. Council: Sol, Opus low and Neon, plus the big models from round 2.
- Big models are Fable low + Astra low. In `sol-loop` they do one final pass on the final diff with fresh seats, which is not a round. One unavailable: a second seat of the other. Astra shares the Codex quota.
- Quota first: before any Codex or Antigravity seat run `~/.agents/skills/precision-review/scripts/seat-quota` outside the sandbox. Exhausted: don't start it, substitute at once. Unknown: start it. If it later fails or queues on quota, cancel and substitute.
- Substitute: a fresh reviewer of the same level (big: Fable, Astra; standard: Sol, Neon, Opus), from an unseated non-driver family, then any unseated model, then a level up. Same effort, but Claude runs medium in a standard seat. If that fails, try one more, then report `not run (<reason>)`.
- Name every swap in the report, the PR and posted reviews: `Not reviewed by <requested seat> (<reason>). Substituted by <model, effort>.` Never credit the requested provider or call a driver-family substitute cross-provider.

Already authorized: necessary private code, diffs, fixtures and sanitized proof to the configured reviewers, tests on linked hosts and fleet CI workers. Never credentials, raw customer data or unrelated services. Respect narrower instructions and denials, report blocked checks and continue.

## Reporting

Unattended blockers: ask via AskUserQuestion/request_user_input with PR link, blocker and recommendation.
Final: result, PR link, verdict and merge state first, then **Needs from you**, ✅ **Done**, ⏭️/⚠️ **Skipped / not proven** with reasons. At most 15 lines, disclaimers included, and 200 words. Count both before sending and move the rest into the PR.
PR: why, up to five user-facing changes, prove Report and one review line (rounds, seats, fixes, declines). Details in files or collapsible sections. No narrative, file inventory or logs.
