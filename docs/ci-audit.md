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
| `--covered-before`, `--covered-after`, `--covered-control` | one file per repeat, in the same order as the report files, naming what actually ran: one test, target or file a line, or `job/step`, a tab and the id. Order and duplicate lines within a file are ignored, so a retried test counts once; run a test twice on purpose by listing it under two steps. |
| `--cache-before`, `--cache-after` | `cold` or `warm` |
| `--min-runs` | fewest repeats per side, default 3 |
| `--json` | the same result for scripts |

A time change is clear at 10% and 0.5 s or more.
It counts only when the control stays clear of the baseline and agrees with the change, and the change is larger than the run-to-run spread (p95 minus p50).
Three repeats cannot rule out chance, so use more on a busy machine.

A job or step is `uncertain` when a covered list is missing, is not one per repeat, or differs between repeats, sides or the control (a job is uncertain when any one of its steps differs, even if another step covers the same tests), when the cache state is missing or differs, the control is missing or moved, a job with several steps has no per-step list (for its steps), several jobs have no per-job list, a run failed or was cancelled (nested runs count for the job too), repeats are too few, a step ran a different number of times in different repeats of one side, records were unreadable, only one side had `ai-setup-ci`, or a step ran on one side only. It is also uncertain when covered tests moved between steps with the same pooled list, the control has different steps, resources were measured in only some control runs, one name is used by several projects, the change is within the spread of repeat medians, of whole-job totals per repeat or of the control, the median and the mean time per run of a step disagree on the change, a job or step name is shared by several projects or phases in any side, or one file is given as more than one measurement (including copies by link). Labels may only use letters, digits, dots, dashes and underscores, timings must be finite and not negative, and an input that breaks this is refused (exit 1) with its side and repeat number but never its path or value.
The numbers are still printed.
A reused record directory makes each report include the earlier repeats, which the tool cannot see.
The lists are what you collected: the tool cannot check that they are what ran, so say how you made them.

Each CPU, memory, I/O or queue value shows only when every attempt behind it, in every repeat of that side, reported it; a value that is missing on one side shows as unknown there and the other side still prints. A control whose resources were measured differently from the baseline blocks the verdict. A measured zero is a value.
Peak RSS is sampled, and is the highest single step, not a sum.
Bytes written are left out: the report does not say how many runs measured them.

| Exit | Meaning |
|---|---|
| 0 | every job has a verdict |
| 1 | unreadable input, a file given as more than one measurement, an unreadable covered list, or numbers that are not finite or are too large to compare |
| 2 | wrong usage |
| 3 | at least one job is uncertain |

## From a weekly script

`diff --json` with its exit status is enough for a local weekly script to keep a baseline report and compare the newest one against it.
The script chooses the workload, lists what ran in each repeat and the control, and states the cache state; nothing here schedules, sends or changes anything.
Each measurement gets its own record directory or timings file, for example:

```sh
<skill>/scripts/ci-compare diff --before base-1.json base-2.json base-3.json \
  --after new-1.json new-2.json new-3.json \
  --control again-1.json again-2.json again-3.json \
  --covered-before base-1.ids base-2.ids base-3.ids \
  --covered-after new-1.ids new-2.ids new-3.ids \
  --covered-control again-1.ids again-2.ids again-3.ids \
  --cache-before warm --cache-after warm --json
```
Hosted CI figures come from your own forge queries, not from this tool.
