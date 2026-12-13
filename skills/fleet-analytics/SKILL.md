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
- `pr-activity` puts each request and tool call into one `activity`:
  `new_work`, `reviewer_followup`, `ci_repair`, `verification`, `wait`,
  `context_recovery` or `unknown`. `unknown` is work on a PR with no review or
  CI signal since its last push. It is kept rather than guessed. CI logs that
  show only passing results count as `verification`, not `ci_repair`, and end
  any earlier review or repair mode, so what follows is `unknown`. Logs with
  both passing and failing words, such as a passing job named `failure-tests`,
  count as `unknown` and also end the mode. A CI read with no output, as Claude
  records them, gives no signal at all.
- `pr` is `none` before any PR. A create moves it to the new PR, or to
  `unknown` when the output holds no link. One command that names several PRs
  also makes it `unknown` until a later call names one number. A
  `pull_request_*` call's own `number` wins over links in its body, and only
  its `repository` field names a repository. A call that names a different
  repository, including the first one named after unscoped calls, drops the PR
  and head. The `pr` label holds only the number, so the same number in two
  repositories shares one label.
- `head` comes only from a `gh pr view` that names that PR by number or link,
  when the command holds one view and returns one `headRefOid`, from a
  `pull_request_read` that returns one `headSha`, or from an assistant message
  or tool output that pairs the PR link with a head SHA and names no other PR,
  by link or as "PR N", between them. A link to another repository than the
  current one is ignored. What the agent writes into a reply or command never
  sets it, and neither does a cited commit. It is `unknown` after each
  successful push until new evidence appears.
- A failed call never moves the head or mode. It moves the PR only when it
  runs `gh pr checks N`, since that shows the agent turned to N.
- Each request takes the state the last call before it left: after a push its
  head is `unknown`, after a create its PR is the new one. An assistant message
  that reports a head keeps the activity of the call before it.
- Each request joins one tool event, so `api_usd` and `requests` add up to the
  `phases` totals, apart from rounding. A replayed Claude tool id counts once.
  Codex calls without an id count separately unless timestamp, input, output
  and outcome all match. Merged replays and calls in the same second with the
  same input are counted in `ambiguous_calls`.
- `tool_minutes` excludes a wrapper's own time when a call starts inside it
  and finishes by its end, including one that finishes with it or starts with
  it. Wrappers are `Agent`, `Task` and Codex code-mode `exec`. Two calls that
  only partly overlap keep both their minutes, and such a call can hide a
  wrapper's real children. A code-mode `exec` with children leaves PR, push
  and mode evidence to them, so its wrapped `git push` counts once and the
  next request takes the state its last child left.
- Everything inside a review or proof `Agent` or `Task`, at any depth, counts
  as `verification`, including requests made before its first child. The
  innermost one still open sets the `gate`, also when two start at the same
  instant. A code-mode `exec` never covers other calls or requests; a childless
  one that runs a check is `verification` itself, like any shell check.
- `confirmed`, `rejected` and `unresolved` come from the text of the newest
  successful `pull_request_respond` reply in each thread, never from commits or
  tool names. Only replies with a thread id and a body count, so resolving a
  thread keeps its earlier verdict and a top-level comment is not a finding. A negated or planned fix ("not fixed yet", "should be
  addressed") is not confirmed. Matching is by wording, so an unusual phrasing
  can still be misread. `gh pr comment` replies are not read. Failed creates,
  pushes and replies are ignored.
- `pr-activity` keeps the 4000 costliest rows and folds the rest into `other`
  rows, one per activity, so totals still match `phases` under the query
  user's 5000-row cap.
- Prompts and tool output are stored with common secret formats masked. The
  masking is best effort, so do not paste raw rows into PRs or public places.
