---
name: ci-audit
description: Use when asked why a project's CI or local gates are slow, costly or flaky ("ci audit").
---

# CI audit

Find where a project's gates waste time or machine resources, and show it with
measurements. Report findings only: change no workflow, cache or test
selection unless asked. Data stays on this machine: run no `ai-setup-ci
export`, upload nothing, and ingest no GitHub telemetry.

## 1. Find the gates

Read, in order: `.agents/ai-setup.md`, `./verify explain --json`, CI workflow
files, `Makefile` / `justfile` / `package.json` / `flake.nix`. List each gate
with its command, what it selects and what it needs set up.

## 2. Read the gates for waste

| Look for | Evidence that counts |
|---|---|
| Same setup, build or install in several jobs or steps | the repeated commands, and their time |
| Cache misses: unstable keys, no restore, wiped directories | a second run as slow as the first, tool cache logs |
| Selection wider than the change: full suite for docs, no path filter | changed paths against what ran |
| Setup slower than the cases it serves | setup step time against test step time |
| Retries and flaky reruns | retry settings, repeated runs, mixed outcomes on one commit |
| Work queued or fighting for CPU, memory, ports or a lock | wall time up while CPU time is flat |

## 3. Measure

Measure only gates that are safe to run locally: no deploy, publish, migration,
paid service or credential. Run one benchmark at a time on a shared machine
(`flock <lock> ...`), and measure nothing else heavy beside it.

With `command -v ai-setup-ci`, give every repeat of every variant its own record
directory and report:

```sh
export AI_SETUP_CI_DIR="$scratch/before-1"
ai-setup-ci run --project demo --job unit --step test --phase test -- make test
ai-setup-ci report --json >"$scratch/before-1.json"
```

Wrap the whole job as one outer step when steps overlap: nested steps are
listed but never added to the job again.

Without it, say so in the report. `ci-compare record` keeps time and exit
status only, and everything else stays unknown:

```sh
<skill>/scripts/ci-compare record --file "$scratch/before-1.tsv" --job unit --step test -- make test
```

## 4. Compare the same workload

Same commit inputs, same selection, same cache state, same labels, at least 3
repeats per side. For each repeat of each side, and of the control, write the ids
of what actually ran to its own file, one a line: test ids from the runner's verbose or JSON output, or the targets
or files a build or lint step covered. A result replayed from a cache did not
run. A count is not enough, because one test can replace another. With several
steps or jobs, such as shards, prefix each line with `job/step` and a tab, so a
test moved between them is seen. A test listed twice in one file counts once,
so a retry does not change the list. Never count a nested step twice.

Measure before, after, then before again as the control, and alternate the
variants repeat by repeat when you can. A baseline that moves by itself means
the machine drifted, not that the change worked. A change smaller than the
run-to-run spread is noise too: add repeats or wait for a quieter machine.

```sh
<skill>/scripts/ci-compare diff --before before-*.json --after after-*.json --control again-*.json \
  --covered-before before-*.ids --covered-after after-*.ids --covered-control again-*.ids \
  --cache-before warm --cache-after warm
```

Exit 3 means a job is uncertain: give the reasons, claim no win. A step marked
uncertain claims nothing either, even when its job has a verdict. A step can be
faster while its job is slower, so lead with the job. Step time is summed, so
it is wall time only when steps do not overlap.

## 5. Report

One finding per row, biggest proven cost first:

| Finding | Evidence | Time | Resources | Reliability | Coverage risk | Confidence |
|---|---|---|---|---|---|---|

Keep time and resources apart. Mark what was not measured as unknown, and what
was inferred from reading as unmeasured. A change that skips tests or checks is
a coverage change, not a speedup.
