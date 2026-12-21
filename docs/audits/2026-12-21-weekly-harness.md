# Harness audit 2026-12-21 (7d, print-api-v2 focus)

## KPIs
- Spend: claude $2920 (prior $4548), codex $2399 (prior $284), antigravity $145. Cache hit 0.967.
- Initial context print-api-v2 claude: p50 39.2k, p90 44.5k (prior p50 43.0k). Target: 30k CLI / 35k T3.
  - Scrubbed CLI probe: 29.2k. With T3 entrypoint: 29.9k.
  - Real T3 sessions sit about 9-10k above the probe, from host-injected T3 sections and deferred tool lists.
- Phases: follow_up 29.5%, build 23.6%, review 17.4%, qa_only 16.3%, explore 6.7%, post_pr 4.1%, compaction 2.4%.
- Context share: <120k $1460, 120-200k $1049, >200k $170.
- Cache rewrites (>30k tokens, gap since previous turn): >1h $248, 1-5m $171, <1m $125.
- Advisor spikes: none.

## New hotspots
1. Codex gpt-6.3-astra drives orchestrator threads: $1793/wk. The fleet rule says Claude drives and other providers only review.
2. follow_up phase: multi-day threads (Codex astra; Claude fcfc5914 $249 with 72 compactions and postgres.go re-read 62x).
3. prompt_suggestion: $41.9/wk, double the prior week; 99% from T3 sessions.
4. T3 host overhead: ~9k initial-context tokens, outside repo control.
5. pyright-lsp and typescript-lsp plugins are enabled but their binaries are missing.
6. Unattributed codex: 3312 sessions/$237 from `~/.t3/scratch` cwd.

## Fixed
- print-api-v2 ci: every gate holds the generated-code lock until it exits. Fixes the recurring codegen-race papercut (3 hits).
- ci-digest agent: omitClaudeMd.

## Open
- `ci/main.go --format/--lint-only ci` exit 0 on "Unsupported service" (false green).
- Hermes ENABLE_* flags under `stack run` (3 papercut hits, last on 12-04).
