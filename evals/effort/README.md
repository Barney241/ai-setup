# Which effort level to use

Tasks rebuilt from real sessions that ran at high, xhigh or max, each run again at low, medium and high. Every task has a
grader with hidden checks, so the score is what the work got right, not how it reads.

## Short answer

| Level | Use it for |
|---|---|
| low | One clear task with a way to check it: a bug with a known symptom, a CI or config edit, a log or data question, a summary, tests for existing code, triage |
| medium | The default for everything else: features across several files, reviews, vague tickets, leading other agents |
| high | A second try after medium missed something real, or a change that is costly to undo (migrations, auth, billing) |
| xhigh, max | Nothing here supports them. Use one only when a high run failed and you know what it missed |

Start one level lower than feels right, and move up when a result is wrong, not when a task sounds important. The low row
is what the runs below support. The medium and high rows are caution, because nothing here needed more than low.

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

Over the 16 tasks low scored 0.997, medium 0.993 and high 0.997, and no run at any level failed a critical check. One run of
each task costs about $3.20 at low, $3.64 at medium and $4.38 at high. High took about a third longer than low.

## What this does not show

- Low and medium matched high on every task, so these tasks do not show where low starts to fail. They are smaller than the
  sessions they came from: one goal, a small repo, and nothing carried over from hours of earlier work.
- `e11` to `e16` have one run per level, and `e10` has one at medium and high. That is enough to catch a collapse, not a
  small drop.
- `e17` to `e20` are larger and were built to find the limit. Their graders are checked but no model has run them.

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
