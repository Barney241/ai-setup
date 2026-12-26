---
name: prove
description: Use when asked to "prove it" or "verify", before reporting work done, or in the Proof step of full-send/full-stop.
---

# Prove

Proof is evidence you observed in this session: command output, a reproduction, a screenshot, a recording. A green task, a mocked test or "the tests cover it" is not proof.

## 1. Checks

List what changed: `git diff --name-only $(git merge-base HEAD origin/<base>)` plus `git status --short`. Take the check table from `.agents/ai-setup.md` (`## Checks`), else the repo's `AGENTS.md`/`CLAUDE.md`, else what CI runs. Run every row whose path matches: narrow while iterating, the full row before calling it done.

Run entries under `## Native gates` in `.agents/ai-setup.md` unchanged, with no prefix, flags or second slot. Run any other gate as `~/.agents/skills/prove/scripts/local-gate <project> <job> <phase> -- argv`, for example `~/.agents/skills/prove/scripts/local-gate agent-vault fmt-check lint -- make fmt-check`.

- `project` is the repo and `job` the gate name: letters, digits, `.`, `_`, `-`. Never a path, branch or secret. `phase` is `setup`, `build`, `test`, `lint`, `package`, `deploy` or `other`.
- With `AI_SETUP_LOCAL_GATE=on` it queues for a CPU slot. Otherwise the command runs plainly.
- `test` and `lint` can run on a private worker, without your environment, input or file writes. Pass a variable as `-- env NAME=value cmd`, never a secret. Set `AI_SETUP_CI_WORKERS=` for a gate that must run here, such as a formatter. Never rerun a gate after dispatch.
- A repo's own heavy gate stays outermost with a longer grace: `HEAVY_GATE_KILL_GRACE_SECONDS=35 dev_scripts/heavy-gate.sh ~/.agents/skills/prove/scripts/local-gate print-api-v2 test test -- go test ...`. No slot inside one.
- Flags, limits and exit codes: `docs/local-gate-scheduling.md`.

## 2. Rules

- **Reproduce first**, fix, then watch the same reproduction pass.
- **Read the counts.** Zero tests, a timeout or an error is a failure, whatever the task colour says.
- **A regression test must fail without the fix.** Revert or mutate the fix in the worktree and watch it go red. Use a disposable merge-base worktree only when that is unsafe.
- **Never weaken an expectation** to make a test pass.
- **Drive it live when it can be driven**, the lightest way the repo has: real request, rows, logs. If not, put the reason in the PR. "Hard to set up" and "tests cover it" are not reasons. A mock of the changed component is not proof.
- **Flaky needs 3 runs** as evidence.
- **Look at every visible change** in the running app.

## 3. UI

Use the first that is available: T3 preview tools (`preview_open`, `preview_snapshot`, `preview_recording_start`; `device_screenshot` for devices), the Playwright MCP, or a throwaway spec with the repo's Playwright runner. On NixOS set `launchOptions.executablePath` to `process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`.

Check each variant the change affects: themes, locales, viewports, auth states. Collect shots with `ai-setup-shots add <proof>/shots LABEL=PNG...` or `ai-setup-shots diff <proof>/shots BEFORE AFTER --name VARIANT`. Inspect only previews, sheets and crops. Exit 3 means insufficient evidence. Attach images to the PR when possible.

## 4. Stack

Reuse a running dev server. Never start a second one, or a production build, on the same build directory. The sandbox blocks localhost: use the bypass for local services and say so. Tear down what you started.

## 5. Evidence

Keep it in `/tmp/claude/<worktree>/proof/`, never committed, in the layout `proof-check` reads:

- `request.md`: the request and ticket criteria, sensitive data redacted.
- `NN-<slug>.txt` per claim, first line `claim: <C-id> base: <sha> head: <sha>` (full SHAs, re-run after every commit), then the command and its output on base (or with the fix reverted) and on head.
- `qa.md`: each flow driven live with its result, and each skipped with its reason.
- `diff.patch`: as `proof-check` writes it, after the last commit.

With several behaviours write the claims first: one runnable check each with exact expected output, plus negative cases.

## Report

Goes into the PR and final message as is. One phrase per cell.

```
### Proof
| Claim | Checked by | Base | Head |
|---|---|---|---|
| Guest sign-up resets terms | live `POST /v1/users` | ❌ 2 rows | ✅ 1 row |
| Retry waits for the header | unit `TestRetryAfter` | ❌ fails | ✅ passes |

**Gates** ✅ build · ✅ unit 142 · ✅ lint · ⏭️ e2e (needs prod creds)
**Proof check** ✅ Sol PROVEN 2/2
**Not proven** none
**Tests removed or loosened** none
**Stand-ins** Mailpit for email
```

✅ passed, ❌ failed, ⏭️ skipped with the reason, ⚠️ needs attention, `n/a (new)` without a base run. Paste failing output. The work is not done while a gate is ❌, or ⏭️ without a reason.
