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

| Question | Use |
|---|---|
| Tokens, cost, cache by model | report `overview` |
| Trend over time | report `daily` |
| Which host or account | report `hosts` |
| Slow or failing tools | report `tools` |
| Skill use and outcomes | report `skills` |
| Most expensive sessions | report `sessions` |
| What went wrong | report `failures` |
| This period against the last | report `kpis` |
| Daily tokens and cost | report `trend` |
| Spending by project | report `projects` |
| Biggest tasks | report `tasks` |
| Biggest blockers | report `blockers` |
| Where the time goes | report `timings` |
| Initial Turn-1 context by project | report `initial-context` |
| Spend and tokens by workflow phase | report `phases` |
| Spend by PR, revision and activity | report `pr-activity` |
| Slow tests, builds, commands | report `slow-commands` |

Custom SQL goes against these views. All carry `ts`, `host`, `agent`,
`session_id` and `account`, except `sessions`, which has one row per session.

| View | Row | Extra columns |
|---|---|---|
| `ai.requests` | one model request | `model`, `source`, `input_tokens`, `cached_tokens`, `cache_write_tokens`, `output_tokens`, `cost_usd`, `ttft_ms`, `duration_ms` |
| `ai.prompts` | one user prompt | `prompt`, `prompt_length` |
| `ai.responses` | one Claude response | `model`, `response` |
| `ai.tools` | one tool result | `tool`, `success`, `duration_ms`, `input`, `output` |
| `ai.soft_failures` | one Claude HTTP-client command that exited 0 but got a 4xx/5xx, GraphQL `errors` or a refused connection | `command` (credentials redacted), `error` (the signal, such as `http_status 500`), `project`, `t3_title` |
| `ai.skills` | one Claude skill activation | `skill`, `source`, `trigger` |
| `ai.api_errors` | one Claude API error | `model`, `detail` |
| `ai.sessions` | one session | `started`, `ended`, `prompts`, `tool_calls`, `tool_failures` |
| `ai.timings` | one wait | `phase`, `name`, `detail`, `duration_ms` |
| `ai.session_context` | one session | `project`, `branch` |
| `ai.tasks` | one session | `project`, `branch`, `task`, `total_tokens`, `api_usd`, `tool_minutes`, `prompts`, `tool_calls`, `tool_failures`, `started`, `ended` |
| `ai.events` | any agent event | `event`, `attrs` map |

Raw data is in `otel.otel_logs`, `otel.otel_traces` and `otel.otel_metrics_*`.

## Reading the numbers

- `input_tokens` excludes cached tokens for both agents, so ratios compare.
- `cost_usd` is Claude Code's API-equivalent estimate, not what a subscription
  costs. Codex reports no cost, so it stays null.
- Codex nests tools: an `exec` result can wrap an `exec_command` result, so one
  action can appear as two rows.
- T3 Code and Codex start helper conversations of their own: next-message
  predictions, title generation and approval reviews. Each has its own session
  id, and `ai.tasks` tags them `project = 'side-call'`. Reports and dashboard
  panels leave them out of `sessions`, `tasks` and prompt counts and keep their
  tokens and spend. `overview` and `daily` show them as `side_call_sessions`.
  The Projects report and panel list `side-call` as its own row with its own
  session count, the task listings show helper sessions under that project,
  Collection coverage counts every collected session with a host (history
  imports excluded), and the cost-spread panel covers real tasks only, so its
  spend leaves out helper spend. `ai.sessions` and raw
  `uniqExact(session_id)` over `ai.requests` still count them, so filter on
  `ai.tasks` when you count tasks yourself.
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
