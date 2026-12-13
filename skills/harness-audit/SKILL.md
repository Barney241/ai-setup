---
name: harness-audit
description: Use when auditing AI usage, token/context bloat, gate timelines, transcripts, or configs ("harness audit", "token bloat").
---

# Harness audit

Evidence-backed audit of how sessions spend context, weekly limits and wall-clock time. Never estimate from memory: prove every finding with SQL, transcript lines, or exact file/line counts.

Telemetry: `fleet-analytics` (`ai-setup report`, `schema`, `query`). Read local transcripts directly (`~/.claude/projects/*/*.jsonl`, `~/.codex/sessions/`): telemetry truncates outputs and omits per-iteration usage (`advisor_message`, `compact_boundary`, tool payload sizes).

## 1. Fleet telemetry sweep

Default window: 7d weekly runs, 30d full audits; use the window the caller gives.

1. **Totals, trend, quota walls:** `ai.requests` by week, day, `agent`, `model` (note `$0` Claude days where limits hit) and session-cost Pareto buckets (`>=100`, `50-100`, `10-50`, `2-10`, `<2`).
2. **Attribution:** top projects by `sum(cost_usd)`. Flag worktree-basename misattribution (`t3-*`, branch names) where `session_context.project` missed the repo.
3. **Turn-1 context:** `ai-setup report initial-context 7`; compare `p50`/`p90` against the prior 7d per project and the **≤30k CLI / ≤35k T3** budget. In a candidate checkout run `bin/context-probe.py run --base origin/main` outside the sandbox to catch lost instructions, skills, agents, tools or hooks. A bare `claude -p /context` sees only the installed harness and cannot verify a candidate. Split cost by:
   - `source = 'compact'`; `source LIKE 'agent:custom%'` vs `agent:builtin%`
   - uncached `advisor` spikes: `input_tokens >= 4 AND cached_tokens > 250000 AND cost_usd > 0.5`
   - cache rewrites: `cache_write_tokens > 30000` by gap since prior turn (`<1m`, `1-5m` post-compact, `5m-1h`, `>1h` TTL expiry)
   - main `sdk` turns by context size (`<120k`, `120k-200k`, `>200k`)
4. **1h vs 5m cache ROI:** `attrs['cache_creation_1h_tokens']` vs `cache_creation_5m_tokens`; compare extra write cost with tokens saved in the `5m-1h` gap bucket.

## 2. Lifecycle, gates, blockers

1. **Phases:** `ai-setup report phases 7` for spend and share across `explore`, `build`, `review`, `post_pr`, `compaction`, `qa_only`. Drill into the top phase and its sessions (`t_start` → `t_first_edit` → `t_first_review` → `t_first_pr` → `t_end`).
2. **Gate multiplier:** group sessions by skill combination (`review-swarm` vs `sol-loop` vs `watch-pr`); compare median/avg USD, subagent spend, compactions, hours open.
3. **Tools, hooks, failures:**
   - Classify `Bash` (read/search, test, build/lint, git/gh, polling `until`/`for`/`sleep`, heredoc writes) vs native `Read`/`Grep`/`Glob`/`Edit`.
   - `Agent` spawns by `subagent_type` and `model`; `ai.tool_failures` by error prefix (`ARG_MAX`, `bwrap`, worktree isolation, MCP schema); `ai.hook_blocks`; `permission_wait` (`duration_ms <= 600000` for sums, outliers apart).

## 3. Transcript forensics

Take 2–3 highest-cost and 2–3 low/median-cost sessions per target project and parse them with Python in `/tmp/claude/audit/`:

- **Context curve:** Turn-1, max, end, compactions (`subtype == 'compact_boundary'`), `>5m` and `>1h` idle gaps, subagent file count.
- **Largest injections:** `tool_result` bytes by tool and top outputs (>12KB): full-res PNG reads, giant Bash dumps, files read `>=3x`, repeated `Skill` loads.
- **`advisor_message`:** `caller_model -> advisor_model` pairs in `message.usage.iterations` (flag Opus-calling-Opus and `cache_read_input_tokens == 0`); inspect the thinking and text before and after each call to verify the advisor changed the outcome rather than ticking a box.
- **High vs low:** the traits that made the cheap sessions cheap.

## 4. Setup and papercuts

Inspect global (`ai-setup/global/*`, `skills/*/SKILL.md`, `plugin/hooks/*`, `~/.claude/settings.json`, `~/.claude.json`, `~/.codex/config.toml`) and each target repo (root and nested `AGENTS.md`/`CLAUDE.md`, `.agents/ai-setup.md`, `.agents/skills/*`, `.claude/{agents,hooks,settings*.json}`, `.mcp.json`, and `~/Projects/papercuts/<repo>.md` via grep/tail, never whole archives):

1. **Always-loaded floor:** bytes (~bytes/4 tokens) of global rules, root and nested MDs, active skill frontmatters, custom agents (`omitClaudeMd`), always-loaded MCP servers (incl. `claude.ai` connectors, `autoMode.environment` leakage).
2. **Costly settings:** `advisorModel`, `autoCompactWindow`, `effortLevel`, `BASH_MAX_OUTPUT_LENGTH`, `enableAllProjectMcpServers`, leaked secrets, dead rules.
3. **Bloat and contradictions:** global↔repo skill overlap, double-gating, uncapped review loops, multi-swarm fanouts, heavy per-edit lint hooks, several Python spawns per `PreToolUse`, direct rule contradictions.
4. **Papercuts:** any symptom with `>=3` entries (or repeated multi-hour waste) is mandatory source-fix work.

## 5. Report and resolution

- **Audit-only:** (1) fleet KPIs, PR lifecycle and gate breakdown, (2) high vs low session table, (3) itemized source changes per repo with file:line and estimated monthly/weekly savings, grouped P0/P1/P2. When asked to store it: `ai-setup/docs/audits/YYYY-MM-DD-<slug>.md`.
- **Auto-fix (e.g. weekly run):**
  1. Fix at the source: remove the cause → fix tool/script/CI → config/dev-shell/hook → mechanical check. Prose in `AGENTS.md` or a skill is the last resort.
  2. When a source fix lands, delete the obsolete workarounds, skill lines and papercuts in the same change. Aim for fewer instruction lines than before.
  3. Run the failing case before and after; list anything unverified.
  4. Prune resolved/one-off papercuts to `<repo>.archive.md` after backing up to `/tmp/claude/` and verifying zero lost lines.
  5. `AskUserQuestion` before deleting a safety guard, loosening sandbox/permissions, or changing host Nix config. Never merge.
  6. Report order: **Needs from you**, **Fixed at the source** (with estimated savings), **Still a patch & why**, **Unverified**.
