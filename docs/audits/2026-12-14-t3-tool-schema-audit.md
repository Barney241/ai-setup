# 2026-12-14 weekly harness audit

Window: 12-07 to 12-14, compared with 11-30 to 12-07. Sources: `ai-setup report/query`, 6 transcripts, live Turn-1 probes.

## KPIs

| Metric | This week | Prior week |
|---|---|---|
| API spend | $4,955 | $4,161 |
| Sessions | 2,082 (~1,700 one-shot side calls, ~$90) | 778 |
| Cache hit | 0.965 | |
| print-api-v2 Turn-1 context, p50 / p90 (target ≤30k CLI, ≤35k T3) | 42.4k / 48.1k | p50 46.2k |
| Tool failures | 1,856 | 1,815 |
| Permission wait (min) | 6,114 | 2,546 |

Phase share: post_pr 41.4% ($2,053, up from 25.5%), build 23.7%, qa_only 11.2%, review 9.8%, explore 9.8%, compaction 4%.

## Hotspots

1. **T3 entrypoint tool schemas: about 11.1k on every T3 turn.**
   - Artifact 8.3k, ScheduleWakeup 1.8k, ReportFindings 0.9k; together 36 calls in 30 days.
   - Fixed in #24 with a global deny: T3 Turn-1 in print-api-v2 goes from 42.2k to 31.1k, about $300–400/week.
2. **Multi-day post_pr threads: 5 sessions over $100.**
   - 17–35 compactions each.
   - 46–72 Reads over 12KB per session, and the same file reread up to 34 times after compactions.
   - Median sessions show 1–4 compactions and few rereads.
3. **Session count inflated by side calls.**
   - Codex approval reviews (658), branch names (203), titles (56) and next-message predictions (166) are counted as sessions.
   - Fix still open: count them as a separate source.
4. **gofumpt never enforced.**
   - 91 files had drifted, and `--format` rewrites kept hitting agents (6 papercuts).
   - Fixed by print-api-v2 #4547: a newcode check plus formatting the 91 files.
5. **Project misattribution.** Sessions are filed under worktree basenames (`hw-wt`, `parking-*-wt`, `rev4519-7de5`, `am-tasks`) or `none`. The `none` bucket has 1,027 sessions.
6. **Cache rewrites after more than 1h idle.** $284 across 401 events.

## Measurement note

A `claude -p` run nested inside a T3 session inherits `CLAUDE_CODE_ENTRYPOINT=t3-code`, which adds 9.1k. Scrub the environment before taking a CLI baseline.
