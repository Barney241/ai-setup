---
name: projects
description: Use when setting up a project on another host, drafting or editing a project manifest, carrying local gitignored files between hosts, or checking which projects are dirty, unpushed or missing.
---

# Projects across hosts

`ai-setup project` brings the same projects up on every host. Manifests and
overlays live in the private projects repo (`AI_SETUP_PROJECTS_DIR`); the schema
is in `docs/projects/README.md` of the ai-setup checkout (`ai-setup path`).

## Draft a manifest

1. `ai-setup project scan` (dry run) and read the line for the repo.
2. `ai-setup project scan --write` drafts only files that do not exist yet.
3. Review the draft: trim `overlay` to files that are really needed elsewhere,
   move anything that is data into `data`, set `tier` and `hosts`.
4. Commit in the private clone with the file staged by name.

## Bring a project up

`ai-setup project up <name>` (or `--all` for every active project on this host).
It is safe to re-run. It clones, inits submodules and LFS, applies the overlay,
lists missing secret names, runs `setup`, then prints the T3 hint: call
`t3_project_create` with the printed path yourself. Nix warm-up (`direnv exec`)
must run outside the Claude sandbox. Add `--data --from <host>` only when the
user asks for the data dirs.

A project whose keys live in agent-vault has a `[vault]` table with its
`namespace` and repo `refs` file. `up` asks `agent-vault agent status` which of
those refs the vault lists and stops reporting them as missing. A missing key
that the refs file maps is one the user still has to add in the vault UI; never
ask for its value or put it in a file.

Token files under `~/.config/agent-vault` stay hidden from agents. A sandboxed
session reaches the vault through the host's agent-vault broker
(`AGENT_VAULT_BROKER`), which serves the namespace of the directory the session
was launched in. `up` (or `ai-setup project broker <name>|--all`) maps the
checkout to its namespace in `~/.config/agent-vault/broker.toml`; agents cannot
write that file, so in a sandboxed session tell the user to run the printed
command. If the broker refuses a session, stop and say so; never look for
another route to the vault or its tokens.

`ai-setup project broker <name> --check` is read-only and works from any
agent session: it asks the broker (`agent-vault agent broker --self-test
--expect-namespace=<namespace>`, 50 s cap) to prove it serves that project's
namespace and passes only on `OK broker <AGENT_VAULT_BROKER> namespace
<namespace>` followed by `(directly)` or `(through the outer proxy
HOST:PORT)`. Anything else exits 2 with the broker's output withheld; report
that as-is and never rerun agent-vault to see the raw output. It takes one
named project with a `[vault]` table, refuses `--all`, and writes nothing.
Mapping a single named project from a Claude session runs the same check as
a warning only; `--all` never runs it.

`up` also runs `host-config/<name>/install.sh` from the private repo. It
writes `~/.config/<name>`, which agents cannot write, so in a sandboxed
session it warns; tell the user to run the printed command themselves.
A `claude-deny-write` list next to it makes `up` deny agents writes to those
repo paths in the checkout and all its worktrees; never remove those rules.

## Capture local changes

`ai-setup project capture <name>` shows which overlay files differ from the
private repo. Copy with `--yes`; push only with `--push`. A `REFUSED` line is a
secret by name or content: leave it out and tell the user, never work around it.

## Check status

`ai-setup project status` reports dirty files, unpushed commits, stale
worktrees, missing checkouts, overlay drift and unmanaged repos on this host.
`--fleet` asks every `fleet.toml` host over SSH in parallel; unreachable hosts
are reported, not fatal.

## Move work to another host

1. `ai-setup project capture <name>` to see overlay drift (park captures too).
2. `ai-setup project park <name> -m "<why>"` pushes all uncommitted work,
   untracked files included, to `origin wip/<host>/<branch>`. The checkout,
   index and branch are not touched. A `REFUSED` line stops the park: secret
   files and key-shaped strings, in the worktree or in unpushed commits,
   never reach origin. Fix the file or rewrite those commits; never bypass.
   Park refuses an origin not confirmed PRIVATE; pass `--public-ok` only when
   the user says so.
3. On the other host: `ai-setup project up <name> --resume [--from <host>]`.
   It applies the newest wip as uncommitted changes on the same branch, then
   the overlay. It refuses a dirty tree or overwriting differing ignored
   files; `--force` only when the user says so.
   Add `--drop` to delete the wip ref once resumed.

`--host <h>` runs `up`, `resume`, `status` or `park` on that host over SSH; ask
the user before running `up` or `resume` on a host they did not name.

## Adopt a repo with no origin

`ai-setup project adopt <path>` is a dry run. `--yes` creates a PRIVATE GitHub
repo under the user's account, pushes it and writes the manifest; `--archive
--yes` only writes a `tier = "archive"` manifest. Run `--yes` only when the user
asked for that repo. Never make a repo public.

## Rules

- Never copy, print or commit secret values. Manifests hold env var names only.
- Repo-specific stack steps (migrations, seeds, ports) stay in that repo's
  `AGENTS.md`, not in the manifest.

## Stacks

`ai-setup stack use` / `ai-setup stack done` is the only way to start or stop a
shared stack. Never `tilt down`, `docker stop` or `docker compose down` a stack
you did not start.
