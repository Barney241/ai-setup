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

### Timing a gate

Run a gate through `~/.agents/skills/prove/scripts/local-gate <project> <job> <phase> -- argv` to record what it cost, for example
`~/.agents/skills/prove/scripts/local-gate agent-vault fmt-check lint -- make fmt-check`.

- `project` is the repo name and `job` the gate name. Both are 1-64 letters, digits, `.`, `_` or `-`, never a path, branch or secret. `phase` is `setup`, `build`, `test`, `lint`, `package`, `deploy` or `other`. A bad label exits 2 without running the command.
- The command is a native argv: nothing is evaluated by a shell. Its streams, working directory, `AI_SETUP_CI_JOB_RUN` and exit status are untouched, and `AI_SETUP_CI_GRACE_SECONDS` defaults to 25 unless set.
- Local gates run normally by default: without `AI_SETUP_LOCAL_GATE=on` (exactly that word) the command runs plainly with no record or reservation, even with a trusted tool; explicit `--cpus`/`--memory`/`--exclusive` still apply.
- The command also runs plainly, with no record, when `AI_SETUP_LOCAL_GATE=off`, `CI` or `GITHUB_ACTIONS` is set (even empty), or a valid parent run exists. With no trusted `ai-setup-ci` (the checkout's `bin/ai-setup-ci` under `python3 -IS`, else the Home Manager package; every path hop must be free of group/other write) it runs plainly with a warning, except for a scheduling request, which exits 70. `SIGPIPE` and `SIGXFSZ` start at their default in the command either way, as under `ai-setup-ci`.
- Repo-native first: run entrypoints listed under `## Native gates` in `.agents/ai-setup.md` unchanged, with no prefix, flags or second reservation; use `local-gate` only for gates with no native integration.
- Without flags it takes a conservative automatic CPU reservation from the phase (`setup`/`lint` 1, `build`/`test`/`package` 2, `deploy`/`other` none) capped to the scheduler budget, waiting at most 1800 s; `AI_SETUP_LOCAL_GATE_SCHEDULE=off`, an outer `heavy-gate.sh` or an `ai-setup-ci` that cannot schedule keep it metrics only. Tune with `AI_SETUP_LOCAL_GATE_RESERVE`, `_CPUS`, `_MEMORY`, `_MAX_WAIT`; details in `docs/local-gate-scheduling.md`.
- On a machine configured for private workers, `test` and `lint` gates may run on a disposable worker, with the same arguments and directory but none of your environment, standard input or file writes. A gate whose standard input is anything but `/dev/null`, a terminal or closed stays local; agent shells often leave a socket there, so add `</dev/null` to a gate that reads no input. Never put a secret in the arguments. Pass a variable as `-- env NAME=value cmd`. Set `AI_SETUP_CI_WORKERS=` for one gate that must run here, such as a formatter that rewrites files. Use `worker run -- cmd` from the checkout to send any command on purpose, builds included. Never rerun a gate after dispatch. Details in `docs/local-gate-scheduling.md`.
- Explicit flags win and keep their contract. `--cpus N`, `--memory SIZE` and `--exclusive` before the labels ask for a slot, and `--max-wait S` needs one of them. An explicit request that the tool cannot honour exits 70 without starting the command, and 2, 70 and 75 pass through with no retry.
- A repo's own heavy gate stays outermost: `HEAVY_GATE_KILL_GRACE_SECONDS=35 dev_scripts/heavy-gate.sh ~/.agents/skills/prove/scripts/local-gate print-api-v2 test test -- go test ...`. Never ask for a slot inside one. The heavy gate kills its group after 10 s by default, before the 25 s inner grace ends, which leaves detached children running and no record; its grace must exceed the inner one.
- Read the records with `ai-setup-ci report`; nothing is exported until `ai-setup-ci export` is run on purpose.

## 3. Proof rules

- **Reproduce first.** Reproduce the original failure, apply the fix, then
  watch the same reproduction pass.
- **A green task is not proof tests ran.** Read the counts: test result files,
  the `ok`/`PASS` lines, the number of tests executed. Zero tests is a failure.
- **A new regression test must fail without the fix.** Prefer TDD order or an
  in-worktree revert/mutation check; use a disposable merge-base worktree
  (`git worktree add <scratch> <merge-base>`) only when that is unsafe. For
  greenfield symbols absent on base, mutate the new logic instead.
- **Never weaken an expectation to make a test pass.** If the app is wrong,
  fix the app.
- **Drive it live when it can be driven.** Real request, real rows, real logs,
  using the lightest way the repo has to run it. A change that cannot be
  driven live needs the reason written in the PR description.
- **Skipping QA needs a real reason.** "Hard to set up" or "tests cover it" is
  not one. A mock of the changed component is not proof of it.
- **A check you never saw fail proves nothing.** Break the fix once and watch
  it go red.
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

Run `ai-setup-shots add <proof>/shots LABEL=PNG...` or
`ai-setup-shots diff <proof>/shots BEFORE AFTER --name VARIANT`.
Inspect only previews, sheets and crops. Exit 3 means insufficient evidence.
Fix or report it. Share absolute paths and attach images to the PR when possible.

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

Keep the proof in `/tmp/claude/<worktree>/proof/` (never committed), in the
layout `proof-check` reads:

- `request.md`: the request and relevant ticket criteria, with sensitive data redacted.
- `NN-<slug>.txt` per claim, first line `claim: <C-id> base: <sha> head: <sha>`
  (full SHAs; re-run after every new commit), then the command and its output
  on base (or with the fix reverted) and on head.
- `qa.md`: each flow driven live with its result, and each flow skipped with
  its reason.
- `diff.patch`: as `proof-check` writes it, rewritten after the last commit.

With several behaviours, write the claims first: one runnable check per
behaviour with its exact expected output, plus negative cases.

## Report

This block goes into the PR description and final message as is. One phrase
per cell; long output stays in the evidence folder.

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
