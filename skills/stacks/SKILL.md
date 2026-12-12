---
name: stacks
description: Use when you need a project's dev stack or a shared service (database, vector store, model server, Tilt) running, or are about to stop one.
---

# Shared dev stacks

A dev stack may be in use by other sessions, and a service such as a model
server by other projects. `ai-setup stack` starts each one as a `systemd
--user` unit, so it outlives the session that started it, and keeps leases
so nobody stops what someone else still uses. It wraps the repo's own tool;
it does not replace it.

All `ai-setup stack` commands talk to the systemd user manager: run them
with the sandbox bypassed.

## Do

1. `ai-setup stack ls` first: what exists, what runs, who holds it.
2. `ai-setup stack use <name>` before you rely on it. It starts the stack and
   the services it `uses` if needed, waits until `ready`, and leases all of
   them to your session. Calling it again refreshes your lease. If `use`
   says the lease has no process (no `CLAUDE_PID` and no agent process above
   your shell), it expires 15 minutes after your last `use` or `ls`; re-run
   `use` every ~10 minutes while you rely on the stack.
3. `ai-setup stack done <name>` when you no longer need it. It only releases
   your lease. The reaper stops the stack later, once nobody holds it, no
   running stack uses it and its `idle_stop` has passed.
4. `ai-setup stack logs <name> [-f]` for its output.

When your session ends, the plugin's SessionEnd hook releases your leases.
The reaper also drops leases whose session process is gone.

## Never

- `tilt down`, `docker stop`, `docker compose down`, a repo's `stack rm`, or
  killing the processes of a stack you did not start in this session. They
  bypass the leases and break other sessions.
- `ai-setup stack down --force` unless the user asked for it. Plain `down`
  refuses while other holders exist and prints them; tell the user instead.
- Starting the repo's stack by hand in the background when it has a manifest:
  it dies with your session and nobody else can see or reuse it.

If `use` fails because a port is taken, something outside `ai-setup stack`
runs there (often the user's own terminal). Report it; don't kill it.

## Manifests

Manifests live in the private projects repo,
`${AI_SETUP_PROJECTS_DIR:-~/.local/state/ai-setup/projects}`:
`projects/<name>.toml` for a project, `services/<name>.toml` for a service
several projects share. A name is either a project or a service, never both.

```toml
name = "example-app"
path = "~/Projects/example-app"

[stack]
up = "tilt up --port 10399 --stream"
down = ""
ready = "http://localhost:10399"
uses = ["example-vectordb"]
ports = [10399]
idle_stop = "2h"
ready_timeout = 300
env = { EXAMPLE_MODE = "dev" }
```

```toml
name = "example-vectordb"
path = "~/Projects/example-app"

[stack]
up = "docker compose -f docker-compose.infra.yml up vectordb"
down = "docker compose -f docker-compose.infra.yml stop vectordb"
ready = "localhost:6399"
ports = [6399]
idle_stop = "never"
```

| Key | Meaning |
|---|---|
| `up` | Command that runs the stack. Prefer one that stays in the foreground. One that detaches (`compose up -d`) needs `ready`, since nothing is left to watch once it exits. Runs in `path` through `direnv exec` when `path` has an `.envrc`. |
| `down` | Optional. Runs before the unit is stopped, for what lives outside its processes (containers). Stopping the unit already kills every process `up` started. |
| `ready` | `http(s)://…` (any status below 500), `host:port` or `tcp://host:port`, or a shell command that exits 0. Without it, the stack is ready while `up` is still running. |
| `ready_timeout` | Seconds `up`/`use` wait for `ready` (default 180). |
| `uses` | Service names started first and leased with this stack. |
| `ports` | Checked before start; a taken port aborts with who holds it. |
| `idle_stop` | `90s`, `30m`, `2h` (default), `1d`, or `never`. |
| `env` | Non-secret environment for the unit. Secrets belong in the repo's `.envrc`. |

A service file may put these keys at the top level instead of under `[stack]`.

## State

Leases and timestamps: `${XDG_STATE_HOME:-~/.local/state}/ai-setup/stacks/state.json`,
guarded by file locks. A lease belongs to a holder: `--holder`, else the
Claude, Codex or T3 session id from the environment. It records the session's
process id; the reaper drops it when that process is gone. A lease without a
process id expires 15 minutes after its holder's last `use` or `ls`. The reaper
(`ai-setup-stack-reaper.timer`, every 5 minutes) comes from the Home Manager
module or `ai-setup stack install-reaper`.
