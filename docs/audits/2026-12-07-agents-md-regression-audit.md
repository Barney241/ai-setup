# 2026-12-07 weekly harness audit (window 2026-11-30 → 12-07, vs prior 7d)

## Major new hotspots

1. **Repo AGENTS.md silently missing under `~/.claude-hub` (P0).** Since T3 moved to the hub account on 12-02, Claude Code's native AGENTS.md loading does not fire there: 98 of 114 print-api-v2 transcripts since 12-02/03 have no repo instructions. Same binary 2.1.332. Settings, `.claude.json` and auth were bisected and none of them causes it; the `tengu_agents_md_mod` flag is true on both accounts. Fix: a `CLAUDE.md -> AGENTS.md` symlink for each of the 37 AGENTS.md files, plus `ci/agents_md_test.go` to enforce it. Verified on the hub account at root and nested levels, and the primary account de-duplicates the file. The 12-02 audit's "Turn-1 below 30k" (#4340) was measured while AGENTS.md was missing.
2. **Telemetry blind spot.** Claude Code logs every MCP call as `tool_name='mcp_tool'`, so `delegate_task` (443 calls) and `t3_background_wait` (1,453 calls) never appeared in `ai.tools`. Fixed in `telemetry/schema.sql`; the fix needs a host rebuild to deploy.

## KPIs

| Metric | This week | Prior week |
|---|---|---|
| Claude spend | $3,646 | $3,296 (+10.6%) |
| Cache writes | 259M | 182M (+42%) |
| Turn-1 p50 / p90 (print-api-v2, telemetry) | 38.0k / 63.3k | 63.7k p50 |
| Live CLI Turn-1 probe (hub, with AGENTS.md) | 37.8k (AGENTS.md ≈ 4.35k, Slack plugin ≈ 2.5k) | — |
| >200k-context turn spend | $776 | $1,199 |
| review-swarm session median | $13.6 (after 12-04) | $36.7 |
| Tool failures | 1,680 | 1,113 (+51%) |

Spend by phase: review 27.4% · post_pr 25.5% · build 23% · explore 10.6% · qa_only 9.5% · compaction 4%.

Spend by model: Opus $2,283 · Sonnet $1,216 · Neon $177 · Fable $141 · Sol $55. Claude spend was $0 on 12-05, which suggests a quota wall.

## Turn-1 floor (hub CLI, empty dir, Slack off)

Total 29.1k:
- built-in tool schemas 24.6k
- global AGENTS.md 1.9k
- system prompt 1.7k
- skill listing 0.9k

The Slack plugin added about 2.5k. It is now off globally and enabled only in print-api-v2's `.claude/settings.json`, where review-inbox runs. print-api-v2's AGENTS.md adds about 4.35k, which makes it the only large lever we control.

## Forensics (print-api-v2, 167 sessions with ≥5 turns)

- **Most expensive sessions are multi-day, pre-12-02 orch threads.** `ee3149f7` ran 6 days with 7,141 turns, 45 compactions and 2,941 turns over 200k context. `0c930ae9` ran 3 days with 26 compactions. Most of their oversized outputs are unbounded `Read` calls: 87 outputs totalling 2.5 MB, and 60 totalling 1.2 MB.
- **Cheap median sessions** ($0.6 in cache writes) have 84–308 turns, 0–1 compactions and ≤4 outputs over 12 KB.

## Failures

- bwrap "Can't find source path" (126), mostly the non-existent deny path `attachments/.claude/launch.json`. This is a race in the harness on parallel sandboxed calls, upstream in Claude Code / T3.
- 81 worktree-isolation failures.
- 33 bad `t3_background_wait` arguments.
- `block-sleep-poll` fired 138 times across 86 sessions (about 1.6 per session). The guard works; the underlying friction is `t3_background_wait`.

## Fixed at source this week

- AGENTS.md symlinks and their test (print-api-v2 `99e8a2d985`).
- The local `--e2e` gate now generates the services its suites import, via `.github/scripts/e2e-setup-services.sh` (print-api-v2 `c72720e5d2`). This retires the r2d2 papercut, which had 7 entries.
- `ai.tools` now records MCP tool names (ai-setup `1b82511`).
- Papercuts: 170 → 130 lines; 40 archived, none lost.
  - Fixed upstream: v1-parity entries (suite removed in #4382) and `s3_integration_test.go` format drift (fixed on master on 12-03).
  - Fixed here: the r2d2 generation entries.
  - Older than two weeks: the rest.
