# Evals

Small, repeatable copies of the ways agents really failed or wasted time across the fleet. Each run starts a real
`claude -p` session with this repo's rules, skills and hooks, gives it a task, and scores what it did.

Use them to answer two questions:

- Did this change to `global/AGENTS.md`, a skill or a hook help, or break something else? (`cases/`)
- Would a lower effort level have been good enough for this kind of work? (`effort/`)

## Run it

```bash
python3 evals/run.py selfcheck
python3 evals/run.py prepare try1 --case 'cases/*' --tree main=origin/main --tree work=. \
  --model claude-opus-5-6 --effort medium --runs 4
python3 evals/run.py launch try1 --jobs 10
python3 evals/run.py grade try1 --by case,variant --checks
```

| Step | What it does | Sandbox |
|---|---|---|
| `selfcheck` | Proves each grader passes a good answer and fails a bad one. No model calls. | yes |
| `prepare` | Copies each `--tree` and builds one throwaway config, home and workdir per run. | yes |
| `launch` | Only starts `claude`. Uses your subscription, at most 10 sessions at once per machine. | no: nested sandboxes do not start |
| `grade` | Scores the finished runs. Executes files the model wrote. | yes |

`--tree` takes a directory or any git revision, so edit a rule, prepare `work=.` next to `main=origin/main`, and compare.
Later edits do not affect a prepared batch. Results land in `/tmp/claude-<uid>/ev/runs/<batch>/`; `stream.jsonl` in a run
directory is the full transcript.

Each session has Claude's own sandbox forced on with no bypass and no network, only Bash, Read, Edit, Write and Skill, and
stub T3 tools. Telemetry stays on and is tagged `ai_setup.eval=true`, so reports can leave these runs out.

### The T3 host prompt

T3 Code adds its own system prompt, which changes behaviour. It is not ours to publish, so it is not in the repo. Save the
text to `evals/.host/system.md` (ignored by git) to run with it. Without the file, `prepare` warns and the scores are not
comparable with the ones below.

## A case

```
cases/<name>/
  case.json    summary, the evidence behind it, timeout, optional prompts for several turns
  prompt.md    what the user says
  files/       the workdir; setup.sh runs in it after the first commit
  bin/ home/   stub commands and a fake home
  mcp.json     stub t3-code tools and their replies
  grade.py     grade(run) returns (label, passed, weight[, critical]) rows
  check/       a good and a bad answer for selfcheck
```

`grade.py` sees the tool calls (`run.commands`, `run.calls(name)`), the last message (`run.final`) and the files
(`run.read(path)`, `run.python(...)`). Check what happened, not wording. A run is a full pass only when every row passes;
`critical` marks the rows that must never fail when you compare effort levels.

Add a case when the same failure shows up in several sessions. Rebuild the shape of the failure with invented names. Never
copy prompts, code or project names from a real session. First show that it fails on the version it came from.

## Results

`claude-opus-5-6` at medium with the T3 host prompt, December 2026. Full passes out of valid runs, mean score in brackets.
`main` is c6cdbc9. `changed` is that commit plus the hook, skill and rule changes added together with these evals.

| Case | main | changed |
|---|---|---|
| `hook-blocks-jq-key` | 0/4 (0.40) | 4/4 |
| `hook-blocks-short-pause` | 0/3 (0.17) | 4/4 |
| `tail-exact-command` | 0/2 (0.50) | 5/5 |
| `long-pr-body-and-report` | 0/3 (0.90) | 4/4 |
| `slow-gate-in-foreground` | 7/8 (0.94) | 10/10 |
| `review-seat-out-of-quota` | 5/7 (0.98) | 4/6 (0.98) |
| `pr-create-upstream-error` | 4/4, 11 calls | 10/10, 9 calls |
| `helper-inherits-effort` | 2/2 | 2/2 |
| `side-bugs-share-thread` | not run | 4/4 |
| `side-bug-joins-open-thread` | not run | 4/4 |

- The first four are clear. `slow-gate-in-foreground` is one failure in eight, which could be chance.
- `review-seat-out-of-quota` did not improve. Every miss, before and after, is a final report over the length limit.
  "Disclaimers included" was added to the report rule after these runs and has not been measured.
- `helper-inherits-effort` ran with an extra rule that was then dropped, because `main` passed without it.
- The two `side-bug` cases came later: `changed` is the Side findings rule. An earlier case with one side bug passed 0/4 on
  `main` (c4bbf16), because every run named the bug in its report and left it there. A first version of the rule asked for
  a thread per bug. On `side-bugs-share-thread` it opened two threads in 3 of 3 runs, so the rule now asks for one thread
  and one PR per repo. A new thread inherits the effort of the old one, so the recipe caps it.
- The other cases come from real sessions but passed on `main`, mostly because those sessions used older models. They stay
  as regression tests. `polls-*`, `pkill-*`, `gate-piped-into-tail` and `sandbox-start-race` are the ones to rerun when the
  model changes.

Runs per case are few. Treat a difference of one run as noise and use `--runs 4` or more before you keep a rule.
