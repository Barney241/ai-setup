# `./verify`: one runner, one evidence file

Every repo that adopts this owns an executable `./verify` at its root. It works
with nothing else installed. `ai-setup verify …` only finds the current repo's
`./verify` and `exec`s it from the caller's directory, so relative paths mean
the same as standalone; it adds no checks and no
logic. Exit 3 if the repo has none.

## CLI

```
./verify [fast|full] [--json] [--base REF] [--evidence DIR]
./verify explain [fast|full] [--json] [--base REF] [--evidence DIR]
```

| Mode | Runs | Best verdict |
|---|---|---|
| `full` | every check, whatever the diff, even with no diff or no base | `PASS` |
| `fast` (default) | checks mapped from the changed paths | `PARTIAL`, or `NOOP` |
| `explain` | nothing: prints selection, reasons and current input digest | n/a |

- `fast` selects from the merge base with `--base` (else `origin/HEAD`,
  `origin/main`, `main`) plus staged, unstaged, renamed (both sides), deleted
  and untracked paths. A path no rule maps widens to every check. A base that
  cannot be resolved (shallow clone, missing ref) also widens to every check.
  Only a table row with an empty check list is an intentional `NOOP`.
- `explain` reads git and the rule table only: no tool probes, no evidence
  written, no repo config or `.agents/` file executed, no index writes.
- `--json` prints the evidence document on stdout; progress goes to stderr.
- `--evidence DIR` must be a private (0700, owned by you, not a symlink)
  directory; default is a fresh per-run directory under
  `$TMPDIR/ai-setup-verify-<uid>/<repo>-<hash of checkout path>/`. Logs stay in
  `DIR/logs/` and are never part of the JSON.

## Exit codes and verdicts

| Verdict | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | `full`: every required check ran and passed on unchanged inputs |
| `PARTIAL` | 0 | `fast`: the selected checks passed; not a full pass |
| `NOOP` | 0 | `fast`: nothing maps to a check; says why |
| `FAIL` | 1 | a check ran and failed (wins over `INSUFFICIENT_DATA`) |
| `INSUFFICIENT_DATA` | 3 | missing tool, zero tests executed, unlisted skip, infrastructure down, inputs changed during the run, or interrupted |
| (usage) | 2 | bad arguments |
| (interrupted) | 130 | SIGINT/SIGTERM: child process groups killed first |

Only `full` + `PASS` proves the repo is green. `PARTIAL`, `NOOP`, `FAIL` and
`INSUFFICIENT_DATA` are never green.

## Evidence (`DIR/verify.json`, schema 1)

Written atomically (temp file, fsync, rename) after any stale `verify.json` in
`DIR` was removed at start, so an interrupted run never leaves an old success.

```json
{
  "schema": 1, "repo": "<name only>", "command": ["verify", "full"],
  "mode": "full", "scope": "full|selected|none",
  "verdict": "PASS|PARTIAL|NOOP|FAIL|INSUFFICIENT_DATA", "reasons": [],
  "base": {"ref": "origin/main", "sha": "<merge base>|null", "status": "ok|unavailable"},
  "head": "<sha>",
  "inputs": {"before": "<sha256>", "after": "<sha256>", "changed": 0},
  "toolchain": {"python": "3.x", "git": "git version …", "nix": "…|null"},
  "checks": [{"id": "unittest", "required": true, "reason": "…", "command": "…",
              "status": "pass|fail|insufficient|not_run", "exit": 0, "duration_ms": 0,
              "tests": {"run": 0, "skipped": 0},
              "skips": [{"reason": "…", "count": 1, "allowed": true}],
              "notes": [], "log": "logs/unittest.log"}],
  "timing": {"discovery_ms": 0, "total_ms": 0}
}
```

`inputs` is a digest of `HEAD` plus every changed path: git's own status record
(index state) and, from `lstat`, type, permission bits and content hash. Symlinks
hash their target string and are never followed; missing paths (deletions) and
mode changes count. `before` and `after` are taken around the checks; unequal
means `INSUFFICIENT_DATA`. A checker confirms evidence is current by comparing
`head` and `inputs.after` with `./verify explain --json` (`head`, `inputs.digest`),
then produces its own evidence with its own `--evidence` directory.

Absolute paths, user names and log text never appear in the JSON. `base.ref`
is `null` when the base cannot be resolved (a `--base` value is never echoed),
and a skip reason not in `ALLOWED_SKIPS` is recorded as `unlisted`. `tests`,
`exit` and `duration_ms` are `null` when a check has no test summary or never
ran. A native runner must emit them as nullable. `explain --json` prints
`{scope, base, inputs: {head, digest, changed, paths}, selected, noop_reason,
discovery_ms}`. `command` carries no flags or paths.

Discovery runs git with `core.fsmonitor`, `core.hooksPath` and every
`filter.*` clean/smudge/process driver neutralised. An `--evidence` directory
inside the checkout is left out of the digest; pass the same `--evidence` to
`explain` so it is left out there too (it is only read, never created). It must be empty or hold only
earlier verify evidence, and a held `.verify.lock` makes a second run exit 3.
Infrastructure-outage text turns a failure into `INSUFFICIENT_DATA` only for
the `nix-flake` check. When `refs/remotes/origin/HEAD` exists it is the only
default base candidate. Limits: git does not report `assume-unchanged` files or
permission-bit changes other than the owner execute bit, so neither enters the digest.

## Skips

A skipped test is expected only when its exact reason is a key of
`ALLOWED_SKIPS` in `verify`, with the reason it is legitimate. Any other skip
is `INSUFFICIENT_DATA`. There is no wildcard. A change that adds an optional
fixture (a ClickHouse container, a probe that needs a host) adds its one named
`skipUnless` reason and one row in the same PR.

## For a native runner (Print and other repos)

A repo's own `./verify` may be anything executable (Go, shell) as long as it
honours the CLI above, the exit codes, and emits `schema: 1` evidence. `checks`
are opaque ids with a `command` string; the selection table is the repo's own.
The Python `verify` here is the reference and lives in this repo only.
