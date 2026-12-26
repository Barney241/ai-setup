---
name: sol-loop
description: Use when the user says "sol loop" or "soul loop".
---

# sol-loop

This is a workflow for making your code changes more correct before (or
sometimes after) filing a pull request. tl;dr - use OpenAI's GPT Sol to review
your code in a loop.

Make the most minimal possible changes to appease the Sol reviewers. Be careful
of scope creep and don't be scared to push back.

## Budget

- Follow the global Review rounds policy. Keep each pass focused even if
  the previous round found nothing.
- One reviewer per round, then the two-seat final pass (section 5). Reviewers
  must not start subagents or reviewers.
- Keep a ledger: id, severity, outcome, usage if returned. Never guess it.

## 1. Scope

Run `git status --short`. Do not stash, discard, or include unrelated
changes. Limit review to the change paths if they separate cleanly.
Otherwise stop and ask.

Find the base after `git fetch origin`:

- PR: `gh pr view <n> --json baseRefName,headRefOid`. Check out the branch
  only if clean. Confirm `HEAD` is the PR head, or ahead only by this
  change. Base: `git merge-base HEAD origin/<baseRefName>`.
- Local: `git merge-base HEAD origin/<default-branch>`. No remote: a base
  the user names, or `HEAD` for uncommitted changes only.

The change is base to working tree in those paths, with untracked files.
Use one diff command all rounds. State intent and out-of-scope in 1-2
sentences. Run covering checks. Do not send code this change breaks. Note
missing or pre-failing checks in the brief.

## 2. Start Sol

In T3, call `orchestrator_capabilities`. Use the Sol seat from the model
roster in the global rules (the `codex` provider, latest GPT Sol, high
effort) unless the user named a version. For an Astra build, use the Opus
low seat instead. Check quota first and fill an exhausted seat per the
global Models rules, before every round. Do not hardcode an ID. Set the
effort in `target.options`. Record provider, model, and effort only if
exposed. Use `delegate_task` every round (`role: "review"`,
`mode: "async"`). Save `taskId`. New `clientRequestId` per round.
`childThreadId` is storage, not the next target. Do not use
`t3_thread_send`, `create_threads`, or `t3_thread_launch` for review.

If T3 tools are not listed, try one direct capability call. Outside T3, use
a native Sol subagent and keep its ID. In Claude Code, use a custom subagent
only if it is set up to run Sol. If no route runs the seat, fill it per
global Models, with the disclaimer.

Do not edit scoped files while review runs. Wait for the notice. Do not
poll or start a second reviewer, except to fill a seat that failed on quota
(global Models). Timeout, error, or no reply is not
approval. Report a missing seat and preserve the ledger. Respect provider limits.

Round 1 brief (T3 children get no history):

```
Review only. Do not edit, commit, push, comment on PRs, or start subagents.
Repo: <abs path> Base: <sha> Intent: <intent> Out of scope: <scope> Checks: <results>
See: git diff <base> [-- <paths>]; git status --short (read untracked).
If the precision-review skill is installed, follow it, plus the repo's
.agents/ai-setup.md "Review blockers" and "Consumers" and any REVIEW.md files.
Read surrounding code. Find bugs, broken callers, mismatch with intent.
Look past the diff: check who uses what changed, and end with Impact lines.
Skip style unless it hides a bug. Hold to the smallest change. Flag code,
tests, or guards the intent does not need. Other paths, rare cases, small
perf, extra compat: nits. Ask for a test only when you name the regression
existing checks miss.
blocker = intended case wrong. should = real bug callers will hit, in intent. nit = rest.
Reply:
VERDICT: APPROVE or CHANGES
SCORE: <0-10>, how ready this diff is to merge as is
WIN: high|medium|low <why>. RISK: low|medium|high <why> (low = ship as is now)
S1 [blocker|should|nit] <file>:<line> <claim>. Fix: <suggestion> (stable ids)
Impact: <what changed> → <users checked> → <ok | S<n>>, or what you could not check
```

A round scoring below 8 needs a written reason for every finding you
decline. Log each round's score in the ledger.

## 3. Answer findings

Check each finding and severity yourself. Another path, rare case, or
small cost is a nit, whatever label it came with.

- Agree: smallest fix. Prefer delete or narrow over new lock, cache,
  helper, or option. Fix the case that happened and prove it. Keep a test
  only if it clears the repo's testing bar; never add one for a nit.
- Disagree: say why, with evidence (file:line, test, output).
- Nit: decline in one line.
- Real bug outside the scope: decline it here and treat it as a side finding
  (global rules).

Update the ledger. Run targeted tests/checks for the files touched during
intermediate polish rounds, plus `git diff --shortstat <base>`. Always run the
full covering check matrix once after the final pass (section 5) before pushing.
If review grew the diff, cut first. Do not agree just to end the loop.

## 4. Next round

For rounds 2 and 3 use a fresh
`delegate_task` in T3, or follow up the saved native ID. Send the round 1 brief,
the ledger (`fixed:` / `disagree:` / `declined:` + evidence), the same base
diff, and the change since last round. Include the round’s focus and open ids.
Mark each old id `resolved` or `still open: <reason>`.

## 5. Final pass

After the last round and its fixes, run the global Models final pass once:
Claude Fable low and GPT Astra low, in parallel, fresh `delegate_task` each.
Check quota first. Send the round 1 brief, the ledger and the full final diff,
and ask for anything the rounds missed. Answer findings as in section 3 and
verify fixes locally. Do not start another round for them. An unresolved
blocker is reported as open and needs the user's approval for more review.

## 6. Stop and ship

Agreement requires APPROVE from the last round, a completed final pass and no
open substantive concern. Otherwise verify fixes locally and report unresolved
issues. Follow the global Review rounds policy for extensions. Finishing
the rounds alone is never approval.

Do not push during the loop. Push after agreement only if the user asked
to push, ship, or update the PR. If you push to a PR, add above the model
blurb:

`Reviewed with sol-loop: <N> rounds with <model>. Verdict: approved. Final pass: <model> <verdict>, <model> <verdict>`.

Name the models that ran. Add `on <effort>` only if verified. Add the global
Models disclaimer for each substituted seat.

Report: rounds, models, final pass, disclaimers, what review changed, diff size before/after, fixed and
declined findings with reasons, usage if exposed (else say not), pushed or not.
