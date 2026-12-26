# Which effort level to use

Tasks rebuilt from real sessions that ran at high, xhigh or max, each run again at low, medium and high. Every task has a
grader with hidden checks, so the score is what the work got right, not how it reads.

## Short answer

| Level | Use it for |
|---|---|
| low | One clear task with a way to check it: a bug with a known symptom, a feature with a written spec, a repo-wide change with one rule, a diff review, a CI or config edit, a log or data question, tests, triage |
| medium | The default for everything else: vague tickets, several goals at once, sessions that run for hours, leading other agents |
| high | A second try after medium missed something real, or a change that is costly to undo (migrations, auth, billing) |
| xhigh, max | Nothing here supports them. Use one only when a high run failed and you know what it missed |

Ask three questions, in this order:

1. Did a medium run already miss something real, or is a mistake costly to undo? Use high.
2. Is the goal vague, or does the session have to carry decisions for hours? Use medium.
3. Otherwise the task is clear and a test, CI or a short read will catch a mistake. Use low.

Size alone is no reason to go up: low also passed the four large tasks. Move up when a result is wrong, not when a task
sounds important. The low row is what the runs below support. The medium and high rows are caution, because nothing here
needed more than low.

Helpers started with T3 `delegate_task` run at the thread's level when `target.options.effort` is left out. A thread at
xhigh then pays xhigh for every helper.

## Results

`claude-opus-5-6`, December 2026, no fleet rules loaded. Mean score, with the number of runs in brackets. The last column is
the extra cost of high over low.

| Task | Kind | low | medium | high | xhigh | high costs |
|---|---|---|---|---|---|---|
| `e01-cursor-microseconds` | bugfix | 1.00 (2) | 1.00 (3) | 1.00 (2) |  | +3% |
| `e02-two-gates` | ci-config | 0.98 (3) | 0.98 (3) | 0.95 (3) |  | +18% |
| `e03-sleep-inhibitor-log` | debugging | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +25% |
| `e04-release-digest` | summarise | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +11% |
| `e05-why-is-chat-off` | code explanation | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +11% |
| `e06-partner-conversations` | data question | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +39% |
| `e07-task-overcount` | SQL / telemetry data | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +40% |
| `e08-provider-link-cap` | multi-file feature | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +11% |
| `e09-auth-test-coverage` | test writing | 0.97 (3) | 1.00 (3) | 1.00 (3) |  | +29% |
| `e10-antipattern-and-lint` | refactor and enforcement | 1.00 (3) | 1.00 (1) | 1.00 (1) |  | +66% |
| `e11-diff-review` | code review | 1.00 (1) | 1.00 (1) | 1.00 (1) |  | +21% |
| `e12-manual-heating-override` | state machine debugging | 1.00 (1) | 1.00 (1) | 1.00 (1) |  | +43% |
| `e13-redelivery-premise` | investigation | 1.00 (1) | 1.00 (1) | 1.00 (1) |  | +52% |
| `e14-halve-ci-time` | ci-optimisation | 1.00 (1) | 0.90 (1) | 1.00 (1) | 0.90 (2) | +45% |
| `e15-access-checks-everywhere` | security-fix | 1.00 (1) | 1.00 (1) | 1.00 (1) |  | +48% |
| `e16-backlog-triage` | triage | 1.00 (1) | 1.00 (1) | 1.00 (1) | 1.00 (2) | +25% |
| `e17-large-diff-review` | large code review | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +55% |
| `e18-pricing-rules-from-spec` | feature from a written spec | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +42% |
| `e19-lost-and-doubled-jobs` | concurrency debugging | 1.00 (3) | 1.00 (3) | 0.99 (3) |  | +31% |
| `e20-dollars-to-cents` | repo-wide change | 1.00 (3) | 1.00 (3) | 1.00 (3) |  | +25% |

Over the 20 tasks low scored 0.998, medium 0.994 and high 0.997, and no run at any level failed a critical check. One run of
each task costs about $6.50 at low, $6.86 at medium and $8.77 at high, at API prices. The time difference was largest on
`e17`: 84 seconds at low, 295 at high. `e20` took 8 to 21 minutes at every level, much of it waiting for test scripts the
model wrote itself.

## What this does not show

- Low and medium matched high on every task, including the four built to find the limit, so these tasks do not show where low
  starts to fail. They are smaller than the sessions they came from: one goal, a small repo, and nothing carried over from
  hours of earlier work.
- `e11` to `e16` have one run per level, and `e10` has one at medium and high. That is enough to catch a collapse, not a
  small drop.
- Only Opus 5.6 was tested. A smaller model may need a higher level for the same task.

## Judge a level

A lower level is good enough for a kind of work when, on the same model, with at least three runs at each level:

- its mean score is within 0.05 of the higher level, and
- it has no critical failure that the higher level avoids.

```bash
python3 evals/run.py prepare levels --case 'effort/e1[789]*' --case 'effort/e20*' --tree work=. --model claude-opus-5-6 \
  --effort low --effort medium --effort high --runs 3
python3 evals/run.py launch levels --jobs 8
python3 evals/run.py grade levels --by case,effort
```

Rerun when the model changes. To add a task, pick one you ran at a high level, rebuild its shape with invented names, and
give the grader hidden checks that a quick answer would miss.
