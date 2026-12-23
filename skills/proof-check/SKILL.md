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

- `request.md`: the request and relevant ticket criteria, with sensitive data redacted.
- One file per claim, `NN-<slug>.txt`, headed `claim: <C-id> base: <sha> head:
  <sha>` as in `prove`, then the command and its output on base (or with the fix
  reverted) and on head. A claim with no base run says why.
- `qa.md`: each flow driven live, with its result, and each flow not driven
  with its reason.
- `diff.patch`: the committed change, written after the last commit with
  `git diff --binary -M --no-ext-diff --no-textconv --ignore-submodules=none
  <base> <head>`. `lead-check --final` compares it byte for byte. Commit before
  the check; a dirty tree is not proof.
  Do not edit the tree while the checker runs.

## 2. Start the checker

Use the global review and test authorization. Keep evidence scoped to the
task and remove secrets and customer records before sharing it. A denial,
quota failure, timeout or setup error is not a verdict or a consumed attempt.
On a quota failure, cancel and fill the seat per global Models, with the
disclaimer. Resolve setup issues locally. Report other unavailable coverage and respect provider
limits. Never count the builder's checks as independent proof.

Under `orch`, first run `scripts/lead-check` (this skill's directory, absolute
path) without `--final` (works on uncommitted work: scope and base only). In T3, call
`orchestrator_capabilities`, then `delegate_task` with `role: "review"`,
`mode: "async"`. Use the first review seat (global Models). Check its
quota first and fill it per those rules, with the disclaimer in the result line.
No route at all: report `Proof check: not run (<reason>)`.

Brief, and nothing more:

```
Proof check. You did not build this. Do not edit tracked files, commit, push,
or comment on PRs. Scratch work goes under /tmp/claude/<worktree>/check/.
Repo: <abs path>  Base: <sha>  Head: <sha>
Request: /tmp/claude/<worktree>/proof/request.md
Evidence: /tmp/claude/<worktree>/proof/
Diff: /tmp/claude/<worktree>/proof/diff.patch (base to head)
How to run it: <check and stack commands from .agents/ai-setup.md or AGENTS.md>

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
- **GAPS / FAIL:** the lead reproduces findings, fixes real defects and adds
  missing evidence together. Re-run affected tests before a fresh checker.
  Send the brief, previous verdict, open ids and changed paths. Verify fixes
  and affected claims. Retain unaffected evidence with its original revision.
- Count the initial verdict and up to two re-checks per task across commits
  and handoffs. Record the head, verdict and open claims after each. On
  unchanged findings or exhaustion, the lead compares each claim with the
  request and observed results. Resolve factual disagreements with evidence,
  finish feasible fixes and report remaining gaps under **Not proven**.
  Never ask for another proof attempt or promote a prior verdict to a new head.
  Escalate only a genuine product decision or a required merge exception.

Record the result as one line for the report:

`Proof check: <provider/model> PROVEN 4/4` or `GAPS 2/5: <ids, one phrase each>`.
