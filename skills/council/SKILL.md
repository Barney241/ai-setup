---
name: council
description: Use when the user says "council".
---

# Council

Before an audit, address outstanding PR comments, fix known issues, and run
relevant checks. Give council the updated implementation; do not defer known
fixes until reviews return. If the user wants to discard the implementation
and explore new ideas, skip fixes to code being replaced.

Bring in three delegates (five from round 2 of a code review) to help with the
user's request, usually for review or feedback. Use the default seats from the global model roster:
`Claude Opus (low effort)` on `claudeAgent`, `GPT Sol (high)` on `codex`, and
`Gemini Neon (high)` on `antigravity`. If the user's instructions name specific
seats or efforts, use those. Give every delegate the `precision-review` contract
for code reviews.

In T3 Code, use `orchestrator_capabilities` to resolve the models, then
`delegate_task` to start one delegate per model in parallel. Elsewhere, use
the harness's subagent tools. Before every round, check quota and fill an
exhausted or unavailable seat per the global Models rules, with the disclaimer.

Give each delegate the request and relevant context. For review or feedback,
keep their work read-only. Collect their responses and summarize the useful
findings, disagreements, and recommended next steps.

Do not wait idle. When a result arrives, check its findings against the code
at once and decide what to fix while the other delegates run. Do not edit
files while a delegate still reviews the same checkout. If the user's
instructions mark a delegate as non-blocking, do not wait for it; treat a
late result as feedback and do not record its score.

For a code review, ask each delegate for a score out of 10.
Follow the global Review rounds policy across all seats, including extensions.

Run the code review rounds like this:

1. Independent: the three default seats review without seeing each other's
   findings.
2. Challenge: add two big-model seats, `Claude Fable (low)` and
   `GPT Astra (low)`. After the round 1 fixes, give all five the current diff
   and every round 1 finding, numbered and without its author, with your fix or
   reason for declining. Each seat marks every finding `confirmed` or `refuted`
   with evidence from the revision it was raised on, says whether the fix holds,
   then adds what was missed.
3. Final diff: all five check the fixes, challenge the new round 2 findings the
   same way and settle what is still disputed.

Judge a disputed finding by its evidence, not by the number of votes. Check the
code yourself before you drop or fix it. Fix supported round 3 findings and
verify them locally. Only a blocker starts another round, under the global
Review rounds policy. Report unresolved blockers and disagreements as open. The
big models sit in the last round, so council has no separate final pass.

If the work ends in a pull request, put the results in the PR description.
Put this section before the model and harness line at the end:

```markdown
## Council review

Rounds: 3

| Delegate | Round 1 | Round 2 | Round 3 |
| --- | --- | --- | --- |
| Claude Opus | 7/10 | 9/10 | 9/10 |
| GPT Sol | 8/10 | 10/10 | 10/10 |
| Gemini Neon | 7/10 | 9/10 | 9/10 |
| Claude Fable (low) | - | 8/10 | 9/10 |
| GPT Astra (low) | - | 8/10 | 9/10 |

Disputed: <finding> · <decision and evidence>, or none
```

Name a substituted row after the model and effort that ran, plus the seat it
fills, such as `Claude Fable (medium, for GPT Sol)`, and put its disclaimer under
the table. If a delegate gives no score, write `no score`. Do not invent one.
If the PR is open, edit the description. Do not post a comment for this.
If there is no PR, put the same results in the final reply only.

Consolidate supported fixes per round. Verify final fixes locally and
report open issues and any missing approval.

Do not let repeated reviews result in scope creep. It is your job to fight to
keep scope limited.
