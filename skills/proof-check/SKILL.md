---
name: proof-check
description: Use after `prove` in full-send/full-stop, or when asked for a "proof check", to have another provider re-run the proof before review.
---

# Proof check

The builder graded its own proof. A checker from another provider now tries to
reproduce it from the user's request alone. It never sees the builder's
summary, PR description or reasoning, only what is on disk.

Skip it only for docs-only or format/rename diffs, and say so in the report.
A diff that touches tests, CI config or gates is never skipped: that is where
assertions get deleted and gates get faked.

## 1. Evidence folder

`prove` leaves one folder, `/tmp/claude/<worktree>/proof/`:

- `request.md`: the user's request, verbatim, with any ticket text.
- One file per claim, `NN-<slug>.txt`: the command, then its output on base
  (or with the fix reverted) and on head. A claim with no base run says why.
- `qa.md`: each flow driven live, with its result, and each flow not driven
  with its reason.
- `diff.patch`: the whole change against base, written just before the check,
  including uncommitted and untracked files (`git add -N .` then
  `git diff <base>`), so a check that runs before commit still sees all of it.
  Do not edit the tree while the checker runs. `git add -N .` changes the input
  digest, so write `diff.patch` first and run `./verify full --json --evidence
  <proof>/verify` after it.

## 2. Start the checker

In T3, call `orchestrator_capabilities`, then `delegate_task` with
`role: "review"`, `mode: "async"`. Use the Sol seat from the model roster. If
the builder is Sol, use Neon. Never the builder's provider. If no other
provider is available, report `Proof check: not run (<reason>)`. Do not
substitute.

Brief, and nothing more:

```
Proof check. You did not build this. Do not edit tracked files, commit, push,
or comment on PRs. Scratch work goes under /tmp/claude/<worktree>/check/.
Repo: <abs path>  Base: <sha>  Head: <sha>
Request: /tmp/claude/<worktree>/proof/request.md
Evidence: /tmp/claude/<worktree>/proof/
Diff: /tmp/claude/<worktree>/proof/diff.patch (base to working tree, untracked files included)
How to run it: <check and stack commands from .agents/ai-setup.md or AGENTS.md>

0. If the repo has `./verify`: run `./verify explain full --json` and compare
   `head` and `inputs.digest` with `proof/verify/verify.json` (`head`,
   `inputs.after`); a mismatch means the evidence is stale. Then run
   `./verify full --json --evidence /tmp/claude/<worktree>/check/verify`
   yourself. Only `scope: full` + `PASS` is green. `PARTIAL`, `NOOP` and
   `INSUFFICIENT_DATA` are gaps. A different verdict from the builder's is a FAIL.
1. From the request alone, write 3-7 acceptance criteria.
2. Map each one to evidence. Missing evidence is a gap.
3. Re-run up to 3 core claims yourself, live where the repo can run the app.
   A claim you could not re-run is UNVERIFIED, not PROVEN.
4. Hunt for: tests deleted, skipped or loosened; mocks or fakes standing in
   for the component the diff changes; a result marked green whose output
   shows a timeout, zero tests or an error; a regression test never seen to
   fail on base.
5. Rule on every QA skip. "Hard to set up" is not a valid reason.

Reply:
VERDICT: PROVEN | GAPS | FAIL
C1 [proven|gap|fail|unverified] <criterion> - <evidence or what is missing>
WEAKENED: <tests or assertions loosened, or none>
SKIPS: <each skip: justified | not justified, why>
```

Wait for the notice. Do not poll. A timeout or error is not a pass.

## 3. Act on the verdict

- **PROVEN:** go to review.
- **GAPS / FAIL:** fix the code or add the missing proof. Then start a fresh
  `delegate_task` with the same brief plus `Previous verdict:` and the open
  ids. Two re-checks at most. After that, ask the user with both sides in
  2-3 lines each.
- Never argue a gap away in the PR. An item you accept as unproven goes under
  **Not proven**, with the reason.

Record the result as one line for the report:

`Proof check: <provider/model> PROVEN 4/4` or `GAPS 2/5: <ids, one phrase each>`.
