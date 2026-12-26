# ai-setup

The agent skills, hooks and tools I carry to every host and every project.
Claude Code is the main driver; Codex (GPT Sol) and Antigravity (Gemini)
review through [T3 Code](https://github.com/pingdotgg/t3code)'s
`delegate_task`. Built on [tstack](https://github.com/t3dotgg/tstack) (see
[NOTICE](NOTICE.md)).

Everything here is generic. Anything true of only one repo lives in that
repo's `.agents/ai-setup.md` ([template](templates/ai-setup.md)) or in a
project skill. Starting a new project: copy [templates/verify/verify](templates/verify/verify)
as its `./verify` (fast, full, explain).

## Skills

Descriptions are triggers, not summaries. Say the words, chain them in one
sentence: "modernize #123, sol loop, full stop".

| Skill | Say | What it does |
|---|---|---|
| `full-send` | "full send" | Takes a change to a merged PR with nobody watching: proves it, has another provider check the proof, reviews it, files it, babysits it, merges it, checks it live. |
| `full-stop` | "full stop" | Same as `full-send`, but stops when the PR is ready for you to merge. |
| `orch` | "orch", `/orch` | This session leads: it splits an epic into tasks, runs each in its own T3 child session and worktree, approves their plans, steers and verifies them, and stays small. |
| `noop` | "noop", `/noop` | Opens the PR with no local gates, reviews, ticket or watching. Never merges. |
| `sol-loop` | "sol loop" / "soul loop" | GPT Sol reviews correctness, failure paths and final integration in three rounds, then the big models, Fable and Astra, always take one extra low-effort pass. |
| `council` | "council" | Claude Opus, GPT Sol and Gemini Neon review independently, then Fable and Astra join and all five challenge each other's findings; three rounds; scores go in the PR. |
| `review-pr` | "review pr", PR links | Council reviews PRs; findings shown first, then posted as one inline comment per finding on the affected lines. |
| `review-inbox` | "review inbox", scheduled | Reviews every PR waiting on you that is new or changed, posts actionable findings, DMs xtad authors on Slack, and lists the clean PRs ready for you to approve. |
| `review-checklist` | "what to check" | Where defects hide, by area: failure paths, money, data, tests, metrics, deploy, CI, security, AI agents and prompts. |
| `prove` | "prove it", "verify" | Evidence the change works: reproduce, fail-on-base, the running app, screenshots. Ends in the Proof block a PR carries. |
| `proof-check` | "proof check", inside full-send/full-stop | Another provider re-runs the proof from your request alone, hunts for loosened tests and fakes, and returns PROVEN or GAPS. |
| `precision-review` | "precision review" | The review contract every reviewer works to: evidence, severity and effort, scope. |
| `file-pr` | "file a PR" | Short PR that leads with the problem. Repo preflight from `.agents/ai-setup.md`. |
| `babysit-pr` | "babysit" | Watches a PR through CI and review bots and fixes the real findings. |
| `modernize` | "modernize" | Rebases an old PR and decides whether it should still exist. |
| `catch-up` | "catch up", "catch me up" | Checks whether an old thread's work is still needed: closes and cleans up if not, else modernizes it and gives a 15-second summary. |
| `cut-release` | "cut a release" | Version, gates that mirror prod, tag, notes, deploy, health checks. |
| `retro` | "retro" | Why did the agent do that? A better next prompt, and a patch to the skill. |
| `fleet-analytics` | "fleet analytics", "how much did I use" | Answers usage questions from the fleet telemetry store. |
| `harness-audit` | "harness audit", "audit my ai usage" | Deep audit of token/context bloat, gate timelines, local transcripts, and global/repo AI setups. |
| `ci-audit` | "ci audit" | Finds where a project's CI or local gates waste time or resources, and compares a matched before and after. Local only. |
| `proxy-hub` | "proxy hub", "cliproxy" | Answers quota, usage and failure questions from CLIProxy Hub, my LLM proxy. |
| `projects` | "set up <project> on this host", "capture my local files" | Drafts project manifests, brings a project up on any host, carries gitignored local files, reports dirty and unpushed repos. |
| `stacks` | (automatic) | Start a project's dev stack or a shared service with `ai-setup stack use`, release it with `done`; never stop what another session holds. |
| `harness-guards` | (automatic) | What to do when the sandbox, a worktree guard or dcg rejects a command. |
| `agent-report` | (automatic) | Coverage block for investigation subagents. |
| `leaving-pr-comments` | (automatic) | Format for comments an agent posts on my behalf. |

Subagent: `ci-digest` (Haiku) reads one failed CI log and returns only the
failures.

Plugin `ai-setup` (Claude Code): a secret-file guard, per-project direnv
loading in worktrees, a headless Playwright MCP server with a Nix Chromium,
and the telemetry MCP server.

[`global/AGENTS.md`](global/AGENTS.md) holds the rules every agent on every
host follows, including the model roster. Claude imports it from
`~/.claude/CLAUDE.md`; Codex and Antigravity get it as `~/.codex/AGENTS.md`
and `~/.gemini/GEMINI.md`.

## How it reaches every host

```
edit skill ──► ai-setup push ──► GitHub ──► every host: ai-setup-sync.service
                    │                       (timer every 15 min, and at login)
                    └──ssh──► other hosts: systemctl --user start ai-setup-sync
```

Each host keeps a live checkout (`ai-setup path`). `ai-setup sync` clones it
if missing, fast-forwards it (never over local edits or a diverged branch),
and links each skill into `~/.claude/skills` and `~/.agents/skills`. Links it
did not create are never touched, so claude.ai synced skills and other tools'
skills live alongside. A new skill reaches every host without a rebuild.

| Command | Does |
|---|---|
| `ai-setup setup` | once per host: sync, then sign in to gh (plus git credentials), Claude, Codex and Antigravity if needed, check fleet SSH and T3's Antigravity provider, run `doctor` |
| `ai-setup sync` | clone, fast-forward, relink, refresh the plugin and the Codex MCP entry |
| `ai-setup push [msg]` | commit, rebase, push, sync every other host now |
| `ai-setup status` / `doctor` | checkout state and last sync / tools, auth, links, telemetry |
| `ai-setup report [name] [days]` | run a telemetry report, or list them |
| `ai-setup query <sql>` | read-only SQL against the telemetry store |
| `ai-setup hub [tool] [name=value …]` | ask the proxy hub, or list its tools |
| `ai-setup-ci run\|status\|report\|export` | standalone command: run CI steps, queue the ones that reserve CPU or memory, and record what each cost ([docs](docs/ci-metrics.md)) |
| `ai-setup stack use\|done\|up\|down\|ls\|logs <name>` | shared dev stacks as `systemd --user` units with leases, so they outlive the session that started them; a reaper timer stops idle ones ([skill](skills/stacks/SKILL.md)) |
| `ai-setup claude-account add <name> [--email …] [--hub]` / `list` | add another Claude account in `~/.claude-<name>`, or one that goes through the proxy hub |

## Claude settings

`global/claude-settings.json` holds the Claude Code settings every host shares:
model, effort, compaction window, disabled plugins and similar. `ai-setup sync`
merges it into `~/.claude/settings.json` with `global/merge-settings.jq`: a key
the file defines overwrites the host's value, lists are unioned, objects merge,
and every other key stays untouched. Nothing is ever removed. `ai-setup doctor`
reports a host that has drifted. A project's own `.claude/settings.json` still
wins over these defaults.

Dynamic workflows are off: the tool's description added about 6,700 tokens to
every session and was used once in a month. To use them, turn on **Dynamic
workflows** in `/config` for that session. The next sync turns them off again.

## Command guards

A command passes four guards, and each covers what the others miss:

| Guard | Stops |
| --- | --- |
| Deny rules in `global/claude-settings.json` | commands that must never run, whatever the user or model says |
| [dcg](https://github.com/Dicklesworthstone/destructive_command_guard), in repositories that register its hook | destructive commands, and commands it cannot read |
| Auto mode (`autoMode.allow` in the same file) | judgement calls such as merges, force-pushes and branch deletion |
| The Bash sandbox | writes outside the worktree and scratch folders, unknown hosts |

`ai-setup sync` links `global/dcg.toml` to `~/.config/dcg/config.toml`, and
leaves a config with settings of your own alone. Only relax a dcg rule if a
mistake is reversible or another guard already stops it, and never one of its
`unverified` rules. The two relaxed today:

- `redirect-truncate-dynamic-path` blocked `cmd > "$TMPDIR/out"`, the form
  Claude Code asks for. The sandbox limits those writes, dcg already allows
  `>>`, `tee` and `cp` to the same paths, and separate rules still protect
  home, `/etc`, credentials and `.git`.
- `gh-run-cancel`: a cancelled run can be started again.

`unverified_decision = "deny"` with an 8 second budget makes dcg refuse on a
busy host instead of stopping an unattended session for an answer.
`self_heal_hook = false` keeps dcg from pinning its hook to a Nix store path
that a later rebuild deletes.

When a guard or Claude Code itself asks for approval and nobody answers within
10 minutes, `plugin/hooks/unanswered-prompt.py` refuses the call, and the
session carries on and reports it. It never approves anything, and questions
an agent asks you still wait.

## Context probe

`bin/context-probe.py` measures what a fresh Claude Code session loads from this
checkout's harness: global rules, skill and agent metadata, managed settings,
plugin and hooks. It builds a throwaway config folder from the checkout, so the
installed setup is never loaded or changed (only its auth keys are read, in
memory), and checks one profile, an empty directory with Opus.

- `bin/context-probe.py run --base origin/main` skips when no harness path changed.
  Otherwise it runs `/context` and three one-turn "Reply with OK only." requests,
  then compares the cache-inclusive first-request input median and the loaded
  context with `tests/context-probe/baseline.json`.
- `bin/context-probe.py changed` lists the harness paths that would trigger a run.
- `bin/context-probe.py rebaseline` rewrites the baseline. Run it on the base
  revision after a Claude Code upgrade, then commit it.

| Verdict | Exit | Meaning |
|---|---|---|
| `FAIL` | 1 | an instruction, skill (built-in ones too), agent, tool or SessionStart hook (by script name) went missing, settings were rejected or unreadable, or tokens grew past tolerance (2%, at least 500). Fix the candidate, or rebaseline when the removal is intended |
| `UNVERIFIED` | 3 | something loaded from outside the candidate (counted by source; names, paths and hosts are kept out of the output), or the change touches what the overlay cannot load (marketplace manifest, other enabled plugins). Check those by hand in a fresh session |
| `INSUFFICIENT_DATA` | 3 | no auth, fewer than three good runs (the exit and first stderr line are shown), missing usage, unreadable `/context`, or a different CLI version, model or account kind than the baseline. Fix access, or rebaseline on the base revision |
| `PASS` / `SKIPPED` | 0 | every check held, or no harness path changed |

Live runs need network access to the model endpoint, so run them outside the
sandbox. Auth must be a token or API key in the environment or the installed
`settings.json`; OAuth-only accounts report `INSUFFICIENT_DATA`. The candidate's
hooks run with that auth, so probe only checkouts you trust. T3 sessions are
not measured. `python3 -m unittest tests.test_context_probe` checks the same
logic offline against a fake `claude`.

## Evals

[`evals/`](evals/README.md) replays the ways agents really failed across the
fleet: real `claude -p` sessions with this checkout's rules, skills and hooks,
scored by what they did. Compare a change with `main` before merging it, or
compare effort levels on the same task.

## More Claude accounts

`ai-setup claude-account add work --email me@company.com` gives a second Claude
subscription its own config folder, `~/.claude-work`, and signs it in. The
folder links `CLAUDE.md`, skills, agents, plugins and commands to `~/.claude`,
so every account runs the same setup. Only the sign-in is separate. Point a T3
Code Claude provider's CLAUDE_CONFIG_DIR path at the folder, or run
`CLAUDE_CONFIG_DIR=~/.claude-work claude` in a shell.

`ai-setup claude-account add hub --hub` sends that account through the proxy hub
instead of a subscription. It asks once for your hub access key and keeps it in
`~/.local/state/ai-setup/claude-accounts/` and the account's `settings.json`,
both readable only by you.

Each account's `settings.json` is `~/.claude/settings.json` plus that account's
overrides, rewritten on every `ai-setup sync`. Change settings in
`~/.claude/settings.json`, never in the account folder. Telemetry tags every
request with the account's email and organization, so all accounts show up in
the same reports.

## Telemetry

Claude Code, Codex and T3 Code export OpenTelemetry to one ClickHouse, so usage
across every host can be queried in one place. No proxy sits in front of the
providers and sign-in does not change.

```
Claude Code ─┐
Codex ───────┼─ OTLP over the tailnet ─► otelcol-contrib ─► ClickHouse ─► ai.* views
T3 Code ─────┘                           redacts, drops noise             ├─ ai-setup report / query
                                                                          ├─ ai-setup-telemetry MCP
                                                                          ├─ fleet-analytics skill
                                                                          └─ web dashboard
```

The dashboard runs on the server at `http://<host>:8125`, on all interfaces.
It compares this period with the last, scores cache hits, tool failures, first
token latency and API errors against starting targets, and shows where the time
went, the biggest blockers, spending by project and every task. It has four
pages. Overview shows spend and tokens per agent against the previous period.
Reliability shows tool failures with their real error text, guard blocks,
permission decisions and how far the failure and T3 title hooks have spread per
host. Tasks is titled by the T3 thread when the host reports one. Fleet shows
hosts and T3 runs. Filter by range,
project, host or agent. Click a blocker for each run, or a task for its timeline
of prompts, model calls and tools. Filters and timelines live in the page URL,
so a view can be shared. Its queries are in
[`telemetry/panels`](telemetry/panels), over the same `ai.*` views as
`ai-setup report`.

A session exports only if it started after `ai-setup sync` wrote the settings:
Claude and Codex read them once at startup, so running sessions need a restart.

Claude Code telemetry has no project field. A session-start hook in the plugin
sends the repo and branch, reading the endpoint from `~/.claude/settings.json`
because Claude does not pass `OTEL_*` variables to hooks. Codex projects come
from `workdir` in its tool calls. The same hook runs after every turn and adds
the T3 Code thread id and title when `T3CODE_THREAD_ID` is set, so
`ai.session_context` and `ai.tasks` carry `t3_title`.

Claude Code logs only "Shell command failed" for a failed Bash call. A
`PostToolUseFailure` hook sends the real error text and command, and the
plugin's blocking hooks send a `hook_block` event with the hook name and
reason. Claude Code's telemetry carries no tool output, so a `curl` that gets
a 500 and exits 0 counts as a success; an async `PostToolUse` hook sends a
`soft_failure` when curl, wget or another HTTP client ends on a 4xx/5xx
status, returns GraphQL `errors` or is refused. It records the signal and the
command with credentials redacted, never the output.
`ai.tool_failures`, `ai.soft_failures`, `ai.decisions` and `ai.hook_blocks`
expose them, and `ai-setup report failures` lists them with the thread title.

Server, in the NixOS config of one always-on host:

```nix
imports = [ inputs.ai-setup.nixosModules.telemetry ];
services.ai-setup-telemetry = {
  enable = true;
  address = "100.64.0.1";
  readers = [ "100.64.0.1" "100.64.0.2" ];
};
```

ClickHouse and the collector bind only to loopback and `address`, so they do
not rely on the firewall. The dashboard binds to all interfaces and shows
prompts, replies and tool input without a login. The module opens the OTLP,
ClickHouse and dashboard ports on `tailscale0` only, so a firewall must stay on
for that limit to hold. Anyone on the tailnet
can send telemetry; only `readers` can run SQL, as the read-only `agent` user. ClickHouse's own `default` user stays on loopback.

Clients, in home-manager:

```nix
programs.ai-setup.telemetry = {
  endpoint = "http://100.64.0.1:4318";
  queryUrl = "http://100.64.0.1:8123";
  content = true;
};
```

`ai-setup sync` writes the `env` keys into `~/.claude/settings.json` and a
marked `[otel]` block into `~/.codex/config.toml`, and removes both when
`endpoint` is null. It leaves a Codex `[otel]` table of your own alone. Point
T3 Code at the same endpoint with `T3CODE_OTLP_METRICS_URL` in the environment
of its server. Its metrics stay in the raw `otel.*` tables and feed the
dashboard's run counts; the `ai.*` views cover Claude Code and Codex. The
collector drops T3 spans, because they are internal and arrive at about 90,000
an hour.

`content = true` also stores prompts, responses and tool input and output. The
collector masks common token formats before they are stored, but that is best
effort, so treat the database as sensitive.

Raw data stays in `otel.*`, as written by the collector. The `ai.*` views give
it typed columns and one shape across agents, and because they are views a
schema change applies to history too. See
[`telemetry/schema.sql`](telemetry/schema.sql) and
[`telemetry/reports`](telemetry/reports).

## Projects

`ai-setup project` brings the same projects up on every host from manifests
in a private repo cloned to `~/.local/state/ai-setup/projects`. This repo
ships only the tool, the [schema](docs/projects/README.md) and
[generic examples](docs/projects/examples).

```bash
ai-setup project scan [--write]       # draft manifests from ~/Projects (dry run by default)
ai-setup project up <name>|--all      # clone, submodules, LFS, overlay, setup; safe to re-run
ai-setup project status               # dirty, unpushed, stale worktrees, missing, overlay drift
ai-setup project capture <name> --yes # copy local overlay files into the private repo; refuses secrets
```

Secret values never leave the host: manifests list env var names, and
`capture` refuses secret-shaped files and content.

## Proxy hub

[CLIProxy Hub](skills/proxy-hub/SKILL.md) is my LLM proxy, a private fork of
CLIProxyAPI that runs on one always-on host. Its server module ships with the
fork. This repo carries the client side, and all of it stays off until a host
sets the URL:

```nix
programs.ai-setup.hub.url = "https://server.example-tailnet.ts.net:8317";
```

`ai-setup hub` answers in a shell: health, accounts and their quota, usage,
recent requests. It is a CLI only: no MCP server is registered with any agent,
and `sync` removes the old `ai-setup hub-mcp` entry if it finds one. It is
read-only and uses the hub's observer key from `~/.config/ai-setup/hub-observer-key`. The management key
never goes on an agent's host.

## Install

NixOS / home-manager (what I use):

```nix
inputs.ai-setup.url = "github:Barney241/ai-setup";

home-manager.users.me = {
  imports = [ inputs.ai-setup.homeManagerModules.default ];
  programs.ai-setup = {
    enable = true;
    fleet = [ "desktop" "laptop" "server" ];
  };
};
```

It installs `ai-setup`, `gh`, `git`, `jq`, `python3`, `ripgrep`, the
Playwright CLI and MCP, sets `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`, and runs
the sync timer. Turn on lingering for headless hosts so the timer runs
without a login.

Anywhere else:

```bash
git clone https://github.com/Barney241/ai-setup ~/Projects/personal/ai-setup
~/Projects/personal/ai-setup/bin/ai-setup sync
```

## Requirements

- An authenticated `gh`.
- T3 Code with the Codex and Antigravity providers signed in, for `sol-loop`
  and `council`. Without T3, a harness that can run those models.
- `python3` for `pr-wait` and the secret guard.

## License

[MIT](LICENSE). tstack-derived skills: [MIT](LICENSES-tstack), see
[NOTICE](NOTICE.md).
