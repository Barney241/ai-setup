---
name: fleet-analytics
description: Use when querying fleet agent telemetry (tokens, cost, cache, tools, skills, sessions, failures) via `ai-setup` CLI.
---

# Fleet analytics

Every host exports Claude Code and Codex telemetry to one ClickHouse, and T3
Code's traces and metrics to its raw `otel.*` tables. Answer from that data. Do not estimate from memory.

## How to query

Run the `ai-setup` CLI directly (pre-allowed and sandbox-excluded in all projects; 1:1 with the telemetry MCP):

```bash
ai-setup report                  # list available reports
ai-setup report overview 7       # run a canned report (name, days back)
ai-setup schema                  # list ai.* views and columns
ai-setup query "SELECT ..."      # read-only ClickHouse SQL, returns TSV with header (max 5000 rows)
```

Start with `ai-setup report`, inspect columns with `ai-setup schema`, then drill down with `ai-setup query`. If a host lacks `ai-setup` sandbox exclusion, retry with sandbox bypass.

## What to read

`ai-setup report` lists the canned reports (overview, daily, hosts, tools, skills, sessions, failures, kpis, trend, projects, tasks, blockers, timings, initial-context, phases, pr-activity, slow-commands); pick by what you need: `overview` tokens, cost and cache by model; `daily` per-agent days, `trend` fleet daily tokens and cost; `kpis` this period against the last; `hosts` by host or account; `projects` spend by project, `tasks` biggest tasks; `sessions` most expensive sessions; `failures` what went wrong, `tools` and `slow-commands` slow or failing tools, tests and builds; `blockers` biggest blockers, `timings` where time goes; `skills` skill use and outcomes; `initial-context` Turn-1 context by project; `phases` spend by workflow phase; `pr-activity` spend by PR, revision and activity. `ai-setup schema` lists every `ai.*` view with columns and types. `report --help` is not supported: use the bare listing.

Custom SQL goes against the `ai.*` views. Most carry `ts`, `host`, `agent`, `session_id` and `account`; `sessions`, `session_context` and `tasks` have one row per session, and `soft_failures` lacks `agent` and `account`. Confirm the columns of the view you use with `ai-setup schema`. Row grain, where the name does not say it:

- `ai.requests`: one model request (tokens, `cost_usd`, `ttft_ms`). `ai.tools`: one tool result. `ai.skills`: one Claude skill activation.
- `ai.soft_failures`: a Claude HTTP-client command that exited 0 but got a 4xx/5xx, GraphQL `errors` or a refused connection (`command` has credentials redacted; `error` is the signal, such as `http_status 500`).
- `ai.sessions`, `ai.session_context`, `ai.tasks`: one row per session. `ai.timings`: one wait. `ai.events`: any agent event, with an `attrs` map.

Raw data is in `otel.otel_logs`, `otel.otel_traces` and `otel.otel_metrics_*`.

## Reading the numbers

- `input_tokens` excludes cached tokens for both agents, so ratios compare.
- `cost_usd` is Claude Code's API-equivalent estimate, not what a subscription
  costs. Codex reports no cost, so it stays null.
- Codex nests tools: an `exec` result can wrap an `exec_command` result, so one
  action can appear as two rows.
- Skills are recorded for Claude only. `ai.prompts` catches Codex skill
  triggers by their words.
- `phase` in `ai.timings` is `tool`, `model` or `permission_wait`. For the last,
  `name` is `source:decision`, and `config:` means no human was involved. Only
  Claude reports `model` and `permission_wait`; Codex has `tool` only.
- `project` comes from a session-start hook for Claude and from `workdir` in
  tool calls for Codex. A session that has neither is `unattributed`.
- A command started in the background returns at once, so its real run time is
  not in `duration_ms`. The later wait on it is a tool call of its own.
- A foreground call that spans a host reboot or T3 restart records hours. Filter
  `duration_ms <= 600000` before summing foreground time, or a few such rows
  dominate the `blockers` and `timings` totals.
- `one_prompt_sessions` in the `skills` report is a proxy for needing no human
  help. It is not proof of a merged PR.
- `pr-activity` groups spend by PR, head, activity and gate. Missing evidence
  stays `unknown`. Pushes clear the head. Repo switches clear both PR and head.
  PR numbers can overlap across repos.
- Check `ambiguous_calls` for possible repeats. Overlapping calls can skew
  `tool_minutes`. The innermost active review or proof sets the gate.
- Finding labels use the latest successful `pull_request_respond` wording.
  They can misclassify replies and miss `gh pr comment`. Missing CI output
  gives no signal. Rows beyond the top 4,000 by cost roll into `other`.

- Prompts and tool output are stored with common secret formats masked. The
  masking is best effort, so do not paste raw rows into PRs or public places.
