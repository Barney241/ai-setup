# AI Usage, Context Efficiency & Setup Audit — 2026-12-02

**Audit Window:** 2026-10-31 → 2026-12-02 (32 days · 1,570,549 telemetry events · 9,211 total sessions across `serveros`, `atlas`, `orion`)  
**Primary Scope:** `print-api-v2`, `ember`, `kotaAI`, and global `ai-setup` (`~/.claude/settings.json`, skills, hooks, MCPs).  
**Method:** ClickHouse fleet telemetry (`ai-setup query`), deep JSONL forensics on 14 sessions spanning high/mid/low cost tiers, and line-by-line audits of all global and repo AI configs + papercuts.

---

## 1. Fleet Summary & Key Findings

| Metric | Measured Value |
|---|---|
| 32-day Claude API-equiv spend | **$14,560.82** across 688 paid sessions (213,030 requests; 30.95B cached, 826.4M cache-write, 177.6M output) |
| Model split | Opus 5.5 **$9,983** (68.6%), Sonnet 5.5 **$2,431** (16.7%), Fable 5.2 **$2,073** (14.2%), Haiku 5.5 **$73** (0.5%); Codex Sol 9,797 reqs (~1.05B cached) |
| Weekly burn & quota walls | Peak week Nov 8: **$5,305**; peak day Nov 30: **$1,613**; hit $0 Claude quota wall Nov 19–20; current weekly utilization **80.5%** |
| Pareto concentration | **38 sessions ≥ $100 (5.5%) = 41.3% of spend ($6,012)**; **84 sessions ≥ $50 (12.2%) = 64.1% ($9,320)** |
| Project split | `print-api-v2` **$11,750 attributed + ~$1,500+ misattributed worktrees (~91%)**; `ember` **$719 (4.9%)**; `kotaAI` **$162 (1.1%)** |
| Turn-1 starting context floor | `kotaAI` **64.1k** · `ember` **57.8k** (p90 73.8k) · `print-api-v2` **56.3k** (p90 64.2k) · `ai-setup` **41.7k** |
| Main-thread context bloat | **54.2% ($7,882)** burns in main `sdk` turns >120k ctx (26.6% >200k); only **8.0%** under 120k |
| `print-api-v2` PR lifecycle (171 PRs, $8,366) | **Discovery 3.9% ($329, med $2.22, 9m)** · **Impl 21.2% ($1,773)** · **Pre-PR Review 32.6% ($2,727)** · **Post-PR Green/CI 42.6% ($3,561)** |
| `review-swarm` vs `sol-loop` (`print-api-v2`) | `review-swarm + watch-pr` (n=60): **med $50.16 / avg $72.64** vs `sol-loop + watch-pr` (n=22): **med $11.16 / avg $19.65** (**4.5× cheaper!**) |
| Compaction + >1h cache-expiry overhead | **$492** compaction calls (1,738×) + **$960** immediate post-compact rewrites + **$603** >1h idle wakeups = **$2,055 (14.1%)** |
| 1-hour prompt cache ROI | **Net positive (~$1,000+ saved vs 5m TTL)** due to 2,609 Opus turns in the 5m–60m bucket (481.5M cached tokens preserved); leak is staying alive >1h |

---

## 2. Deep Dive: Claude Code `advisorModel` (Docs, Settings & Empirical Value)

### Available Configuration & Limitations (Verified against Claude Code Docs)
- **Settings key:** Top-level `"advisorModel"` in `~/.claude/settings.json` or project `.claude/settings.json` (plus interactive `/advisor` and CLI `--advisor <model>`).
- **Kill-switch env var:** `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` completely strips the server-side `advisor_20260301` tool, ignores `advisorModel`, and makes `--advisor` a no-op.
- **Hard limitations (no fine-grained knobs exist):**
  - **No per-model scoping:** There is **no** `modelSettings.<model>.advisorModel` or "Sonnet-only" switch. Setting `"advisorModel": "opus"` globally activates it for *every* model whose capability is ≤ Opus — **including Opus itself** (Claude Code's pairing rule is "at or above" main model).
  - **No `max_uses` cap** and **no prompt-cache sharing** on advisor invocations: every advisor call re-sends the full conversation history with **`cache_read_input_tokens: 0`** (full uncached input rate!).

### Empirical Transcript Evaluation (150 Recent Sessions · 354 Advisor Calls)

| Caller → Advisor Pair | Calls | Avg Uncached Input | Cache Read | Avg Output | Fleet Spend (32d) | Verdict |
|---|---:|---:|---:|---:|---:|---|
| `claude-opus-5-5 → claude-opus-5-5` | **195 (55%)** | 171,003 | **0** | 9,991 | **$815.04** (778 fleet calls) | **Pure waste.** Same model re-reading its own context at 10× uncached price + 90–170s latency. |
| `claude-sonnet-5-5 → claude-opus-5-5` | **159 (45%)** | 162,574 | **0** | 9,505 | **$255.62** (255 fleet calls) | **Net negative on long/reviewed sessions.** 2 calls ($2.43) cost more than running a 20-turn session directly on cached Opus (~$1.40). |
| `claude-fable-5-2` / other | — | — | **0** | — | **$114.54** (172 fleet calls) | **Pure waste.** |
| **Total Advisor Burn** | — | — | **0** | — | **$1,185.20 (8.1% of Claude spend)** | |

### Did Advisor Actually Help?
Inspecting pre/post thinking & actions around `advisor_tool_result` (note: raw advisor content is server-redacted `advisor_redacted_result`, so value is evaluated via immediate post-advisor course corrections):
- **Genuine wins observed:**
  - `b14e19f3` (`infinity-lab`, Opus): caught stale 3 Nov k3s cluster DB on `atlas` disk before restarting k3s.
  - `498c7ac2` (`kotaAI`, Sonnet): caught missing zip serving, large-file download, and production build checks before review.
  - `fd8d6b83` (`ember`, Opus): steered spec layout into existing `bdd/` convention and Dockerfile context check.
- **Why it is still a net loss when enabled globally:**
  1. **Prompt-driven box-ticking:** In `fd8d6b83`, Opus literally thought: *"The tool is there, and its guidance is to check in before committing, so I'll make a quick call"* — burning ~$1.00 uncached + 2 min latency for routine confirmation.
  2. **Opus calling Opus (55% of calls, $815/mo)** has no capability upgrade; when you want a real second opinion, **Codex Sol (`sol-loop`)** gives genuine cross-model review *with* prompt caching and zero Opus quota burn.
  3. **Sonnet + Advisor loses to cached Opus** once context exceeds ~80k–100k tokens (e.g., `ember` `3ca2fd76`: 20-request Sonnet session spent $2.43 of $3.97 — **61%** — on 2 uncached Opus advisor calls).
- **Recommendation:** Remove `"advisorModel": "opus"` from `global/claude-settings.json` and `~/.claude/settings.json` (and set `CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1` in repos with `sol-loop`). If ever wanted on a standalone Sonnet session with no cross-model review, opt in explicitly with `/advisor opus` or `--advisor opus`.

---

## 3. Spectrum Deep-Dive Summary (14 Local JSONL Transcripts)

| Repo | Tier | Session | Cost | Start→Max Ctx | Compacts | Sub/Del | Dominant Phases & Root Cause |
|---|---|---|---:|---|---:|---:|---|
| `print-api-v2` | HIGH | `ee3149f7` CI Test Speedup | **$371.05** | 71k→465k | 45 | 59/47 | **89% ($330) post-PR**; 140h span, 58 pushes, 890 test cmds, 37 rev agents, 6.6MB Bash out |
| `print-api-v2` | HIGH | `5bef7af0` API-5890 Search | **$243.25** | 58k→533k | 45 | 114/18 | **55% ($134) pre-PR rev + 42% ($103) post-PR**; 46 rev agents, 591 tests, 6.5MB Bash out |
| `print-api-v2` | HIGH | `fb18a621` B4 Thumbnails | **$150.52** | 63k→342k | 20 | 40/11 | **82% ($123) post-PR**; 4.9h to PR → 113h post-PR, 24 rev agents, 10 pushes, 8 >1h expiries |
| `print-api-v2` | LOW | `891ef3f5` Hermes Shutdown | **$3.26** | 64k→208k | 0 | 0/0 | Clean 16m worker; 64k baseline + `t3_background_wait` schema error |
| `print-api-v2` | LOW | `0ad5fc45` Demeter Dup Pub | **$3.45** | 63k→274k | 0 | 0/0 | Clean 11m fix; 63k baseline + advisor spike |
| `print-api-v2` | LOW | `d6a31e46` Trip Before-Cursor | **$5.53** | 63k→257k | 0 | 2/1 | **GOLD STANDARD PR:** `full-stop` + `sol-loop` + `open-pr` (NO `review-swarm`), 1 push |
| `ember` | HIGH | `fd8d6b83` Sub-Sessions Core | **$107.53** | 57k→528k | 14 | 1/31 | **28.7 MB raw PNGs** read into main ctx; 183h span, 9 >1h expiries, 258 test cmds |
| `ember` | MID | `8c980fed` Build Speed Audit | **$37.08** | 57k→501k | 2 | 2/0 | Advisor spike + 54KB Coolify MCP dumps + 83 cargo builds |
| `ember` | LOW | `3ca2fd76` Save to a Space | **$3.97** | 60k→461k | 0 | 0/0 | **61% ($2.43) = 2 uncached advisor calls** on Sonnet; 100k tokens dumped via `cat`/`sed` in 30s |
| `ember` | LOW | `6fd45f31` WS0 API Skeleton | **$1.78** | 59k→171k | 0 | 0/0 | **GOLD STANDARD worker:** 15m, clean brief, 0 compacts, 0 subagents |
| `ember` | LOW | `4ffe4b6b` Fix Sol Findings | **$3.37** | 57k→281k | 0 | 0/0 | **Proof fresh review-fix thread works:** $3.37 vs $50–$120 in stale 200k thread |
| `kotaAI` | HIGH | `368da987` Large File Import | **$92.53** | 64k→453k | 13 | 9/3 | **48 Opus-on-Opus advisor lines**, **7.07 MB PNGs**, `review` loaded **8×**, `verify` **5×** |
| `kotaAI` | MID | `498c7ac2` File-Viewer Eval | **$29.46** | 64k→501k | 5 | 8/0 | **5.67 MB PNGs** (`prodshot.png` read **5×**, `shot-ifc.png` **3×**), `review` **4×** |
| `kotaAI` | LOW | `aee7f118` Project List Fields | **$8.87** | 64k→284k | 1 | 2/0 | 64k baseline + **1.98 MB PNGs** (521KB single shot) + 5 overlapping skills |

---

## 4. Itemized Recommended Changes & Estimated Savings (At the Source)

> **Accounting note:** Savings estimates are in **monthly Claude API-equivalent USD** (current baseline **$14,561/mo**; your weekly subscription limits scale closely with these API-equivalent token weights). Individual items overlap slightly in combined context effects, so the **non-overlapping combined total** is stated at the bottom.

### A. Global `ai-setup` & User Harness Config (`~/Projects/personal/ai-setup`, `~/.claude/`)

| # | Target File(s) | Recommended Source Change | Est. Monthly Saving | Priority |
|---|---|---|---:|---|
| **G1** | `global/claude-settings.json:15`, `~/.claude/settings.json:467` | **Remove `"advisorModel": "opus"`** (set `null`) and add `env.CLAUDE_CODE_DISABLE_ADVISOR_TOOL = "1"` (opt in explicitly via `/advisor opus` only on low-ctx standalone Sonnet tasks without `sol-loop`). | **$1,050–$1,185/mo** (~7.5–8.1%) + eliminates 2–3m hangs | **P0** |
| **G2** | `global/claude-settings.json:17`, `~/.claude/settings.json:466` | **Lower `autoCompactWindow` from `300000` → `200000`** (Claude subtracts ~33k buffer, so `200000` compacts at ~167k vs ~267k today — cuts 200k–270k tail turns without the extra compaction churn a `170000` / ~137k trigger would cause; note: verified **no >200k pricing cliff** on Opus/Sonnet 5.5, scaling is linear). | **$900–$1,400/mo** (~6–10%) | **P0** |
| **G3** | `global/claude-settings.json:3-14`, `~/.claude/settings.json:454-465` | **Keep `effortLevel: "high"` on main Opus driver** (never sacrifice deep reasoning on hard bugs/architecture); use **`medium` on Sonnet workers/subagents** and **`low` on the Opus council seat** (where Sol + Neon already run `high`). Align `model` with `global/AGENTS.md`. | **$250–$450/mo** (~2–3%) · **0 quality loss** | **P0** |
| **G4** | `skills/full-send/SKILL.md`, `skills/full-stop/SKILL.md`, `skills/babysit-pr/SKILL.md` | **Split post-PR babysitting & CI/review fixes into a fresh lightweight thread AND fix silent babysit drops** (root cause: `ember` skipped `babysit-pr` in 8/9 `full-*` PRs after multi-skill chains/compactions, and `print-api-v2` splits `open-pr`/`watch-pr` vs `file-pr`/`babysit-pr` while T3 forbids child threads from calling `watch_pull_request`). Hand off PR URL + summary to a fresh watcher thread on PR open. | **$1,500–$2,500/mo** (~10–17%) + fixes dropped watches | **P1** |
| **G5** | `skills/full-stop/SKILL.md:3,11`, `skills/file-pr/SKILL.md:20`, `skills/full-send/SKILL.md:51-59` | **Fix `full-stop` false trigger** (don't match rhetorical `"Full stop."`), **inline shared steps** (stop re-reading `full-send` 93×), **stop `file-pr:20` double-running `prove` + repo pre-PR review** when called from `full-send`/`full-stop`, and **enforce proportionality** (skip review loops on trivial/rename/doc diffs per `precision-review:34-35`). | **$350–$600/mo** (~2.5–4%) | **P1** |
| **G6** | `skills/council/SKILL.md:59-61`, `skills/review-pr/SKILL.md:26-29`, `skills/sol-loop/SKILL.md:43,95` | **Council seats: `1× Opus (low effort) + 1× GPT Sol (high) + 1× Gemini Neon (high)`**; **cap at 2 rounds, requiring explicit user ack (`AskUserQuestion`) for round 3+**; in `sol-loop`, run targeted affected tests during intermediate polish rounds, then **always run the full covering check matrix once after final approval**. | **$250–$450/mo** (~2–3%) · **0 quality loss** | **P1** |
| **G7** | `skills/prove/SKILL.md:32-35,64`, `skills/precision-review/SKILL.md:75-76`, `skills/modernize/SKILL.md:29-42`, `skills/cut-release/SKILL.md:74-102`, `skills/orch/SKILL.md:150-155` | **Keep anti-slop proofs, cut waste:** (a) **keep fail-on-base proof** for bug fixes/regressions via TDD-first (write failing test before fix) or in-worktree revert/mutation instead of cold `git worktree add` (skip merge-base worktree for pure greenfield symbols); (b) downscale screenshots to ≤1024px JPEG (~30KB vs 600KB PNG) and inspect in disposable subagent while keeping visual checks for touched themes/locales; (c) **keep** `precision-review:37-38` multi-pass on risk paths, only remove `L75-76` planted fake-finding ritual; (d) `modernize` `--stat` first; (e) replace `cut-release` 1h sleep & `orch` 30m heartbeat with `schedule_task` (`freshSession: true`). | **$350–$650/mo** (~2.5–4.5%) · **0 quality loss** | **P1** |
| **G8** | `~/.claude/settings.json:132,218,503-528`, `~/.claude.json`, `~/.claude/skills/steller/`, `~/.agents/skills/{instrument,opik}` | **Trim Turn-1 baseline & fix config hygiene:** (a) move `print-api-v2` `autoMode.environment` (~740 tok/check) out of global `~/.claude/settings.json` into `print-api-v2/.claude/settings.json`; (b) rotate & delete plaintext `ODIN_ACCESS_KEY` & `SENTINEL_USER_TOKEN` + dead allow rules; (c) disable unused `claude.ai` remote MCP connectors (13 currently active); (d) trim `steller` skill description from 617B → ~100B (or scope to Steller repos) and remove disabled `instrument`/`opik` from `~/.agents/skills/`; (e) make `playwright` MCP opt-in for Codex (saves ~4.5k tok/turn in Codex). | **$450–$800/mo** (~3–5.5%) + security fix | **P1** |
| **G9** | `global/AGENTS.md`, `skills/agent-report/SKILL.md`, `skills/harness-guards/SKILL.md` | **Trim always-loaded prose ~35% (~700 tok/turn):** shorten `global/AGENTS.md` (143L → ~90L by dropping rules already enforced by hooks/skills); replace `agent-report`'s 1-row-per-tool-call table with a 3-line summary; tighten `harness-guards` trigger (fire only on rejection, not before every background/worktree job). | **$200–$350/mo** (~1.5–2.5%) | **P2** |
| **G10** | `plugin/hooks/hooks.json`, `plugin/hooks/*.py`, `telemetry/schema.sql`, `plugin/hooks/session-context.sh` | **Consolidate hooks & fix telemetry:** (a) merge the 3 `Bash` `PreToolUse` Python scripts into **1 single fast script** with lazy `otlp` import (cuts 3× Python startup on 160k+ Bash calls); (b) make `session-context.sh` fire once per session/branch change (not every `Stop` turn) and async OTLP; (c) fix worktree project attribution in `session-context.sh` (resolve via `--git-common-dir` parent so ~$1.5k of `print-api-v2` worktree sessions aren't misattributed); (d) fix `antigravity-telemetry.py` O(N²) JSONL re-parse. | Latency + clean attribution (~50–300ms saved × 160k calls) | **P2** |

---

### B. `print-api-v2` (`/home/barney/Projects/print-api-v2`)

| # | Target File(s) | Recommended Source Change | Est. Monthly Saving | Priority |
|---|---|---|---:|---|
| **P1** | `.agents/skills/review-swarm/SKILL.md`, `.agents/skills/implement-task/SKILL.md`, `.agents/skills/watch-pr/SKILL.md:245`, `.claude/agents/code-quality-reviewer.md` | **Self-contained adaptive review council (works for Claude-only teammates with zero `ai-setup`/T3/Sol/Neon dependency!):** if T3 `orchestrator_capabilities` exposes `Sol + Neon` → run `Sol (high) + Neon (high)` (0 Claude quota); if only 1 external seat → pair with `1× Opus (low)`; **if Claude-only / no T3 / quota out → automatically fall back to native `Agent` `1× Opus (low) + 1× Sonnet (medium)`** (2 focused reviewers instead of 7–10!). Cap at 2 rounds + user ack for round 3+. On PR feedback pushes (`watch-pr:245`), skip local review only for small/localized fixes (<50L) and run **1 incremental round** on substantive reworks (≥50L or risk paths); in `implement-task`, drop 3-agent BDD/Plan swarms for routine tickets while keeping a single-reviewer plan check (`Sol` or `Opus low`) for multi-service/migration specs; **add `omitClaudeMd: true` to `code-quality-reviewer.md`**. | **$3,000–$4,500/mo** (~21–31%) · **0 quality loss + teammate-safe** | **P0** |
| **P2** | `.claude/settings.json:autoCompactWindow`, `.claude/hooks/post-edit-lint.sh`, `.claude/hooks/shared-go-cache-guard.sh:23` | **Lower repo `autoCompactWindow` `250000` → `200000`**; **keep `post-edit-lint.sh` catching real lint issues** (it already filters compile noise cleanly via JSON `.Issues`) but narrow to `--new-from-rev=HEAD` / `--fast-only` so large packages stay fast; **fix `shared-go-cache-guard.sh:23`** (banned `/tmp` `GOCACHE`); fix CodeRabbit CLI `$(git merge-base ...)` Guard 1 collision. | **$350–$650/mo** (~2.5–4.5%) · **0 quality loss** | **P0** |
| **P3** | `AGENTS.md:18`, `.agents/skills/testing/SKILL.md:59-76`, `.agents/ai-setup.md:9`, `.agents/review-rules/comments.md`, `REVIEW.md:52`, `.agents/skills/shell-guards/SKILL.md:175` | **Keep `"Leave the package better than you found it"` for touched files/helpers & mutation/`-count=3` checks, but scope out rewriting untouched pre-existing test files in shared packages** (avoids merge conflicts like #4315 without weakening test quality); **resolve the 3 hard contradictions**: rebase vs merge-master (`.agents/ai-setup.md:9` vs `watch-pr`), comments zero vs value-bar (`comments.md`/`REVIEW.md` vs `AGENTS.md`), and detached-job (`shell-guards:175` vs global `AGENTS.md`). | **$250–$450/mo** (~2–3%) | **P1** |
| **P4** | `ci/main.go`, `dev_scripts/prwatch/`, Tiltfile / `dev_scripts/stack/` | **Patch the 5 ≥3-entry papercuts at the tool source:** (a) set `GOFLAGS=-trimpath=false` in `ci/main.go` (5 hits/day); (b) ensure `direnv`/devenv PATH in gate runner so `squawk`/`coderabbit`/`redis-server` don't fail 5m in (6 hits); (c) fast-fail `hermes --e2e` on missing `V1_API_IMAGE` (5× ~1h dead runs); (d) fix `prwatch` marking advisory `package-test-budget` as `CI_RED` & missing clean comment-less CodeRabbit reviews; (e) pause/guard Tilt `cleanup-test-dbs` during test runs (6 hits). | **$600–$1,200/mo** (~4–8%) + hours of CI/gate wait | **P1** |
| **P5** | `.agents/skills/*`, `AGENTS.md`, `odin/internal/v2/changelog/AGENTS.md` (511L), `triton/CLEAN_ARCHITECTURE.md`, `.claude/settings.local.json` (338L) | **Keep `print-api-v2` skills self-contained for teammates who don't have `ai-setup`!** Do **NOT** delete repo `open-pr`, `watch-pr`, `review-swarm`, `shell-guards`, `worktrees`, `release`, or `agent-report`. Instead: (a) slim & clean them internally (remove stale `review-pr-feedback` refs, consolidate `babysit-prs` into `watch-pr`, merge redundant rules between `shell-guards` & `worktrees`); (b) disable the colliding global `ai-setup` skills (`file-pr`, `babysit-pr`, `cut-release`, `harness-guards`, `precision-review`) **locally on your machine** via `print-api-v2/.claude/settings.local.json` `skillOverrides` so your sessions see only one skill per job; (c) move `odin/internal/v2/changelog/AGENTS.md` reference specs (511L → ~80L) to `docs/`; delete raw LLM paste `triton/CLEAN_ARCHITECTURE.md`; prune root `AGENTS.md` (~4.4k → ~2.5k tok) & 100+ dead `mcp__*` + hardcoded secret allow rules in `settings.local.json`. | **$350–$650/mo** (~2.5–4.5%) · **teammate-safe** | **P2** |
| **P6** | `AGENTS.md`, `global/claude-settings.json` (`BASH_MAX_OUTPUT_LENGTH`) | **Curb Bash-for-file-reading (95k calls, 4–6.6MB/session) & `ARG_MAX` failures (300 fails):** prefer `Read`/`Grep`/`Glob`/`Edit` over `cat`/`sed`/`grep`/`python3 -` heredocs; keep `BASH_MAX_OUTPUT_LENGTH` at `12000` (not too small so Go panics/stack traces don't truncate). | **$250–$500/mo** (~2–3.5%) · **improves reliability** | **P2** |

---

### C. `ember` (`/home/barney/Projects/personal/ember`)

| # | Target File(s) | Recommended Source Change | Est. Monthly Saving | Priority |
|---|---|---|---:|---|
| **E1** | `.mcp.json`, `.nix/playwright-mcp.sh`, `.claude/settings.local.json` | **Cut `.mcp.json` from 4 always-loaded servers → 0–1:** delete duplicate `playwright` + fragile `/nix/store/...` wrapper (global `ai-setup` already ships Nix Chromium Playwright); make `grafana` and `postgres-prod` (currently launching Docker + prod DB on `--network host` every session!) opt-in/CLI; set `enableAllProjectMcpServers: false`. Cuts **~15k–30k tok/turn** from Turn-1 baseline! | **$140–$220/mo** (~20–30% of `ember` spend) + prod DB safety | **P0** |
| **E2** | Playwright/UI verification workflow (`prove` + `ember` `.agents/ai-setup.md`) | **Stop raw 600KB PNG reads into main context** (`fd8d6b83` read **28.7 MB** of PNGs!): downscale screenshots to ≤1024px JPEG (~30KB, 20× smaller) or inspect in a disposable vision subagent, and split multi-milestone epics into fresh threads. | **$120–$200/mo** (~17–28% of `ember` spend) | **P1** |
| **E3** | Add `.agents/ai-setup.md` + `AGENTS.md` (`@CLAUDE.md`) | **Unify harness config & patch recurring papercuts:** declare base branch `master`, check matrix (`SQLX_OFFLINE=true cargo check --locked`, `docker build --output type=cacheonly api`, `ANTHROPIC_API_KEY=dummy uv run --offline pytest`), and the **6 worktree Next.js/Playwright papercuts** (`--webpack`, `E2E_WEB_URL`, `--output` outside `web/`). Fixes Codex/Antigravity having zero repo rules. | **$60–$100/mo** (~8–14% of `ember` spend) | **P1** |
| **E4** | `web/CLAUDE.md` (233L), `analyzer/CLAUDE.md` (214L), `evaluation/CLAUDE.md` (253L), `.claude/commands/swarm.md` (135L), `.claude/settings*.json`, `.gitignore:38`, `.claude/skills/release/SKILL.md` | **Remove doc/config bloat & drift:** (a) archive stale `evaluation/CLAUDE.md`; (b) move generic 160L Gemini prompting guide out of `analyzer/CLAUDE.md` to `docs/`; (c) dedupe 3× i18n + finished `.ember-proto` rules in `web/CLAUDE.md`; (d) delete legacy 5-persona `swarm.md`; (e) resolve `settings.json` vs `settings.local.json` plugin contradiction & delete 120+ dead allow rules; (f) stop gitignoring `.claude/skills/` and fix `release/SKILL.md` (`cargo sqlx prepare` NixOS failure & stale `GEMINI_API_KEY`). | **$50–$90/mo** (~7–12% of `ember` spend) | **P2** |

---

### D. `kotaAI` (`/home/barney/Projects/personal/kotaAI`)

| # | Target File(s) | Recommended Source Change | Est. Monthly Saving | Priority |
|---|---|---|---:|---|
| **K1** | `.claude/skills/verify/SKILL.md:34`, UI verification workflow | **Keep visual/i18n/theme coverage while cutting image bloat 20×:** downscale Playwright screenshots to ≤1024px JPEG (~30KB vs 200–521KB PNG) and inspect in a disposable vision subagent (never re-read the same PNG 3–5× in main ctx); check both themes when CSS/layout/colors changed and both locales when copy/i18n/layout changed (plus automated `i18n:check`). | **$35–$55/mo** (~22–35% of `kotaAI`) · **0 quality loss** | **P0** |
| **K2** | `backend/mcp/AGENTS.md` (299L / ~5.6k tok), `services/ai/AGENTS.md` (150L / ~4.1k tok), root `AGENTS.md` (191L / ~2.4k tok) | **Cut `AGENTS.md` context bloat by ~65% (~7.5k tok saved per session):** move field catalogs, undo JSON schemas, test rosters, and dated Sept/Oct experiment logs from `backend/mcp/` and `services/ai/` to `docs/`; move 65L of frontend pnpm/i18n/Design Context out of root `AGENTS.md` into `frontend/AGENTS.md`; **delete stale L120–155** ("Debugging AI Chat E2E" documenting deleted SSE events & raw `curl`). | **$25–$40/mo** (~15–25% of `kotaAI` spend) | **P1** |
| **K3** | Add `.agents/ai-setup.md`; retire `.claude/skills/{verify,review,implement}` | **Eliminate repo/global skill overlap & 8× reload loops:** fold `kotaAI`'s check table (fixing `env -u ALLOW_PRIVATE_MODEL_URLS` & `openrouter` eval profile), review blockers, and live-UI rules into `.agents/ai-setup.md`, and retire redundant `verify`, `review`, and `implement` skills (which reloaded up to 8× + 5× in `368da987`). Keep `pocketbase` and `release` (patching `release` for `systemd-run --user` & Coolify `read:sensitive` papercuts). | **$20–$35/mo** (~12–22% of `kotaAI` spend) | **P1** |
| **K4** | `.mcp.json:7`, `.claude/settings.local.json` | **Fix worktree `.env` bug & make `coolify` MCP on-demand:** resolve `.env` via `--git-common-dir` parent instead of `--show-toplevel`; set `enableAllProjectMcpServers: false` so `coolify`'s ~20+ tools don't load on non-release sessions; prune stale `stitch` and `npx` allow rules. | **$10–$20/mo** (~6–12% of `kotaAI` spend) | **P2** |

---

### Combined Non-Overlapping Savings Projection

| Rollout Wave | Included Changes | Est. Monthly API-Equiv Reduction | New Monthly Burn (vs $14,561) | Weekly Quota Headroom Gained |
|---|---|---:|---:|---|
| **Wave 1 (P0 — ~30 min)** | G1 (advisor off) + G2 (`autoCompactWindow` 200k) + G3 (`high` on Opus driver, `med` Sonnet, `low` Opus council) + P1 (council `Sol+Neon`, fallback `Opus low + Sonnet med` + `omitClaudeMd`) + P2 (narrow `post-edit-lint`, fix hooks) + E1 (`ember` MCPs) + K1 (downscaled subagent screenshots) | **−$5,100 to −$6,800/mo** (**−35% to −47%**) | **$7,700–$9,500/mo** | Cuts peak $5.3k/wk down to ~$2.8k–$3.4k/wk with **zero quality reduction** |
| **Wave 2 (P1 — ~3–4 hrs)** | G4 (fresh post-PR thread + fix dropped watches) + G5–G8 (skill/MCP/Turn-1 cleanup) + P3–P4 (`print-api-v2` contradictions & papercuts) + E2–E3 + K2–K3 | **Additional −$2,000 to −$3,000/mo** | **$5,000–$6,800/mo** (**−53% to −66% total**) | Eliminates weekly quota walls with **higher reliability & safety than today** |
| **Wave 3 (P2 — ~3 hrs)** | G9–G10 (hooks consolidation + telemetry fix) + P5–P6 (`AGENTS.md`/skill dedupe + native tools) + E4 + K4 | **Additional −$450 to −$850/mo** + faster tool latency & clean telemetry | **$4,500–$6,000/mo** | Sustainable, low-bloat, zero-slop baseline for all repos |

---

## 5. Session Execution Modes Spec (`ai-setup` + `print-api-v2` Teammate-Safe)

When a prompt does **not** explicitly name a workflow shorthand (`noop`, `full stop`, `full send`, `orch`, `plan`, etc.) and the task involves making code changes (skip for pure Q&A / quick lookups), the session **first sizes the task** (files/services touched, risk paths, single-PR vs multi-PR) and asks **one concise `AskUserQuestion`** with its cost-and-quality-balanced recommendation pre-selected first.

### Three Orthogonal Axes

| Axis | Options | When the Agent Recommends It |
|---|---|---|
| **1. Execution** | **`Build`** (this session implements directly) | Single service/PR, tight feedback loop, ≤1 workstream. |
| | **`Orch`** (lead decomposes into worktree children, approves plans, stays small) | Multi-service epic, parallel independent legs, or tasks likely to exceed 1 context window. |
| **2. Verification & Review** | **`Light`** (targeted tests/lint, no review loop) | Docs, renames, config tweaks, mechanical chore (<30L, no risk paths). |
| | **`Standard`** (prove + adaptive review council: `Sol + Neon`, fallback `Opus low + Sonnet med`, 2-round cap + ack for R3+) | Default for normal features & bug fixes. High quality, minimal Claude quota. |
| | **`Strict`** (prove + 3-seat council `Opus low + Sol high + Neon high` + multi-pass risk paths + live verification) | Migrations, auth/tenancy, billing, wire contracts, prod cutovers. |
| **3. Stop Point** | **`Plan`** | Ambiguous architecture or multi-PR scope — stop once plan/spec is approved. |
| | **`Local`** | Exploratory / local branch only — stop once local checks & review pass (no PR). |
| | **`PR Open`** | Open PR & link it, hand back (no automated babysitting). |
| | **`Green PR`** (`full stop`) | Open PR → hand off to a **fresh lightweight watcher thread** → stop when CI green & reviews settled (human merges). |
| | **`Merged`** (`full send`) | Same as `Green PR`, then squash-merge once green & approved. |

### Named Shorthands (Skip Asking When Present)
- **`noop`** → `Build` · `Light` · `PR Open`
- **`plan`** → `Build`/`Orch` · `Standard` · `Plan`
- **`full stop`** → `Build` (or `Orch` if multi-PR) · `Standard` (escalates to `Strict` on risk paths) · `Green PR`
- **`full send`** → `Build` (or `Orch`) · `Standard`/`Strict` · `Merged`
- **`orch`** → `Orch` · `Standard` · `Green PR` (unless stop point specified)

### Teammate Compatibility in `print-api-v2`
- Put the Mode table directly in `print-api-v2/AGENTS.md` (short ~20-line table) AND in `ai-setup/global/AGENTS.md` so teammates without `ai-setup` get the exact same prompt-time clarity, with `Standard`/`Strict` automatically falling back to `1× Opus (low) + 1× Sonnet (med)` when Sol/Neon are absent.

---

## 6. Multi-Provider Auto-Compaction & Idle Compaction Audit

| Provider / Harness | Current Config | Measured Telemetry Context | Recommended Fix |
|---|---|---|---|
| **Claude Code** | `autoCompactWindow: 300000` (global), `250000` (`print-api-v2`) → compacts at **p50 267k** | Avg main ctx **174k**, 54.2% spend >120k, 1,738 compactions | Set **`autoCompactWindow: 200000`** (compacts ~167k — linear pricing verified, avoids >200k tail without extra compaction churn). |
| **Codex (GPT Sol)** | **Unset** in `~/.codex/config.toml` (defaults to ~90% of 400k–1M window) | `gpt-6.1-sol`: **p50 88.5k, p90 264.6k, p99 422.3k, max 453.9k** — **1,518 reqs (17%) >200k!** | Add **`model_auto_compact_token_limit = 200000`** at the top level of `~/.codex/config.toml` (managed by `ai-setup sync`) + remove always-loaded `[mcp_servers.playwright]` (−4.5k tok/turn in Codex). |
| **Antigravity (Gemini Neon)** | No public threshold key in `~/.gemini/settings.json` (backend hardcoded ~70% / ~140k–150k) | 1 session (72 reqs, p50 165.5k, max 261.3k) | Keep Neon review delegates fresh & single-round (`delegate_task` per round); no config key available yet. |
| **T3 Code** | `~/.t3/userdata/settings.json`: `"compactIdleThreads": true`, `"idleCompaction": "beforeCacheExpires"` | Helps active threads avoid full >1h cache rewrite (~$0.80 net saved *if* resumed), but wastes a compaction call on threads that are actually finished. | Keep `beforeCacheExpires` ON, and **settle (`t3_thread_organize: settle`) finished impl threads** immediately when handing off PR watching to a fresh thread so dead threads aren't compacted. |

---

## 7. CodeRabbit Bottleneck Deep-Dive (`print-api-v2`: GitHub Bot + Local CLI)

### Measured Impact
- **GitHub Bot:** Touched **476 `print-api-v2` sessions**; **320 rate-limit mentions**, **504 unresolved-thread mentions**, **130 `@coderabbitai` pings**, **70 `BLOCKED_UNREVIEWED`/`READY_UNREVIEWED` states**. Top impacted sessions spent **44h–599h** open (`b39e11d6`: 154h, 17 rate-limit hits, 22 pings; `8d16acc4`: 253h, $179, 21 pings; `12b5f28d`: 599h, 26 pings).
- **Local `coderabbit` CLI:** **249 actual `coderabbit review` runs across 119 sessions** (~2.1/session), **197.5 minutes total** (~3.3h/mo), **p90 = 273.7s (4.6m), max = 600s (10m)**, with **152/249 run foreground**. Outcome breakdown in responses: **59 sessions caught real findings (84×)**, 74 sessions clean (`0 findings`), **33 sessions hit infra/CLI/websocket/sandbox errors**, **20 sessions hit rate limits** (plus Guard-1 rejections on `$(git merge-base ...)` and stale `/nix/store` / missing `direnv` PATH). Separate quota pool from the GitHub PR bot — **high signal when working, only painful due to serial execution & missing wrapper tooling.**

### Real GitHub PR Failure Modes Observed
1. **Immediate quota exhaustion + premature re-pinging (`PR #4329`, 2026-12-02):** Marked ready at `10:04:09Z` → immediately rate-limited by CodeRabbit. Only **6 minutes later (`10:10:12Z`)**, session posted `@coderabbitai review` → immediately rejected (`Action not completed: Review rate limited`). Meanwhile, `dev_scripts/prwatch/verdict.go:67-68` enforces **`UnansweredPingWindow = 45m`** and **`PersistentLimitGrace = 2h`**, stranding sessions for 45m–2h per rate-limited PR.
2. **Unwrapped, foreground local `coderabbit` CLI runs (`watch-pr:246`, `review-swarm:89`, `open-pr:53`):** 152/249 runs ran foreground (p90 4.6m, max 10m), hand-rolling fragile `direnv exec . coderabbit review ... "$(git merge-base ...)"` commands that trip Guard 1, fail on sandbox websockets (33 sessions), or stall on rate limits (20 sessions) instead of running once in parallel and skipping gracefully on error.
3. **`request_changes_workflow: true` + `profile: assertive` deadlocks (`PR #4310`, `PR #4306`):**
   - In `#4310`, assertive mode flagged minor BDD subtest naming (`odin/bdd/curator-reads.md`) and issued `CHANGES_REQUESTED`. After fixing and pushing (`c5d3cde`), CodeRabbit edited its comment to `✅ Addressed in commit c5d3cde` **without resolving the thread or dismissing `CHANGES_REQUESTED`**.
   - Even after all threads are manually resolved, `prwatch/verdict.go:127-128` stays stuck in `FEEDBACK_PENDING` until a separate top-level `@coderabbitai resolve` comment is posted (or a full incremental `@coderabbitai review` burns another quota slot!).
   - In `#4306`, **38/38 CI checks passed**, and 1 architectural tradeoff discussion kept `CHANGES_REQUESTED` blocking merge.
4. **Two `prwatch` detection bugs:**
   - `github.go:122` (`isFinishedReview`): treats any `COMMENTED` review with `rv.Body == ""` as a thread reply — so **clean comment-less CodeRabbit reviews** stay stuck in `BLOCKED_UNREVIEWED` forever (`papercuts` L89).
   - **Size-skipped PRs (`PR #4315`, 244 files > 150 limit):** CodeRabbit skips review completely, but `prwatch` does not recognize the skip notice and stays `BLOCKED_UNREVIEWED`.
5. **Quota wasted on non-code files (`.coderabbit.yaml:48-55`) + Copilot noise:** `path_filters` doesn't exclude `**/bdd/**`, `docs/**`, `.agents/**`, `go.sum`, `go.work.sum`, `*.lock`, `**/testdata/**`, or snapshots — burning per-file review budget and triggering the 150-file skip limit (`#4315`). Meanwhile Copilot PR review fails with *"insufficient remaining quota"* on every PR (`#4329`, `#4310`), creating spurious T3 watch wakeups.

### Source-Level Fixes for CodeRabbit (`print-api-v2`)

| # | Target | Fix | Impact |
|---|---|---|---|
| **CR1** | New `dev_scripts/coderabbit-local.sh` + `.agents/skills/{review-swarm,open-pr,watch-pr}` | **Keep local `coderabbit` CLI (separate quota pool, caught real findings in 59 sessions!), but wrap it cleanly and run in parallel:** build `dev_scripts/coderabbit-local.sh` that (a) resolves `git merge-base HEAD origin/master` internally (fixes Guard-1 blocks), (b) checks `coderabbit` in PATH/direnv, (c) caps runtime at `timeout 240` (4m), (d) **never blocks** — on rate-limit, websocket/auth error, timeout, or missing binary (teammate-safe!) prints `CODERABBIT_SKIPPED: <reason>` and exits cleanly without retries. Launch **once in parallel with the local council / final pre-PR gate** (zero added wall-clock time; triage alongside council in 1 fix batch before `open-pr`). On PR feedback rounds, only re-run on substantive reworks (≥50L). | Keeps real pre-PR catches, eliminates ~3h/mo serial waits, Guard-1/websocket/rate-limit retries & stays 100% teammate-safe |
| **CR2** | `.coderabbit.yaml` | (a) Change `profile: assertive` → **`profile: chill`** (stops minor/nitpick `CHANGES_REQUESTED` churn while keeping real bug/security findings); (b) set **`request_changes_workflow: false`** (or keep `fail_commit_status: false` when rate-limited, relying on `prwatch` + local council instead of letting a rate-limited bot hard-block PRs); (c) expand **`path_filters`** to ignore `go.sum`, `go.work.sum`, `**/*.lock`, `docs/**`, `.agents/**`, `**/testdata/**`, `**/snapshots/**` (dramatically cuts per-file quota usage & avoids the 150-file skip wall); (d) disable auto-requested Copilot PR reviewer in repo/org settings (quota already exhausted, only generates wakeup noise). | Cuts CodeRabbit quota exhaustion by **50–70%** + eliminates nitpick `CHANGES_REQUESTED` deadlocks |
| **CR3** | `dev_scripts/prwatch/{verdict.go,github.go,ledger.go}` | (a) **Fix `isFinishedReview` (`github.go:122`)** so clean comment-less CodeRabbit head reviews count as `ReviewedHead = true`; (b) **detect CodeRabbit size-skip notices** (`#4315`) and return `READY_UNREVIEWED` immediately instead of looping; (c) **lower `UnansweredPingWindow` `45m` → `15m` and `PersistentLimitGrace` `2h` → `30m`** (once CI is green + local council passed, don't burn 2 hours waiting on an exhausted bot — hand to human as `READY_UNREVIEWED`!); (d) **auto-resolve addressed threads + post `@coderabbitai resolve`** in one step inside `prwatch` (and detect `✅ Addressed in commit <sha>` / `✅ Confirmed as addressed`) so fixes don't stall waiting on manual thread resolution + re-review. | Eliminates 45m–2h rate-limit stalls, infinite `BLOCKED_UNREVIEWED` loops, and post-fix resolution deadlocks |
| **CR4** | `dev_scripts/prwatch/ledger.go` + `watch-pr/SKILL.md` | **Enforce `prwatch ping` (never raw `@coderabbitai review`)** and parse CodeRabbit's `rate limited` notice even without a countdown (defaulting to a 30m backoff) so agents stop burning pings 6 minutes after a rate-limit (`#4329`). | Stops wasted rate-limit pings & wake loops |
