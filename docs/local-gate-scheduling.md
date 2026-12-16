# Automatic gate scheduling

`local-gate` is the prefix agents use for a project's local gates. Besides timing the gate, it now takes a CPU reservation from the `ai-setup-ci` scheduler, so gates started by several sessions on one machine queue instead of piling up. Local gates run normally by default. The automatic reservation and the metrics record happen only when `AI_SETUP_LOCAL_GATE=on` (exactly that word) is set in the environment, which a machine that wants it sets itself. Unset, empty, `off`, `ON` or any other value runs the command plainly, with no record, no reservation and no warning, even when a trusted tool is installed. Explicit `--cpus`, `--memory` and `--exclusive` requests keep their contract without the variable. Nothing is intercepted: a command that does not go through `local-gate` is never reserved, and no shell, `PATH` or global hook is changed.

## What is reserved

| Phase | CPUs | Notes |
| --- | --- | --- |
| `setup`, `lint` | 1 | |
| `build`, `test`, `package` | 2 | |
| `deploy`, `other` | none | measured only |

- Memory has no default: nothing reliable says how much a gate needs, and over-declaring costs batch time. Set it per gate when it is known.
- The default is capped to the scheduler's own budget (`ai-setup-ci status --json`), which already includes `AI_SETUP_CI_CPU_BUDGET`, CPU affinity and cgroup limits, so a default is never refused as too large. A one-CPU machine reserves 1.
- A wait is bounded: 1800 s by default. The reservation is advisory, as with `--cpus` (see `ci-metrics`).

## Tuning

| Variable | Meaning |
| --- | --- |
| `AI_SETUP_LOCAL_GATE_RESERVE` | `phase=CPUS` list, for example `test=4,build=2` |
| `AI_SETUP_LOCAL_GATE_CPUS` | CPUs for this run, wins over the list |
| `AI_SETUP_LOCAL_GATE_MEMORY` | memory for this run, bytes or `K`, `M`, `G` |
| `AI_SETUP_LOCAL_GATE_MAX_WAIT` | seconds to wait for a slot, 1 to 86400 |

A value that is not usable is never reduced silently: the gate prints the name of the variable (never the value) and runs without a reservation. A configured request larger than the machine's budget is not reduced either: the gate prints that it is larger than the scheduler budget (no variable name, no value) and runs without a reservation.

## Native gates

A repo whose entrypoint already times and schedules itself says so in `.agents/ai-setup.md`:

```
## Native gates

- `./verify fast`, `./verify full`
- `dev_scripts/heavy-gate.sh`
```

Agents run those unchanged: no `local-gate` prefix, no flags, no second slot. Any gate not listed uses the helper above.

## When the automatic reservation does not apply

Nothing is reserved in these cases. Which ones keep a metrics record is stated per line.

- `--cpus`, `--memory`, `--exclusive` or `--max-wait` is given: the explicit request is passed unchanged, and an `ai-setup-ci` that cannot schedule exits 70 as it always did. Explicit requests are never combined with a default.
- `AI_SETUP_LOCAL_GATE_SCHEDULE=off` (also `0`, `false`, `no`, `disabled`): the gate keeps its metrics record and takes no slot.
- `AI_SETUP_LOCAL_GATE=off`, `CI` or `GITHUB_ACTIONS` set, or the gate runs inside another `ai-setup-ci` run: the command runs plainly, with no record and no slot (nested runs never take a second slot).
- A repo's `heavy-gate.sh` is an ancestor process. It holds its own slot, so the gate must not take another. The process tree is what is checked (the script a shell runs, up to 24 ancestors, not any argument that happens to share the name); a `HEAVY_GATE_KILL_GRACE_SECONDS` variable alone proves nothing. Where a different wrapper holds a slot, add `AI_SETUP_LOCAL_GATE_SCHEDULE=off` to the invocation.
- The installed `ai-setup-ci` cannot schedule or report its budget (an older package): one warning line, then the gate runs with metrics only.

The wait is spent once: the time the budget probe takes is subtracted from the wait given to the scheduler, and a probe that does not answer within the wait ends the gate with exit 75 without starting the command.

## Remote workers

Off by default, and nothing in this repo knows a host or a private project. A machine with its own worker setup can let two of ai-setup's own test gates, and one gate it configures itself, run elsewhere. All of this must hold:

- `AI_SETUP_LOCAL_GATE=on` and `AI_SETUP_CI_WORKERS` is not empty;
- `/run/current-system/sw/bin/ci-worker-run` exists, is executable and passes the same trust check as `ai-setup-ci`;
- phase `test`, and the working directory is the root of a git checkout;
- the gate is one of the two built in or the configured one (below);
- no `CI`, parent run, heavy gate, scheduling flag, `AI_SETUP_LOCAL_GATE_SCHEDULE=off`, `AI_SETUP_LOCAL_GATE_CPUS` or `AI_SETUP_LOCAL_GATE_MEMORY`.

Anything else runs here as before. A command typed without `local-gate` is never routed.

Built in: project `ai-setup`, command exactly `python3 -I -m unittest discover -s tests -p test_ci.py` or the same with `test_ci_admission.py`, in an ai-setup checkout where every file the gate sends is a regular file, not a symlink.

Configured: the machine may name one more gate in `/etc/ai-setup/ci-gate.json`, read only after the two variables above enable routing:

```json
{ "project": "example", "gate": "example-unit", "argv": ["go", "-C", "tools/example", "test", "-count=1", "./..."] }
```

- The file must be owned by root, not group or world writable on any path hop, at most 4096 bytes, with exactly these three keys. Anything else is ignored without a warning.
- The match is narrow: that project label, that argv item for item, and `GOWORK=off` in the environment. The argv is only compared, never executed from the file.
- Whoever installs the file owns the gate: the client and the runner must know the same gate name, decide which files are sent and check them. When the client refuses the tree it reports `prestart` and the gate runs here.

The helper calls `ci-worker-run --root ROOT --gate GATE --status-file PATH`. The client picks the worker, sends the gate's fixed files (including uncommitted changes) and writes one line to the status file: `dispatched` before the first request byte, or `prestart` when nothing ran.

| Result | What happens |
| --- | --- |
| `prestart` | the gate runs here once, with its normal reservation and record |
| `dispatched` | the client's status is returned: the remote code, `128+N` for a signal, `70` when the result is lost. It is never run again |
| neither | never run again; a status of 0 becomes 70 |
| the gate is cancelled | the signal reaches the client; it is not run again |

The sender keeps one record per gate that ran: step `remote`, no reservation, no arguments, paths, output or host names. A `prestart` attempt leaves no record. If the record cannot be saved, one warning is printed and the status is unchanged. Remote output arrives as the client prints it, so the gate's own stderr is merged into stdout.

## Exit status and cancellation

A gate that runs here is started by `exec`: its arguments, streams, working directory and exit status are untouched. Cancelling a waiting gate (`SIGTERM`, `SIGINT`) starts nothing and frees the place in the queue. When the wait ends the gate exits 75 without having run the command. Nothing retries a gate after `ai-setup-ci` was started, because exit statuses 70 and 75 can also be the command's own.

With a heavy gate outermost, keep its kill grace above the inner 25 s:
`HEAVY_GATE_KILL_GRACE_SECONDS=35 dev_scripts/heavy-gate.sh ~/.agents/skills/prove/scripts/local-gate print-api-v2 test test -- go test ...`.
