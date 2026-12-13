---
name: prove
description: Use when asked to "prove it" or "verify", before reporting work done, or in the Proof step of full-send/full-stop.
---

# Prove

Proof is evidence you observed yourself in this session: command output, a
reproduction, a screenshot, a recording. A green task colour, a mocked test,
or "the tests cover it" is not proof.

## 1. What changed

`git diff --name-only $(git merge-base HEAD origin/<base>)` plus
`git status --short`. The base comes from `.agents/ai-setup.md`, else the repo
default branch.

## 2. Which checks

Take the check table from `.agents/ai-setup.md` (`## Checks`). Without one, use
the repo's `AGENTS.md` / `CLAUDE.md`, then whatever CI runs
(`.github/workflows/*`, `Makefile`, `justfile`, `package.json` scripts). Run
every row whose path matches. Run the narrowest check while iterating and the
full row before calling the work done.

## 3. Proof rules

- **Reproduce first.** Reproduce the original failure, apply the fix, then
  watch the same reproduction pass.
- **A green task is not proof tests ran.** Read the counts: test result files,
  the `ok`/`PASS` lines, the number of tests executed. Zero tests is a failure.
- **A new regression test must fail without the fix.** Prefer TDD order (write
  the failing test before the fix) or an in-worktree revert/mutation check so
  you prove failure without a cold build; use a disposable merge-base worktree
  (`git worktree add <scratch> <merge-base>`) only when an in-worktree check is
  unsafe. Skip merge-base worktree checks for pure greenfield symbols that do
  not exist on base (use a mutation check on the new logic instead).
- **Never weaken an expectation to make a test pass.** If the app is wrong,
  fix the app.
- **Drive it live when it can be driven.** Real request, real rows, real logs,
  using the lightest way the repo has to run it. A change that cannot be
  driven live needs the reason written in the PR description.
- **Skipping QA needs a real reason.** "Hard to set up" or "tests cover it" is
  not one. A fake or mock standing in for the component the diff changes is
  not proof of that component.
- **A check you never saw fail proves nothing.** Break the fix once (revert
  the line, flip the condition) and watch the check go red.
- **Red is red.** Never mark a step passed when its output shows a timeout,
  zero tests or an error. A failure you call flaky needs 3 runs as evidence.
- **A visible change is not done until you have looked at it** in the running
  app.

## 4. Looking at the UI

Pick the first that is available:

1. **T3 Code preview tools.** `preview_open` on the dev server URL, then
   `preview_navigate`, `preview_click`, `preview_type`, `preview_snapshot`.
   Use `preview_recording_start` / `preview_recording_stop` for flows.
   `device_screenshot` for simulators and devices.
2. **Playwright MCP** (`playwright` server, from the ai-setup plugin). Headless,
   isolated profile, Nix Chromium. Navigate, act, screenshot.
3. **The repo's Playwright runner.** Write a throwaway spec and run it with
   the project's runner (`pnpm exec playwright test <spec>`). On NixOS, point
   the config at the Nix browser when the npm version doesn't match:

   ```ts
   use: { launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH } }
   ```

   Prefer the test runner over a standalone node script.

Check every variant the change actually affects: both themes when CSS, layout,
or colors changed; both locales when copy, i18n, or text-width layout changed;
key viewports and auth states when responsive/auth behavior changed.

Never read a raw screenshot. Run `ai-setup-shots add <proof>/shots LABEL=PNG...`
(originals kept, `≤1024px` previews, pixel dedupe, labeled sheet) and
`ai-setup-shots diff <proof>/shots BEFORE AFTER --name VARIANT` (changed-region
crops, or full previews when sizes, modes or most of the page differ). Read only
the previews, sheets and crops it prints (paths are inside the proof folder),
never `orig/`. Exit 3 means evidence is insufficient (missing Pillow, unreadable file,
failed write): fix it or report it, never call it a pass. Show screenshots to
the user by absolute path and attach them to the PR when the harness can upload.

## 5. Running the stack

- Check for a running dev server before starting one. Never start a second
  server on the same build directory or run a production build against a live
  dev server.
- The sandbox blocks TCP to localhost. Run curl, Playwright and seed scripts
  against local services with the sandbox bypass, and say that the bypass was
  for localhost.
- Long builds and e2e suites go detached with a log (see machine quirks). Cap
  heavy suites with `nice` when the repo documents it.
- Tear down what you started before handing off.

## 6. Keep the evidence

Nobody reads the whole diff, so the saved proof stands in for it. Keep it in
`/tmp/claude/<worktree>/proof/` (never committed), in the layout `proof-check`
reads:

- `request.md`: the user's request, verbatim.
- `NN-<slug>.txt` per claim: the command, then its output on base (or with
  the fix reverted) and on head.
- `qa.md`: each flow driven live with its result, and each flow skipped with
  its reason.

For a task with more than one behaviour, write the claims first: one
copy-paste runnable check per behaviour with its exact expected output, plus
the negative cases.

## Report

This block goes into the PR description and the final message as is. Keep
each cell to a phrase. Put long output in the evidence folder, not here.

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

Use ✅ passed, ❌ failed, ⏭️ skipped (with the reason) and ⚠️ needs attention.
A claim with no base run shows `n/a (new)`. Paste failing output for any
failure. Do not call the work done while a gate is ❌, or ⏭️ without a reason.
