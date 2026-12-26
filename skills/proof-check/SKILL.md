---
name: proof-check
description: Use after `prove` in full-send/full-stop, or when asked for a "proof check", to have another provider re-run the proof before review.
---

# Proof check

A checker from another provider reproduces the proof from the user's request alone. It never sees your summary, PR description or reasoning.

Skip it only for docs-only or format/rename diffs, and say so. Never skip it for a diff that touches tests, CI config or gates.

## 1. Evidence folder

`/tmp/claude/<worktree>/proof/`, as `prove` leaves it. Commit first: a dirty tree is not proof. Then write `diff.patch` with `git diff --binary -M --no-ext-diff --no-textconv --ignore-submodules=none <base> <head>`, because `lead-check --final` compares it byte for byte. A claim with no base run says why. Do not edit the tree while the checker runs.

## 2. Start the checker

Under `orch`, first run `scripts/lead-check` (this skill's directory, absolute path) without `--final`.

Use the first review seat (global Models): check quota and substitute as described there, with the disclaimer in the result line. In T3, `orchestrator_capabilities`, then `delegate_task` with `role: "review"`, `mode: "async"`. Remove secrets and customer records from the evidence. No route: report `Proof check: not run (<reason>)`.

Send this brief and nothing more:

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

Wait for the notice, don't poll. A denial, quota failure, timeout or setup error is not a verdict and not a used attempt. Your own checks never count as independent proof.

## 3. Act on the verdict

- **PROVEN:** go to review.
- **GAPS / FAIL:** reproduce the findings, fix real defects, add missing evidence, re-run affected tests, then send a fresh checker the brief, the previous verdict, open ids and changed paths.
- At most two re-checks per task, across commits and handoffs. Record head, verdict and open claims each time. After that settle disagreements with evidence and report the rest under **Not proven**. Never carry a verdict to a new head. Escalate only a product decision or a merge exception.

Report one line: `Proof check: <provider/model> PROVEN 4/4` or `GAPS 2/5: <ids, one phrase each>`.
