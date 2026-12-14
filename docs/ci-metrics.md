# CI job metrics

Wrap each CI step to learn what it costs, without changing what it does.

```sh
ai-setup-ci run --job unit --step go-test --phase test -- go test ./...
ai-setup-ci report --days 14
ai-setup-ci export
ai-setup report ci 14
```

`ai-setup-ci` is its own Python program. It does not go through `ai-setup` or a shell, so shell startup files such as `BASH_ENV` affect only a job that reads them itself.
In a checkout it is `bin/ai-setup-ci`; the Home Manager module installs it next to `ai-setup`.
A runner without a checkout can use the package: `nix run github:Barney241/ai-setup#ai-setup-ci -- run -- make test`.
It needs Linux with `/proc` and Python 3.
`ai-setup report ci` is the existing telemetry report command.

## `run`

- stdin, stdout, stderr, inherited file descriptors, the working directory and the environment go to the command unchanged. The only additions are `AI_SETUP_CI_JOB_RUN`, `AI_SETUP_CI_PARENT` and `AI_SETUP_CI_DEPTH`, which link nested runs.
- When file descriptors, processes or memory run short, the command replaces `ai-setup-ci run` and no record is written.
- The exit code is the command's. If the command dies from a signal, `ai-setup-ci run` dies from the same one. A command that cannot start gives 127 or 126.
- A metrics failure prints a warning and never changes the exit status. If supervision itself cannot start or breaks, the command still runs or is still waited for, without metrics.

| Option | Environment fallback | Value |
|---|---|---|
| `--job` | `AI_SETUP_CI_JOB` | label |
| `--step` | `AI_SETUP_CI_STEP` | label |
| `--project` | `AI_SETUP_CI_PROJECT` | label |
| `--phase` | `AI_SETUP_CI_PHASE` | `setup`, `build`, `test`, `lint`, `package`, `deploy`, `other` |
| `--queued-at` | `AI_SETUP_CI_QUEUED_AT` (outermost run only) | epoch seconds or ISO 8601 with a timezone |

A label is 1-64 letters, digits, `.`, `_` or `-`. Anything else is dropped with a warning, and so is anything shaped like an access token or holding 20 or more mixed letters and digits in a row.
That filter cannot recognise every secret.
**Labels are stored and exported as written**, so never build one from a path, a branch or a secret.
A step is identified by `project`, `job` and `step`: name your steps, or they are grouped together.

### Cancellation

`SIGINT`, `SIGTERM`, `SIGHUP` and `SIGQUIT` are passed on, unless they were already ignored.
An ignored `SIGCHLD` stays ignored for the command.
`SIGPIPE` and `SIGXFSZ` always start at their default in the command, even if the caller ignored them: Python replaces the inherited setting before the wrapper can read it.
A nested `ai-setup-ci run` passes signals to its own processes, so the outer one does not send them a second time.

- Sent to `ai-setup-ci run` alone: every process below it gets the signal once.
- Sent to its process group, such as Ctrl-C in a terminal: the group already has it, so only processes that left the group get it from `ai-setup-ci run`. A short-lived helper process in the group tells the two apart.
- `ai-setup-ci run` then waits for the whole tree and kills what is left after `AI_SETUP_CI_GRACE_SECONDS` (default 10).
- After a normal exit, background processes the step started are left running and counted in `processes_left_running`.
- `SIGKILL` of `ai-setup-ci run` cannot be caught: the direct child gets `SIGTERM`, deeper processes may survive, and no record is written.
- A signal sent to the group in the milliseconds while the command is starting can be missed. The grace period then ends it.

## Record

One JSON file per run in `$AI_SETUP_CI_DIR`, default `~/.local/state/ai-setup/ci`, mode 0600.
Records hold no command, arguments, paths, environment or output. Nothing prunes them yet.

| Field | Kind | Meaning |
|---|---|---|
| `schema` | | `1`. Readers skip versions they do not know. |
| `run_id` | identity | unique per `ai-setup-ci run` |
| `job_run_id` | identity | shared by nested runs |
| `parent_run_id`, `depth` | identity | nesting |
| `project`, `job`, `step`, `phase` | identity | labels |
| `started_at` | exact | epoch seconds |
| `queue_seconds` | supplied | start minus `--queued-at` |
| `elapsed_seconds` | exact | monotonic clock |
| `outcome` | | `success`, `failure`, `cancelled`, `spawn_error` |
| `exit_code`, `signal`, `cancel_signal` | exact | command status, and the signal `ai-setup-ci run` received |
| `cpu_user_seconds`, `cpu_system_seconds` | exact for reaped processes | kernel accounting of every process that was waited for |
| `max_process_rss_bytes` | exact | largest single process, not the sum. Unknown when smaller than the wrapper itself. |
| `tree_rss_peak_bytes`, `rss_samples` | **sampled** | highest sum of resident memory seen, sampled every 0.2 s or slower. Misses short peaks and counts shared pages once per process. |
| `read_bytes`, `write_bytes` | exact for reaped processes | storage I/O, not page cache hits |
| `cpu_limit_state`, `cpu_limit_cores` | observed | `limited`, `unlimited` or `unavailable`, from cgroup v2. Limits above what the cgroup mount shows are not seen. |
| `memory_limit_state`, `memory_limit_bytes` | observed | same |
| `cpus_available` | observed | CPU affinity of the wrapper |
| `processes_left_running` | exact | processes still alive at the end |
| `unavailable` | | why a metric is `null` |

`null` means unknown, never zero.
Processes still running at the end, and work done by daemons outside the tree (a Docker daemon, a build server), are not counted.
Cgroup usage counters are not read, because a cgroup is usually shared with other work.

### Nested runs

An outer run's CPU, I/O and elapsed time include its inner runs.
Both reports keep them on separate rows with `nested = 1`.
**Add up `nested = 0` rows only.**

## Reports

`ai-setup-ci report` reads local records; `ai-setup report ci` reads the telemetry store.
Both group by `project`, `job`, `step`, `phase` and `nested`, and give the same columns.

- `*_measured` says how many runs the figure beside it covers. A figure nobody measured shows as `?` or `null`.
- `cores_used` is CPU seconds divided by the elapsed seconds of the runs that measured CPU. Compare it with the cores a job reserves.

## Dashboard

The telemetry dashboard has a "CI & Performance" page that reads `ai.ci_runs`. It shows exported records only.

- Filters are project, host, job and the time range. They are kept apart from the other pages' filters, in `ci_project`, `ci_host` and `ci_job` in the address.
- Totals, trends and the breakdown use `depth = 0`. Nested runs appear as their own rows and in the drilldown.
- A job run is one `job_run_id`. Set `AI_SETUP_CI_JOB_RUN` once per job, or each command counts as its own job run.
- p50 and p95 use runs that passed or failed; total time and CPU time add up every outcome. Pass rate leaves out cancelled runs and counts `spawn_error` as failed.
- Bytes read and bytes written are measured separately, each with its own run count.
- Each filter offers its 300 busiest values and leaves out labels over 300 characters.
- The job table lists the 500 rows with the most total time, plus up to 500 slower steps outside them.
- Rows cannot be opened while the page is loading new filters.
- Records older than the retention are ignored even before ClickHouse deletes them.
- Days and times are UTC, and runs dated more than 5 minutes ahead are ignored. Runs per day is averaged over the range, or over the retention when the range is longer.
- Every figure that can be unknown shows how many runs measured it, and an unknown one shows as `–`.
- Changes compare with the window before. A step is listed as slower when the median of its passed runs grew by at least 20% and 1 s, with at least 5 passed runs in each window.
- A comparison needs twice the range within retention, so with 90 days kept it works for 7, 14 and 30 days.
- "Peak RSS" is the sampled process tree. The largest single process is listed beside it.

## Export

`ai-setup-ci export` posts runs to the OTLP collector in `AI_SETUP_TELEMETRY_ENDPOINT` (or `--endpoint`) as log records: service `ai-setup`, body `ci_run`, one string attribute per non-null field, plus `host.name` (this machine's, or `--host`, which must be a host name and pass the same token filter as labels).
It sends nothing on its own; `ai-setup-ci run` never touches the network.

- Exported runs get an `.exported` marker and are skipped next time. `--all` resends them.
- `ai.ci_runs` keeps one row per `run_id`, so a resend or a retry cannot double count.
- If the collector accepts a batch but rejects some records, the batch is marked `.partial`, the command fails with the count, and only `--all` sends it again, because OTLP does not allow an automatic retry.
- A record file with a missing or invalid field is skipped by both commands, and only the documented fields are exported.
- Raw rows follow the store's `otel.*` retention, 90 days by default.
- The view appears after the telemetry server redeploys `telemetry/schema.sql`.

## Contract for later consumers

- **Test adapters** run under `ai-setup-ci run` and may write their own records keyed by the `job_run_id` and `parent_run_id` they find in `AI_SETUP_CI_JOB_RUN` and `AI_SETUP_CI_PARENT`. They must not repeat the resource figures.
- **A scheduler** reads `ai.ci_runs`. It should treat `null` as unknown, use `outcome = 'success'` rows for sizing, take memory from `tree_rss_peak_bytes` with headroom, and CPU per run from `(cpu_user_seconds + cpu_system_seconds) / elapsed_seconds`. The view holds configured limits, not whether a run was throttled.
- **A dashboard** reads `ai.ci_runs` and filters `depth = 0` for totals.

Adding a field keeps `schema = 1`. Changing the meaning of one needs a new version.
