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

- stdin, stdout, stderr, inherited file descriptors, the working directory and the environment go to the command unchanged. The only additions are `AI_SETUP_CI_JOB_RUN`, `AI_SETUP_CI_PARENT` and `AI_SETUP_CI_DEPTH`, which link nested runs, and `AI_SETUP_CI_SLOT` for a scheduled run.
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

## Scheduling

Give a run a reservation and it waits until this machine has room. Without one of these options nothing changes.

```sh
ai-setup-ci run --project demo --job verify --cpus 8 --memory 4G -- ./verify full
ai-setup-ci run --project demo --job bench --exclusive --max-wait 900 -- make bench
ai-setup-ci status
```

| Option | Meaning |
|---|---|
| `--cpus N` | CPUs to reserve, default 1 when another reservation option is given |
| `--memory SIZE` | memory to reserve, in bytes or with `K`, `M`, `G`; default none |
| `--exclusive` | the whole CPU budget, and no other scheduled job beside it |
| `--max-wait SECONDS` | give up after this long with exit 75; default wait without limit. A run that had to wait at all is not started once it has passed; `0` tries once. |

Reservations are **advisory**: nothing caps what the command then uses, and work started without a reservation is noticed only through pressure and free memory.
Work that a daemon does for the command, such as a Nix or Docker build, is outside them too.

### Admission

- CPU budget: the CPUs available, less an eighth and at least two. `AI_SETUP_CI_CPU_BUDGET` sets another, up to the CPUs available.
- Memory budget: three quarters of the memory. `AI_SETUP_CI_MEMORY_BUDGET` sets another. A floor of 5%, at least 2 GiB (a quarter of a small machine), always stays free: free memory must cover every reservation plus that floor.
- A cgroup's limits lower both. Under a memory limit, free memory is the smaller of the machine's and what the tightest limit has left, counting inactive file cache as free.
- Pressure (`/proc/pressure`): nothing starts while memory is fully stalled 10% of the time. A second job does not start above 50% CPU pressure, and nothing starts above 80%. Without pressure figures the 1-minute load per CPU is used, above 1.5 and 3.
- Every job should see the same budgets; each one decides with its own.

A reservation that can never fit is refused with exit 2 before queueing.
If the queue cannot be read or written, or the command cannot be supervised, for example with no file descriptors left, a scheduled run exits 70 and does not start the command.

### Order

The next job is the one whose `--project` holds the fewest reserved CPUs, then the oldest.
Only that job may start, so a large one is not overtaken by later small ones; after 2 minutes of waiting a job goes before all newer ones.
When nothing is admitted, a job that does not fit the machine right now does not hold back one that does.
The CPU and memory budgets of the machine count every running reservation, in any cgroup. A cgroup CPU quota or memory limit counts only the reservations inside that cgroup (including any limited parent it shares), so a job stuck behind its own cgroup never holds back a job outside it.
A job that its own cgroup memory limit cannot fit is passed over until it can. A job held back only by reservations inside its own cgroup is passed over for 2 minutes; after that it goes before newer jobs that share a limiting cgroup with it, while jobs that do not share the limit that blocks it still go first. The limit that blocks it is the one whose own room or budget is short, whichever level it is on, so jobs that share only a parent with room to spare are not held back, while jobs under a parent that is itself short are. Jobs that share only an unlimited parent are not held back.
Each ticket carries opaque scope ids (a hash of the cgroup's identity, never a path) and their limits; status and records never show them. A ticket without scope information, for example one written by an earlier version, counts against every cgroup limit, and a waiter without it is checked against its own limits before it starts. Limits that cannot be read stop the run with exit 70, and so does a host that mounts cgroup v2 but does not say which cgroup the job is in. A host without cgroup v2 and a job in the root cgroup run as unlimited.
An entry in the queue directory (the `lock` file or a `*.ticket`) that is not a regular file, or is larger than 64 KiB, is refused before anything else is decided: the run exits 70 without starting, names the file, and leaves it in place. Running jobs are not affected. To recover, wait until no `ai-setup-ci` job is running (`ai-setup-ci status`), delete the named file, and run again; ordinary stale tickets of normal size are cleaned automatically, but only once every entry has been read, so a refused run deletes nothing.
Rolling back to an earlier version: wait until `ai-setup-ci status` shows no jobs; the older version refuses newer tickets with exit 70 until they are gone, and tickets with no live owner are removed automatically on the next run. Never delete the `lock` file or a ticket that a running job holds.
A waiting run that is stopped (`Ctrl-Z`) is passed over after 10 seconds.

### Lifetime

- The queue is one locked file per job in `~/.cache/ai-setup-ci/queue` (`AI_SETUP_CI_QUEUE_DIR`). There is no daemon. Jobs that see different directories do not see each other.
- A reservation ends when the command ends, even if the command left background processes running.
- Cancelling a waiting run ends it with that signal and starts nothing. No record is written for a run that never started.
- A scheduled command runs under a small `ci-reservation` process. If `ai-setup-ci run` is killed, that process sends the command `SIGTERM` and keeps the reservation, shown as `orphaned`, until every process below it has ended, including ones that changed their environment or session. A daemon the command started keeps it too; work handed to a process that was already running is not seen. If the `ci-reservation` process is itself killed, the command gets `SIGTERM` and the reservation is not kept.
- A nested reserving run uses the enclosing reservation without waiting. Asking for more than it holds is refused with exit 2. Siblings are not added up.
- Caches, the working directory, the environment (apart from `AI_SETUP_CI_*`) and tool job counts are left alone: pass `-j` or the like yourself to stay inside `--cpus`.

`status --json` gives the state, labels, reservation, seconds in that state and what a waiting job waits for. It holds no command, path or process id.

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
| `queue_seconds` | supplied or exact | start minus `--queued-at`, else the time a scheduled run waited for admission |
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
`ai-setup-ci run` never touches the network, and sending is manual unless the timer described in [ci-export.md](ci-export.md) runs, which is off by default and runs only where `programs.ai-setup.ci.export.enable = true` is set explicitly.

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
