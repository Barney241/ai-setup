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

Off by default, and nothing in this repo knows a host or a private project. A machine with its own worker setup can let ai-setup's own two test gates and the gates it lists run elsewhere. All of this must hold:

- `AI_SETUP_LOCAL_GATE=on` and `AI_SETUP_CI_WORKERS` is not empty;
- `/run/current-system/sw/bin/ci-worker-run` exists, is executable and passes the same trust check as `ai-setup-ci`;
- the phase is `test`, `lint` or `build` and matches the entry;
- the invocation matches exactly one built-in or configured entry (below), and the checkout root is found from the working directory;
- no `CI`, parent run, heavy gate, scheduling flag, `AI_SETUP_LOCAL_GATE_SCHEDULE=off`, `AI_SETUP_LOCAL_GATE_CPUS` or `AI_SETUP_LOCAL_GATE_MEMORY`.

Anything else runs here as before, silently. A command typed without `local-gate` is never routed, and the config files are not read unless routing is enabled.

Built in: project `ai-setup`, command exactly `python3 -I -m unittest discover -s tests -p test_ci.py` or the same with `test_ci_admission.py`, in an ai-setup checkout where every file the gate sends is a regular file, not a symlink.

Configured, single entry (kept as is): `/etc/ai-setup/ci-gate.json` with `project`, `gate`, `argv`, matched for phase `test` with `GOWORK=off`.

Configured, list: `/etc/ai-setup/ci-gates.json` is a JSON list of entries:

```json
[{ "project": "example", "job": "lint", "phase": "lint", "gate": "example-lint-alpha",
   "argv": ["golangci-lint", "run", "./..."], "cwd": "services/alpha", "env": { "GOWORK": "off" } }]
```

- Root-owned, not group or world writable on any path hop (a sticky world-writable ancestor such as `/tmp` is tolerated), and the directory that holds the manifest as it is named must not be group or world writable at all, sticky or not, so a symlink to a trusted store file cannot be swapped from a writable directory. A symlinked layout is walked hop by hop (relative, absolute and `..` targets, at most 40 hops, anything missing or looping fails closed): every link must be owned by root or the caller and every directory entered along the way, including those reached only through a link target, must be owned by a trusted user and not group or world writable (sticky is tolerated), and the resolved target is checked as well. The same walk applies to the stage wrappers. At most 32768 bytes and 32 entries. One invalid entry, a duplicate key, a duplicate gate id or two entries with the same project, job, phase, cwd and argv disables the whole file, silently.
- Every key is required. `gate` is a fixed id for exactly that command, so include the service in it when the command differs per service. `argv` is the literal full array (at most 64 items), compared item for item and never executed or parsed by a shell. There are no wildcards.
- `cwd` is `""` for the repository root, otherwise a relative path of plain components (no `.`, `..`, empty parts, leading or trailing slash, backslash). The root is the process's real working directory with exactly that suffix removed; it must hold `.git`, and no directory from the root down to the working directory may hold its own `.git` (nested checkout).
- `env` lists variables that must have exactly that value, or `null` for must be unset. Any other variable that changes a tool's result (`GOFLAGS`, `GOTOOLCHAIN`, every `CGO_` variable, `GOPROXY`, `NODE_OPTIONS`, every `LD_` variable and similar) keeps the gate here unless the entry lists it.
- Each `env` map holds at most 16 names and every value at most 512 characters (Python `len`, not bytes), with one exception: the exact value of `PKG_CONFIG_PATH` or `PYTHONPATH` may be up to 2048 characters, for a Nix path variable with several store entries. Values are matched exactly, never by pattern. A longer value, more names or a malformed map disables the whole file. `PKG_CONFIG` and every `PKG_CONFIG_*` variable are result-altering like `LD_` and `CGO_`, so the entry must list them to route.
- `env_alt` is optional on a list entry (the other keys stay required): a second complete `env` map for a machine whose toolchain environment differs (for example `CC`, `CXX` and `LD_LIBRARY_PATH` pointing at another compiler set). It is validated exactly like `env`, must also list every name `env` lists, and a malformed one disables the whole file. An invocation matches when its environment satisfies `env` as a whole or `env_alt` as a whole, each with the same guard that any result-altering variable it does not list keeps the gate here. Every name either map lists is decided by one profile as a whole: a name the chosen profile omits must be unset, an empty string counts as set, so a value that only the other profile lists never blends in. The two maps are never merged: a value from one map next to a value from the other matches neither. Entries without `env_alt` behave as before, and the same match applies to the stage inner gates. Every other bypass (off, schedule off, `CI`, explicit slots, heavy parent) is unchanged.
- When the helper cannot supervise a remote run after it started, any scheduler record the run already completed is published once as a failure (cancelled when a signal arrived), the helper exits 70 and the gate is never replayed here. The one `TERM` that stops the client is shared with signal forwarding, so a forwarded signal and a cleanup never deliver two.
- If more than one source matches one invocation with different ids, nothing is routed, and no stage wrapper is injected for that outer gate or used by an inner call either: an ambiguous match is a conflict, not an absence.
- A wrapper that starts from a temporary executable never matches: the argv holds its path, and no tail matching is done.

The helper calls `ci-worker-run --root ROOT --gate ID --status-file PATH` and nothing else: no command or arguments reach the client. The client maps the id to a fixed worker action, picks the worker, sends the gate's files (including uncommitted changes) and writes one line to the status file: `dispatched` before the first request byte, or `prestart` when nothing ran.

| Result | What happens |
| --- | --- |
| `prestart` receipt and status 69, no cancellation seen | the gate runs here once, with its normal reservation and record; after a fallback nothing is injected or dispatched again |
| a signal that arrives while the fallback is being decided | the pending signals are delivered to the helper's handlers and counted first; a counted signal means no fallback and the normal cancelled record. Only then are default dispositions restored, so a later signal ends the helper before the local run starts |
| the client could not be started | the gate runs here once, unless a signal was already seen; then it exits like that signal |
| the client was started but supervising it failed | the client is stopped (TERM, then a group KILL after the grace), the gate exits 70 or like a seen signal, and nothing runs here |
| `prestart` receipt with any other status, or a `cancelled` receipt | never run here; a status of 0 becomes 70, any other status is returned as it is |
| `dispatched` | the client's status is returned: the remote code, `128+N` for a signal, `70` when the result is lost. It is never run again |
| neither | never run again; a status of 0 becomes 70, any other status is returned as it is. A status such as 69 without the `prestart` receipt does not start a local run |
| the gate is cancelled | the signal reaches the client once per signal number and the gate exits `128+N` for the first signal, whatever status the client returns (a client killed by a signal keeps that signal); the record keeps the first signal as `cancel_signal` and the signal that actually ended the gate as `signal`, so a `SIGTERM` followed by a genuine `SIGKILL` of the client is `cancel_signal` 15, `signal` 9 and a `-9` exit; further signals are absorbed until the record is published; the one record is published once and is marked `cancelled` with the first signal when a signal arrives at any point up to the final check made just before the atomic rename, including during a refused start's cleanup; from that check on the record and the exit are one committed outcome, so a later signal never turns a published success into a signal exit; it is never run again |

When several entries share labels and argv but differ in `cwd`, the one whose `cwd` matches the working directory is used; two matches, or none, keep the gate local. The sender's record carries the gate's effective exit status: a client that exits 0 without a receipt is recorded, and returned, as 70.

The sender keeps one record per gate that ran: step `remote`, no reservation, no arguments, paths, output or host names. The scheduler runs the verified client directly as the step's command, so it alone starts the client and forwards signals to it; the helper adds no process of its own. Each signal number is delivered to the scheduler once, and the scheduler and the client run in their own process group, so a signal sent to the caller's group (or the caller alone) reaches the client once through the helper and not again directly. The scheduler is started with a parent-death `SIGTERM`, so a caller killed outright does not leave the client running, and the client's standard input is `/dev/null`. The scheduler's own `SIGKILL` after its kill grace still ends a client that ignores `SIGTERM`. The helper reads the scheduler's record privately before publishing it and rewrites it in memory (status 0 without a `dispatched` receipt becomes a failure with exit 70, as a cancellation becomes `cancelled`); published records are never edited. Only a genuine fallback (`prestart`, status 69, no signal) leaves no remote record and the local run keeps its own; a `prestart` receipt with any other status keeps the remote record. If the record cannot be saved, one warning is printed and the status is unchanged. Remote output arrives as the client prints it, so the gate's own stderr is merged into stdout; the client's own lines say why a gate fell back.

### Stage mode

A gate that starts its tools from a temporary executable cannot be listed by argv. `/etc/ai-setup/ci-stages.json` (root-owned, at most 16 KiB and 32 entries) instead names the tool to hand off from inside an opted-in outer gate: a list of `{project, job, phase, cwd, tool}`, where job, phase and cwd are the outer gate's own values and `cwd` is relative to the checkout root (`""` for the root). One outer gate may list several distinct tools, all with the same `cwd`; a repeated tool or a different `cwd` for the same project, job and phase discards the whole file.

- The outer `local-gate` puts `/etc/ai-setup/ci-stage-bin/<tool>` first on the PATH of its child, plus `AI_SETUP_CI_STAGE_HELPER`, `AI_SETUP_CI_STAGE_ROOT` and `AI_SETUP_CI_STAGE_BINDING` (`PROJECT JOB PHASE TOOL...` of the outer gate: the injected tools, sorted, no repeats), only when routing is on, exactly one `ci-gates.json` entry matches from a verified checkout (one or more `ci-stages.json` entries may match the outer gate, all sharing its `cwd`), the sibling `local-gate-stage`, the wrapper and the client are trusted, the sibling answers `local-gate-stage --capability` with `stage-v1` (the sibling is a shell script that starts `local-gate --stage` with the interpreter the outer `local-gate` passes in `AI_SETUP_CI_STAGE_PYTHON`, so no `python3` is needed on PATH; without that interpreter it just runs the real tool) (a missing or older sibling, or an older `local-gate` behind it, never injects), and the real tool is already on the PATH. Each outer gate gets the wrapper directories of its own listed tools that are installed and trusted, as one sorted PATH prefix; other tools and other gates get nothing.
- The wrapper removes every scoped wrapper directory (its own and its peers') from PATH, keeping all other entries as they were, and runs `local-gate-stage PROJECT JOB PHASE -- tool args`, or the real tool when stage mode does not apply.
- The wrapper's labels are the inner step's own and need not equal the outer ones: an outer `verify-fast`/`test` entry can hand off an inner `lint-only`/`lint` gate. `local-gate-stage` needs a valid parent pair, the same canonical root, a binding that is sorted and repeat-free, names the tool being run, and whose every tool is listed in `ci-stages.json` for that outer gate, and a full match of the inner labels in `ci-gates.json` including cwd and env.
- Go variables that only choose cache or scratch locations or tune the runtime (`GOCACHE`, `GOMODCACHE`, `GOPATH`, `GOBIN`, `GOTMPDIR`, `GOMAXPROCS`, `GOGC`, `GOMEMLIMIT`) never block. Variables that can change the outcome (`GOFLAGS`, `GOTOOLCHAIN`, `GOENV`, `GOVCS`, `GOAUTH`, `GOPROXY`, `GOWORK`, `GOROOT`, `GODEBUG`, `GOEXPERIMENT`, `GOLANGCI*`, and similar) keep the gate local unless the `ci-gates.json` entry lists the exact value, or `null` for unset. Anything else runs the real tool unchanged.
- `CI` or `GITHUB_ACTIONS` (even empty), a non-`on` opt-in, a scheduling override or `AI_SETUP_LOCAL_GATE_SCHEDULE=off` set inside the outer gate keep the tool local, as they do for the outer gate.
- The stage helper names its process `ai-setup-ci:run`, the name the scheduler already treats as a nested wrapper, so the outer gate's scheduler signals the helper only and never the client under it; the helper relays each signal number once and the client runs in its own process group with the same parent-death `SIGTERM`. A signal sent only to the helper after that point is relayed by it; the client no longer receives terminal or group signals directly. Because no scheduler sits between the helper and the client, the helper bounds cancellation itself: once it has received a signal, a client still running after `AI_SETUP_CI_GRACE_SECONDS` (default 25) has its process group killed with `SIGKILL` and is reaped, and the helper then ends with that status. A run that has received no signal has no deadline. The child clears the relayed handler and unblocks `SIGTERM` before arming the parent-death signal, so a parent that dies during the spawn still stops it. The client's own process group is made in that child-only step (`os.setpgid`, not the Python 3.11 `process_group` argument), so older trusted interpreters work. A helper killed with `SIGKILL` alone cannot escalate: the client receives the parent-death `SIGTERM` once and must exit on it, as the worker client does; if the outer gate's scheduler is cancelled while the helper is stuck, its `SIGKILL` after the grace covers the helper and the client. A `prestart` refusal is only run locally when no signal arrived up to the moment the helper commits to the fallback; later signals are delivered, not lost, and the caller's signal mask is restored.
- The wrapper directory, `/etc/ai-setup/ci-stage-bin` and the directory holding `ci-stages.json` must not be group or world writable, sticky or not.
- It takes no second reservation and writes no record. Receipts follow the table above: `prestart` runs the real tool here, `dispatched` returns the client's status, and a signal reaches the client. A status without a receipt never starts the tool.
- An install without `local-gate-stage` never stages: the tool runs plainly.

## Exit status and cancellation

A gate that runs here is started by `exec`: its arguments, streams, working directory and exit status are untouched. Cancelling a waiting gate (`SIGTERM`, `SIGINT`) starts nothing and frees the place in the queue. When the wait ends the gate exits 75 without having run the command. Nothing retries a gate after `ai-setup-ci` was started, because exit statuses 70 and 75 can also be the command's own.

With a heavy gate outermost, keep its kill grace above the inner 25 s:
`HEAVY_GATE_KILL_GRACE_SECONDS=35 dev_scripts/heavy-gate.sh ~/.agents/skills/prove/scripts/local-gate print-api-v2 test test -- go test ...`.
