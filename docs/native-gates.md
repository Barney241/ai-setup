# Native gates

A repo makes its ordinary gate command schedule itself, so agents run `./verify fast` or `make test` as they always did: no prefix, no flags, no shell function, no PATH shim. Teammates without ai-setup change nothing: no helper, queue, telemetry or dependency is added.

Declare the entrypoints in `.agents/ai-setup.md`:

```
## Native gates

- `./verify fast`, `./verify full`
- `make test`
```

## ./verify (templates/verify/verify)

Set the project-owned constant at the top of the file:

```
GATE_PROJECT = "my-repo"
```

- Local gates run normally by default; scheduling is off unless `AI_SETUP_LOCAL_GATE=on` (exactly that word) is in the environment; unset, empty, `off` or anything else runs plainly even with a trusted helper, and `make` skips the wrapper entirely and keeps its own `SHELL`.
- Empty (the default) or a label that is not 1-64 of letters, digits, `.`, `_`, `-`: plain runs exactly as before.
- With a label, `fast` and `full` take one scheduler slot for the whole run through `~/.agents/skills/prove/scripts/local-gate <label> verify-<mode> test`. The job label is fixed; the label is never taken from the directory name and no check argument reaches the helper.
- `explain`, `-h` and usage errors never schedule.
- The helper is used only when it is a regular file owned by you or root, not group or world writable, executable, with every parent directory owned by you or root and not writable by others (sticky root directories such as `/tmp` are fine). Otherwise the run is plain, silently.
- Plain runs also under `CI`, `GITHUB_ACTIONS`, a parent `ai-setup-ci` run, or an inner run (`AI_SETUP_GATE_ACTIVE`), so a gate never takes a second slot. A repo's `heavy-gate.sh` stays outermost: the helper takes no slot beneath it.
- Streams, `--json` on stdout, exit codes (0, 1, 3, 2, 128+N) and signals are unchanged: a signal is forwarded to the inner run and the status is 128+N. If the scheduler refuses or times out (exit 70 or 75), `verify` prints its normal `insufficient` verdict (exit 3; JSON with one `unrunnable` `scheduler` check) and nothing runs.

## make (templates/make/)

Copy `gate/sh` to `scripts/gate/sh` and `gate.mk` next to the Makefile, then:

```
GATE_PROJECT := my-repo
include gate.mk
$(eval $(call gate_target,test,test))
$(eval $(call gate_target,fmt-check,lint))
```

The recipes stay exactly as they are, compound shell syntax included. Each recipe line runs through the helper as a separate slot, one after the other, with the target name as the job label; add `.ONESHELL:` to the Makefile if one slot per target is wanted. Make's status and semantics are unchanged. Only the named target is scheduled; its prerequisites run plainly. With no `GATE_PROJECT`, no `scripts/gate/sh`, no trusted helper (or one whose interpreter is missing), a Makefile that sets its own `SHELL` before the gates are registered, or under `CI`, nesting or the off switch, the wrapper is not used and make behaves exactly as before. Only GNU make is supported. The helper path is checked along the original path and its symlinks as well as the resolved one, and the resolved path is what runs. Set `SHELL` before the `gate_target` lines; a `SHELL` set after them, or a target-specific one, is not detected and the gated recipe then runs under `/bin/sh`. Every symlink hop of the helper path is checked, not only the final location. The wrapper passes its labels in `AI_SETUP_GATE_*` variables, so prerequisites and recipes keep any `GATE_*` variables of their own. Labels start with a letter or digit; an older helper that warns on unknown arguments may print that warning.
