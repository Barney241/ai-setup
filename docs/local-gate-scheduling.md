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

Off by default, and nothing in this repo knows a host or a private project. A machine with its own worker setup can run `test` and `lint` gates on a disposable private worker instead of here. There is no list of commands: any gate is sent as typed when all of this holds.

- `AI_SETUP_LOCAL_GATE=on` and `AI_SETUP_CI_WORKERS` is not empty.
- The phase is `test` or `lint`.
- The working directory is inside a git checkout, and no argument names a path outside it. The executable (when it contains a slash) and every argument are read as paths from the working directory, with `..` and symlinks resolved, so `src/../../shared` and a link that leads out of the checkout both count as outside. The path as written must be inside too, so a link elsewhere that leads back into the checkout, such as `/proc/PID/cwd`, counts as outside, because the worker does not have it. `./...` and words that are not paths stay inside. For an option such as `--config=PATH` or `-coverprofile=PATH`, everything after the first `=` is checked the same way. Other text inside an argument is not taken apart, for example `-I/path`, `NAME=/path` or a script given to `sh -c`. `/bin/sh`, `/usr/bin/env` and `/dev/null` are allowed.
- An executable without a slash is one of the machine's own tools. The first executable file `PATH` finds for it must be listed under, and with symlinks resolved lie under, `/nix/store`, `/run/current-system`, `/etc/profiles`, `/usr` (not `/usr/local`), `/bin` or `/sbin`, and pass the same trust check as `ai-setup-ci`. A temporary or personal tool, one that shadows a standard name, a hit in the checkout or through a relative `PATH` entry, a link in either direction between such a place and a system one, and a name that is not found all stay here, because the worker's `PATH` would find something else or nothing. Use `./tool` for a tool in the checkout. Only the first word is looked up, not a command that `env` or `sh -c` starts.
- The environment has no result-changing override (below), and standard input is `/dev/null`, a terminal or closed. Anything else, such as a file, pipe, socket or `/dev/zero`, keeps the gate here, even when it is empty, because the worker would not receive it. Some agent shells leave an open socket on standard input; add `</dev/null` to a gate that reads no input so that it can use a worker.
- `/run/current-system/sw/bin/ci-worker-run` exists, is executable, passes the same trust check as `ai-setup-ci`, and answers `ci-worker-run vm-run --capability` with exactly `vm-run-v1` within 10 s. An older client fails this check and is never given a command. A client that was replaced or edited in place since that answer (device, inode, size, modification and change time are compared just before the run) is not used either.
- There is no `CI`, parent run, heavy gate, scheduling flag, `AI_SETUP_LOCAL_GATE_SCHEDULE=off`, `AI_SETUP_LOCAL_GATE_CPUS` or `AI_SETUP_LOCAL_GATE_MEMORY`.

The check runs in its own process group. When it takes too long, that group is killed and the gate runs here. When the gate is cancelled during it, the group is killed, nothing runs here or on a worker, no record is kept and the helper ends with the same signal.

Anything else runs here as before, silently. A command typed without `local-gate` is never routed. The worker client decides which checkouts may leave the machine, from its own configured roots, and refuses the rest before anything starts. The project label is never used for that.

The helper runs `ci-worker-run vm-run --status-file PATH -- COMMAND [ARGS...]` in the gate's own working directory, with the arguments unchanged. The client writes `dispatched` to the status file before it lets the command start, or `prestart` when it refuses and nothing ran.

### What the worker does not get

- **Environment.** No variable is forwarded. Pass one explicitly as part of the command: `local-gate example unit test -- env GOFLAGS=-mod=mod go test ./...`. Arguments travel to the worker and are visible in the local process list, so never put a secret in them.
- **Standard input.** The client reads `/dev/null`. A gate given any other input runs here and reads it as usual. Terminal input is not sent.
- **Your files.** Writes made by the gate are discarded with the worker. `build` is therefore never routed. A formatter that rewrites files, or a gate whose output files you need, must opt out even when it is labelled `lint` or `test`.
- **Local tools and services.** The command uses the checkout and the worker's own tools. A gate that needs a local database, device or tool must opt out.

Variables that change a result (`GOFLAGS`, `GOWORK`, `GOTOOLCHAIN`, every `CGO_` variable, `NODE_OPTIONS`, `CFLAGS`, `PYTEST_ADDOPTS`, `LD_PRELOAD` and similar) keep the gate here, because the worker would run without them. A normal Nix shell does not: `LD_LIBRARY_PATH`, `PKG_CONFIG_PATH`, `PYTHONPATH`, and `NODE_PATH` are ignored when every entry lies in one of the system places listed above (so not `/usr/local`), both as written and with symlinks resolved. The loader also splits `LD_LIBRARY_PATH` on `;`, so its entries are checked that way too. An empty entry (a leading, trailing or doubled separator) in a non-empty `LD_LIBRARY_PATH` or `PYTHONPATH` means the working directory, so it keeps the gate here; a shell hook that appends `:$LD_LIBRARY_PATH` to nothing leaves one, and `${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}` avoids it. `pkg-config` and Node ignore empty entries, so those do not matter in their variables, and neither does a variable that is empty altogether. `CC`, `CXX` and `PKG_CONFIG` are ignored when they hold the absolute path of an executable that passes the same check as the gate's own tool, or, when `IN_NIX_SHELL` is set, a bare name whose first `PATH` hit does. A shadowed, custom or missing compiler, or one with flags, keeps the gate here. Other variables are not detected.

### Choosing

| Want | Do |
| --- | --- |
| Keep one gate here | `AI_SETUP_CI_WORKERS= local-gate ...`, which turns off routing only and keeps the reservation and record |
| Keep one gate here with a slot of your choice | `--cpus`, `--memory` or `--exclusive` |
| Run any command on a worker, builds included | `worker run -- COMMAND [ARGS...]` from the checkout, where the machine provides it |

A native entrypoint that builds a temporary executable and passes that path to `local-gate` stays here, because the path is outside the checkout. To make it eligible, have it call `local-gate` before it builds anything, with a checkout-relative command that does the work itself and does not call `local-gate` again (for example `./verify --inner fast`).

### Results

| Result | What happens |
| --- | --- |
| `prestart` receipt and status 69, no cancellation seen | the gate runs here once, with its normal reservation and record, and is not dispatched again |
| a signal that arrives while the fallback is being decided | the pending signals are delivered to the helper's handlers and counted first; a counted signal means no fallback and the normal cancelled record. Only then are default dispositions restored, so a later signal ends the helper before the local run starts |
| the scheduler (`ai-setup-ci`) could not be started | the gate runs here once, unless a signal was already seen; then it exits like that signal |
| the scheduler started but could not start the client (removed or changed after the last check) | the scheduler's status, 126 or 127; the gate is not run here, because there is no receipt |
| the client was started but supervising it failed | the client is stopped (TERM, then a group KILL after the grace), the gate exits 70 or like a seen signal, and nothing runs here |
| `prestart` receipt with any other status, or a `cancelled` receipt | never run here; a status of 0 becomes 70, any other status is returned as it is |
| `dispatched` | the client's status is returned: the remote code, `128+N` for a signal, `70` when the result is lost. It is never run again |
| neither | never run again; a status of 0 becomes 70, any other status is returned as it is. A status such as 69 without the `prestart` receipt does not start a local run |
| the gate is cancelled | the signal reaches the client once per signal number and the gate exits `128+N` for the first signal, whatever status the client returns (a client killed by a signal keeps that signal); the record keeps the first signal as `cancel_signal` and the signal that actually ended the gate as `signal`, so a `SIGTERM` followed by a genuine `SIGKILL` of the client is `cancel_signal` 15, `signal` 9 and a `-9` exit; further signals are absorbed until the record is published; the one record is published once and is marked `cancelled` with the first signal when a signal arrives at any point up to the final check made just before the atomic rename, including during a refused start's cleanup; from that check on the record and the exit are one committed outcome, so a later signal never turns a published success into a signal exit; it is never run again |

The sender's record carries the gate's effective exit status: a client that exits 0 without a receipt is recorded, and returned, as 70. When the helper cannot supervise a remote run after it started, any scheduler record the run already completed is published once as a failure (cancelled when a signal arrived), the helper exits 70 and the gate is never replayed here.

The sender keeps one record per gate that ran: step `remote`, no reservation, no arguments, paths, output or host names. The scheduler runs the verified client directly as the step's command, so it alone starts the client and forwards signals to it; the helper adds no process of its own. Each signal number is delivered to the scheduler once, and the scheduler and the client run in their own process group, so a signal sent to the caller's group (or the caller alone) reaches the client once through the helper and not again directly. The scheduler is started with a parent-death `SIGTERM`, so a caller killed outright does not leave the client running, and the client's standard input is `/dev/null`. The scheduler's own `SIGKILL` after its kill grace still ends a client that ignores `SIGTERM`. The helper reads the scheduler's record privately before publishing it and rewrites it in memory (status 0 without a `dispatched` receipt becomes a failure with exit 70, as a cancellation becomes `cancelled`); published records are never edited. Only a genuine fallback (`prestart`, status 69, no signal) leaves no remote record and the local run keeps its own; a `prestart` receipt with any other status keeps the remote record. If the record cannot be saved, one warning is printed and the status is unchanged. Remote output arrives as the client prints it, with the gate's stdout and stderr kept separate; the client's own lines on stderr say why a gate fell back.

## Exit status and cancellation

A gate that runs here is started by `exec`: its arguments, streams, working directory and exit status are untouched. Cancelling a waiting gate (`SIGTERM`, `SIGINT`) starts nothing and frees the place in the queue. When the wait ends the gate exits 75 without having run the command. Nothing retries a gate after `ai-setup-ci` was started, because exit statuses 70 and 75 can also be the command's own.

With a heavy gate outermost, keep its kill grace above the inner 25 s:
`HEAVY_GATE_KILL_GRACE_SECONDS=35 dev_scripts/heavy-gate.sh ~/.agents/skills/prove/scripts/local-gate print-api-v2 test test -- go test ...`.
