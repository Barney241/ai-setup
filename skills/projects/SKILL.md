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

## Capture local changes

`ai-setup project capture <name>` shows which overlay files differ from the
private repo. Copy with `--yes`; push only with `--push`. A `REFUSED` line is a
secret by name or content: leave it out and tell the user, never work around it.

## Check status

`ai-setup project status` reports dirty files, unpushed commits, stale
worktrees, missing checkouts, overlay drift and unmanaged repos on this host.
`--fleet` is not available yet.

## Rules

- Never copy, print or commit secret values. Manifests hold env var names only.
- Repo-specific stack steps (migrations, seeds, ports) stay in that repo's
  `AGENTS.md`, not in the manifest.

## Stacks

`ai-setup stack use` / `ai-setup stack done` is the only way to start or stop a
shared stack. Never `tilt down`, `docker stop` or `docker compose down` a stack
you did not start.
