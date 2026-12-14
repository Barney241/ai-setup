---
name: harness-audit
description: Use when auditing AI usage, token/context bloat, gate timelines, transcripts, or configs ("harness audit", "token bloat").
---

# Harness audit

Deep, evidence-backed audit of how efficiently sessions spend context, weekly limits, and wall-clock time across fleet telemetry, local JSONL transcripts, papercuts, and global/repo AI setups. Never estimate from memory — prove every finding with SQL, transcript lines, or exact file/line counts.

Use `fleet-analytics` (`ai-setup report` / `ai-setup schema` / `ai-setup query`) for telemetry views. Read local transcripts directly (`~/.claude/projects/*/*.jsonl`, `~/.codex/sessions/`) because telemetry truncates outputs and omits per-iteration usage (`advisor_message`, `compact_boundary`, tool payload sizes).

## Stage 1 — Fleet telemetry sweep

Run against the requested window (default 7d for weekly runs, 30d for full audits):

1. **Totals, weekly/daily trend & quota walls:** `ai.requests` grouped by week, day, `agent`, `model` (note `$0` Claude days where limits were hit) and Pareto session cost buckets (`>=100`, `50-100`, `10-50`, `2-10`, `<2`).
2. **Project attribution check:** list top projects by `sum(cost_usd)` — flag worktree-basename misattributions (e.g. `t3-*`, branch names) where `session_context.project` failed to map to the git repo.
3. **Turn-1 initial context regression check & context buckets:** run `ai-setup report initial-context 7` (compare `p50`/`p90` vs prior 7d per project against the **≤30k CLI / ≤35k T3** budget; in the candidate ai-setup checkout run `bin/context-probe.py run --base origin/main` outside the sandbox to catch lost instructions, skills, agents, tools or hooks; a bare `claude -p /context` sees only the installed harness, so it does not verify a candidate change). Split cost across buckets:
   - `source = 'compact'`
   - `source LIKE 'agent:custom%'` vs `agent:builtin%`
   - **Uncached `advisor` spikes:** `input_tokens >= 4 AND cached_tokens > 250000 AND cost_usd > 0.5`
   - **Heavy cache rewrites:** `cache_write_tokens > 30000` segmented by gap since prior turn (`<1m`, `1-5m` post-compact, `5m-1h`, `>1h` TTL expiry)
   - Main `sdk` turns by context size (`<120k`, `120k-200k`, `>200k`)
4. **1h vs 5m cache ROI:** check `attrs['cache_creation_1h_tokens']` vs `cache_creation_5m_tokens` and compare extra write cost against cached tokens saved in the `5m-1h` gap bucket.

## Stage 2 — Lifecycle timelines, gates & blockers

1. **Phase cost bloat & PR lifecycle split:** run `ai-setup report phases 7` to inspect total spend and `%` share across `explore`, `build`, `review`, `post_pr` (autonomous CI/review after the PR), `follow_up` (work after the next human prompt), `compaction`, and `qa_only`; drill into the highest-cost phase(s) and top sessions driving bloat (`t_start` → `t_first_edit` → `t_first_review` → `t_first_pr` → `t_end`).
2. **Gate workflow multiplier:** group sessions by skill combination (e.g. `review-swarm` vs `sol-loop` vs `watch-pr`) and compare median/avg USD, subagent spend, compactions, and hours open.
3. **Tool, hook & failure hotspots:**
   - Classify `Bash` calls (read/search vs test vs build/lint vs git/gh vs polling `until`/`for`/`sleep` vs heredoc writes) vs native `Read`/`Grep`/`Glob`/`Edit`.
   - Query `Agent` spawns by `subagent_type` & `model`, `ai.tool_failures` (group by error prefix — watch for `ARG_MAX`, `bwrap`, worktree isolation, MCP schema errors), `ai.hook_blocks`, and `permission_wait` (`duration_ms <= 600000` for sums, separate outliers).

## Stage 3 — Local transcript spectrum forensics

Pick **2–3 highest-cost** and **2–3 low/median-cost** sessions per target project from `~/.claude/projects/*/<session_id>.jsonl` and parse with Python (in `/tmp/claude/audit/`):

- **Context curve:** Turn-1 start, max, end, compaction count (`subtype == 'compact_boundary'`), `>5m` and `>1h` idle gaps, subagent file count.
- **Largest context injections:** sum `tool_result` bytes by tool and list top individual outputs (>12KB) — specifically catch raw full-res PNG screenshot reads, giant Bash dumps, repeated file reads (`>=3x`), and repeated `Skill` loads.
- **`advisor_message` audit:** count `caller_model -> advisor_model` pairs in `message.usage.iterations` (flag Opus-calling-Opus and `cache_read_input_tokens == 0`), and inspect pre/post thinking/text to verify whether advisor actually changed outcomes or merely box-ticked.
- **High vs low comparison:** extract the concrete traits that made the low-cost winners cheap.

## Stage 4 — Source-level AI setup & papercuts audit

Inspect global (`ai-setup/global/*`, `ai-setup/skills/*/SKILL.md`, `ai-setup/plugin/hooks/*`, `~/.claude/settings.json`, `~/.claude.json`, `~/.codex/config.toml`) and each target repo (root + nested `AGENTS.md`/`CLAUDE.md`, `.agents/ai-setup.md`, `.agents/skills/*`, `.claude/{agents,hooks,settings*.json}`, `.mcp.json`, and `~/Projects/papercuts/<repo>.md` via grep/tail — never read whole archives):

1. **Always-loaded token floor:** measure lines/bytes (~bytes/4 tokens) of global rules, root & nested MDs, all active skill frontmatters, custom agents (`omitClaudeMd` check!), and always-loaded MCP servers (including `claude.ai` connectors & `autoMode.environment` leakage).
2. **High-cost settings:** check `advisorModel`, `autoCompactWindow`, `effortLevel`, `BASH_MAX_OUTPUT_LENGTH`, `enableAllProjectMcpServers`, and leaked secrets or dead rules in `settings*.json`.
3. **Skill & hook bloat/contradictions:** flag global↔repo skill overlap, double-gating chains, uncapped review loops, multi-swarm fanouts, per-edit heavy lint hooks, multiple Python spawns per `PreToolUse`, and direct rule contradictions.
4. **Papercuts threshold:** flag every symptom with `>=3` entries (or repeated multi-hour waste) as mandatory source-fix work.

## Stage 5 — Report & resolution rules

- **Audit-only mode:** deliver (1) fleet KPIs + PR lifecycle & gate breakdown, (2) high vs low session table, (3) itemized source-level changes per repo with exact file:line citations and estimated monthly/weekly savings, grouped by P0/P1/P2. When asked to store it, save under `ai-setup/docs/audits/YYYY-MM-DD-<slug>.md`.
- **Auto-fix mode (e.g. weekly scheduled run):**
  1. Fix at the source — prefer removing the cause → fixing tool/script/CI → config/dev-shell/hook → mechanical check; adding prose to `AGENTS.md` or a skill is last resort.
  2. When a source fix lands, delete the obsolete workarounds, skill lines, and papercuts in the same change. Aim for *fewer* instruction lines than before.
  3. Verify every fix by running the failing case before and after; list anything unverified.
  4. Prune resolved/one-off papercuts to `<repo>.archive.md` after backing up in `/tmp/claude/` and verifying zero lost lines.
  5. Ask with `AskUserQuestion` before deleting a safety guard, loosening sandbox/permissions, or changing host Nix config. Never merge.
  6. Lead the report with **Needs from you**, then **Fixed at the source** (with estimated savings), **Still a patch & why**, and **Unverified**.
