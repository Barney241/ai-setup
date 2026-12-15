# CI audit

The [`ci-audit` skill](../skills/ci-audit/SKILL.md) finds waste in a project's gates and compares before with after.
It reads and runs things on this machine only.

## `ci-compare`

`record` times one command where `ai-setup-ci` is not installed. It passes input and output through, returns the command's status, and appends `job, step, seconds, status` to a file.

`diff` takes `--before`, `--after` and `--control` files, one for each repeat, each from `ai-setup-ci report --json` or from `record`.
One report over several repeats cannot show that each of them ran, so give every repeat its own record directory or timings file.

| Option | Meaning |
|---|---|
| `--before`, `--after` | one file per repeat. Job figures are totals divided by the number of files, so retries count. |
| `--control` | the before side measured again after the after side |
| `--covered-before`, `--covered-after` | files naming what actually ran, one test, target or file a line, or `job/step`, a tab and the id; order and repeats are ignored |
| `--cache-before`, `--cache-after` | `cold` or `warm` |
| `--min-runs` | fewest repeats per side, default 3 |
| `--json` | the same result for scripts |

A time change is clear at 10% and 0.5 s or more.
It counts only when the control stays clear of the baseline and agrees with the change, and the change is larger than the run-to-run spread (p95 minus p50).
Three repeats cannot rule out chance, so use more on a busy machine.

A job or step is `uncertain` when the covered list or cache state is missing or differs, the control is missing or moved, a job with several steps has no per-step list (for its steps), several jobs have no per-job list, a run failed or was cancelled (nested runs count for the job too), repeats are too few, a step ran a different number of times in different repeats of one side, records were unreadable, only one side had `ai-setup-ci`, or a step ran on one side only.
The numbers are still printed.
A reused record directory makes each report include the earlier repeats, which the tool cannot see.
The lists are what you collected: the tool cannot check that they are what ran, so say how you made them.

CPU, memory and I/O show only when every run of every counted step reported them.
Peak RSS is sampled, and is the highest single step, not a sum.
Bytes written are left out: the report does not say how many runs measured them.

| Exit | Meaning |
|---|---|
| 0 | every job has a verdict |
| 1 | unreadable input |
| 2 | wrong usage |
| 3 | at least one job is uncertain |

## From a weekly script

`diff --json` with its exit status is enough for a local weekly script to keep a baseline report and compare the newest one against it.
The script chooses the workload, lists what ran and states the cache state; nothing here schedules, sends or changes anything.
Hosted CI figures come from your own forge queries, not from this tool.
