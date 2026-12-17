# Project manifests

`ai-setup project` brings the same projects up on every host. ai-setup ships
the tool and this schema; the real manifests live in a private repo cloned to
`${AI_SETUP_PROJECTS_DIR:-~/.local/state/ai-setup/projects}`. Nothing here
names a real host, repo or org; see [`examples/`](examples).

```
<private clone>/
  fleet.toml               hosts and the orgs you own
  projects/<name>.toml     one manifest per project
  overlays/<name>/<path>   gitignored local files to carry, by relative path
  host-config/<name>/       per-user files outside the checkout; `up` runs its install.sh
  services/<name>.toml     shared stacks (owned by `ai-setup stack`)
```

| Variable | Default | Meaning |
|---|---|---|
| `AI_SETUP_PROJECTS_DIR` | `~/.local/state/ai-setup/projects` | the private clone |
| `AI_SETUP_PROJECTS_ROOT` | `~/Projects` | where `path` resolves; point it at a scratch dir to rehearse |
| `AI_SETUP_HOST` | short hostname | which fleet host this is |

## `fleet.toml`

| Key | Type | Meaning |
|---|---|---|
| `owners` | list | git owners/orgs that are yours; any other origin drafts as `upstream` |
| `[[hosts]] name` | string | host name, matched against a manifest's `hosts` |
| `[[hosts]] os` | string | `linux` or `macos`; also matched against `hosts` |
| `[[hosts]] ssh` | string | SSH target (defaults to `name`) |
| `[[hosts]] projects` | string | projects root on that host, relative to its home (default `Projects`) |

## `projects/<name>.toml`

Unknown keys are an error, except inside `[stack]`, which is passed through.

| Key | Type | Meaning |
|---|---|---|
| `name` | string | must equal the file name |
| `repo` | string | clone URL; `git@host:org/repo` is cloned over HTTPS. Empty only for `stranded` |
| `path` | string | checkout path, relative to the projects root |
| `branch` | string | branch to clone |
| `tier` | `active` \| `on-demand` \| `archive` | `up --all` takes `active`; `on-demand` needs a name; `archive` is never brought up |
| `hosts` | list | host names or OS tags it runs on; omit for every host |
| `archetype` | string | see below; drives what `scan` drafts |
| `submodules` | bool | `git submodule update --init --recursive` |
| `lfs` | bool | `git lfs pull` (warns when git-lfs is missing) |
| `overlay` | list | globs of gitignored local files to carry through `overlays/<name>/` |
| `data` | list | data dirs pulled only with `up --data --from <host>`, never automatically |
| `setup` | list | shell commands run in the checkout; skipped while setup and HEAD are unchanged |
| `secrets` | list | env var **names** the project needs; values are never stored or copied |
| `t3` | bool | print the T3 registration hint |
| `[stack]` | table | shared stack settings, owned by `ai-setup stack` |
| `[vault]` | table | `namespace`: the project's vault namespace (default the manifest name); `refs`: repo file of `NAME=vault://...` lines; `token`: agent token file (default `~/.config/agent-vault/<namespace>.token`). Needs `namespace`, `refs` or both. `up` counts a name as present when `agent-vault agent status` lists its ref (through the broker when no token is readable), and maps the checkout to the namespace in `~/.config/agent-vault/broker.toml` (`ai-setup project broker` redoes just that; `ai-setup project broker <name> --check` asks the broker, read-only, to prove it serves that namespace) |

## Archetypes

| Archetype | Detected by |
|---|---|
| `nix-direnv` | `flake.nix`/`devenv.nix`/`shell.nix` and `.envrc` with `use flake` |
| `node` | `package.json` without Nix (often a private `.npmrc`) |
| `mobile` | Xcode project, `pubspec.yaml`, or Gradle without a web/Go side; Xcode ones get the macOS hosts |
| `infra` | Terraform, Kustomize, Helm, or an infra/gitops name, with no app code |
| `compose` | Compose, `composer.json`, or a `pb_data` dir |
| `host-bound` | a path that names a fleet host; pinned to it |
| `stranded` | no `origin` remote; push it before it can move |
| `upstream` | origin owner not in `owners`; drafted as `archive` |
| `plain` | anything else |

## Moving work between hosts

| Command | Does |
|---|---|
| `park <name> [-m <note>] [--public-ok]` | commits tracked edits, deletions and untracked non-ignored files with a temporary index (checkout, index and branch untouched), pushes it to `origin wip/<host>/<branch>` (an earlier park of that ref stays as its second parent, so nothing is overwritten), then captures the overlay and pushes the private repo |
| `resume <name> [--from <host>] [--force] [--drop]` | fetches `wip/*`, takes the newest (or the newest from `--from`), checks out its branch (created, or fast-forwarded to the parked base), writes the wip as uncommitted changes, applies the overlay; refuses a dirty tree, and untracked or ignored files the wip would overwrite with different content, without `--force`; never writes or deletes through a symlink; ignores `wip/*` branches whose commit park did not make; refuses a branch that is not behind the parked base |
| `up <name> --resume` | `up`, resuming right after checkout and before setup (`--from` is also the `--data` host) |
| `--host <h>` | runs `up`/`resume`/`status`/`park` as `ai-setup project ...` on that host over `ssh -o BatchMode=yes <ssh target>` |
| `status --fleet [--timeout s]` | `status` on every host in parallel, one table; unreachable hosts and hosts without ai-setup are rows, not errors |
| `adopt <path> [--name n] [--archive] [--yes]` | for a repo with no `origin`: dry run by default; `--yes` runs `gh repo create <n> --private --source <path> --push` without `GH_TOKEN`/`GITHUB_TOKEN`, checks the repo reports `PRIVATE`, and writes or updates the manifest; `--archive` only writes a `tier = "archive"` manifest |

## Safety

- `scan` reads `.env*` files only to collect key names; values are discarded
  as they are parsed and never printed.
- `capture` refuses any file whose path has a part named `.env*`, `*.pem`,
  `*.key`, `id_*`, `*credentials*`, `*secret*`, `*token*`, `*.p12`, `*.pfx`,
  `*.keystore`, `.netrc`, `*.tfvars`, `.ssh`, `.aws`, `.gnupg`, `.kube` or
  `.docker`; files reached through a symlink; binary files or files over
  1 MiB; and any file whose content holds a key-shaped string (`sk-`, `ghp_`,
  `github_pat_`, `glpat-`, `AKIA`, `xox?-`, `npm_`, `AIza`, `-----BEGIN`), a
  `password:`/`token=`-style assignment with a literal value, a URL with
  `user:pass@`, or a high-entropy token. It also stops when the private
  overlay folder has uncommitted changes.
- `up` never writes an overlay file through a symlink.
- `up` runs `host-config/<name>/install.sh`, when present, on every run; it
  installs into `~/.config/<name>` and a failure is a warning. `ai-setup sync`
  adds a sandbox `denyWrite` for `~/.config/<name>` per host-config folder, so
  agents cannot change those hooks; run the install from your own shell.
- `up`, `guard <name>|--all` and `ai-setup sync` read
  `host-config/<name>/claude-deny-write` (one repo-relative path per line,
  optional trailing `/**`) and merge `Edit(/<path>)` deny rules and sandbox
  `denyWrite` `./<path>` entries into the main checkout's
  `.claude/settings.local.json`, keeping existing entries. Claude Code reads
  that file for sessions in every worktree too and anchors the paths at the
  session's worktree, so new worktrees are covered with no hook. The file
  itself is denied as well. It is never written when tracked or reached
  through a symlink, and is added to `.git/info/exclude` when not ignored.
  The file is part of a project's overlay, so `capture` stores the rules.
- `up` never overwrites a local file that differs from the overlay; it reports
  the drift instead.
- `park` refuses, before anything is pushed, untracked, changed or
  not-yet-pushed committed files named like `.env`, `.env.*`, `*.env`,
  `.envrc` (examples allowed), `*.pem`, `*.key`, `id_rsa*`,
  `*.p12`, `*.pfx`, `*.keystore`, `*.jks`, `.netrc`, `*.tfvars`,
  `credentials.json` or `*.kdbx`, and any new key-shaped string in those
  commits, read from the blobs (so UTF-16, NUL bytes, `-diff` attributes and
  bare `\r` do not hide it). It also refuses a dirty or unpushed submodule.
  It only pushes when the fetch URL and every push URL belong to `owners`
  (which must be set), and prints URLs without credentials.
  Every non-local origin URL must be on GitHub and report `PRIVATE`; with
  `--public-ok` it parks anyway but also refuses credential-looking
  assignments (`password: ...`).
- `adopt` refuses the same names and key-shaped content anywhere in the
  history of `HEAD`, before calling `gh`, and
  never creates anything but a private repository.

### Launch a Vault provider session

From a mapped checkout or its linked worktree, use a trusted host shell with a session-capable Agent Vault client and a configured Vault address.

```sh
ai-setup project session acme-api codex
ai-setup project session acme-api agy --sandbox
ai-setup project session acme-api agy acp --sandbox --process-per-session
```

The manifest checks the namespace selected by the launch directory. It cannot select another project's credentials. Launch one provider per project. Keep the token directory inaccessible to sandbox commands and allow the provider to reach the session's loopback broker. Run `ai-setup project broker acme-api --check` inside the provider before using `agent-vault agent run`. A shared home-directory app server cannot establish this binding.
