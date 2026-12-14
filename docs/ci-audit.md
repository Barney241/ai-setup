# CI audit

The [`ci-audit` skill](../skills/ci-audit/SKILL.md) finds waste in a project's gates and compares before with after.
It reads and runs things on this machine only.

## `ci-compare`

`record` times one command where `ai-setup-ci` is not installed. It passes input and output through, returns the command's status, and appends `job, step, seconds, status` to a file.

`diff` takes two files, each from `ai-setup-ci report --json` or from `record`.

| Option | Meaning |
|---|---|
| `--repeats` | times the whole workload ran on each side. Job figures are totals divided by it, so retries count. |
| `--tests-before`, `--tests-after` | distinct tests that actually ran |
| `--cache-before`, `--cache-after` | `cold` or `warm` |
| `--min-runs` | fewest runs per step and repeats per job, default 3 |
| `--json` | the same result for scripts |

A time change is clear at 10% and 0.5 s or more.

A job or step is `uncertain` when the test count or cache state is missing or differs, a run failed or was cancelled, runs are too few, records were unreadable, only one side had `ai-setup-ci`, or a step ran on one side only.
The numbers are still printed.
A matching test count does not prove that the same tests ran, so say how the workload was fixed.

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
The script chooses the workload and states the test count and cache state; nothing here schedules, sends or changes anything.
Hosted CI figures come from your own forge queries, not from this tool.
