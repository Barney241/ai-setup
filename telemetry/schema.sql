CREATE DATABASE IF NOT EXISTS ai;

CREATE OR REPLACE VIEW ai.events AS
SELECT
    Timestamp AS ts,
    ResourceAttributes['host.name'] AS host,
    multiIf(ServiceName LIKE 'codex%', 'codex', ServiceName = 'antigravity', 'antigravity', 'claude') AS agent,
    if(ServiceName LIKE 'codex%', LogAttributes['conversation.id'], LogAttributes['session.id']) AS session_id,
    LogAttributes['user.email'] AS account,
    if(Body != '', Body, LogAttributes['event.name']) AS event,
    LogAttributes AS attrs
FROM otel.otel_logs
WHERE ServiceName = 'claude-code' OR ServiceName LIKE 'codex%' OR ServiceName = 'antigravity';

CREATE OR REPLACE VIEW ai.ci_runs AS
SELECT
    Timestamp AS ts,
    ResourceAttributes['host.name'] AS host,
    LogAttributes['run_id'] AS run_id,
    LogAttributes['job_run_id'] AS job_run_id,
    LogAttributes['parent_run_id'] AS parent_run_id,
    toUInt32OrZero(LogAttributes['depth']) AS depth,
    LogAttributes['project'] AS project,
    LogAttributes['job'] AS job,
    LogAttributes['step'] AS step,
    LogAttributes['phase'] AS phase,
    LogAttributes['outcome'] AS outcome,
    toInt32OrNull(LogAttributes['exit_code']) AS exit_code,
    toInt32OrNull(LogAttributes['signal']) AS signal,
    toFloat64OrNull(LogAttributes['queue_seconds']) AS queue_seconds,
    toFloat64OrNull(LogAttributes['elapsed_seconds']) AS elapsed_seconds,
    toFloat64OrNull(LogAttributes['cpu_user_seconds']) AS cpu_user_seconds,
    toFloat64OrNull(LogAttributes['cpu_system_seconds']) AS cpu_system_seconds,
    toUInt64OrNull(LogAttributes['tree_rss_peak_bytes']) AS tree_rss_peak_bytes,
    toUInt64OrNull(LogAttributes['max_process_rss_bytes']) AS max_process_rss_bytes,
    toUInt64OrNull(LogAttributes['read_bytes']) AS read_bytes,
    toUInt64OrNull(LogAttributes['write_bytes']) AS write_bytes,
    LogAttributes['cpu_limit_state'] AS cpu_limit_state,
    toFloat64OrNull(LogAttributes['cpu_limit_cores']) AS cpu_limit_cores,
    LogAttributes['memory_limit_state'] AS memory_limit_state,
    toUInt64OrNull(LogAttributes['memory_limit_bytes']) AS memory_limit_bytes,
    toUInt32OrNull(LogAttributes['cpus_available']) AS cpus_available,
    LogAttributes['unavailable'] AS unavailable
FROM otel.otel_logs
WHERE ServiceName = 'ai-setup' AND Body = 'ci_run' AND LogAttributes['schema'] = '1'
ORDER BY Timestamp
LIMIT 1 BY run_id;

CREATE TABLE IF NOT EXISTS ai.model_pricing
(
    model String,
    input_per_m Float64,
    cached_per_m Float64,
    cache_write_per_m Float64,
    output_per_m Float64,
    source String,
    updated_at DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY model;

CREATE OR REPLACE VIEW ai.model_pricing_latest AS
SELECT
    model,
    argMax(input_per_m, updated_at) AS input_per_m,
    argMax(cached_per_m, updated_at) AS cached_per_m,
    argMax(cache_write_per_m, updated_at) AS cache_write_per_m,
    argMax(output_per_m, updated_at) AS output_per_m
FROM ai.model_pricing
GROUP BY model;

CREATE TABLE IF NOT EXISTS ai.migrations
(
    name String,
    applied_at DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(applied_at)
ORDER BY name;

CREATE TABLE IF NOT EXISTS ai.event_log
(
    ts DateTime64(9) CODEC(Delta, ZSTD(1)),
    ingested_at DateTime DEFAULT now() CODEC(Delta, ZSTD(1)),
    event LowCardinality(String),
    host LowCardinality(String),
    agent LowCardinality(String),
    session_id String CODEC(ZSTD(1)),
    account LowCardinality(String),
    origin LowCardinality(String),
    model LowCardinality(String),
    source LowCardinality(String),
    kind LowCardinality(String),
    name LowCardinality(String),
    success Bool,
    input_tokens UInt64,
    cached_tokens UInt64,
    cache_write_tokens UInt64,
    output_tokens UInt64,
    raw_cost_usd Nullable(Float64),
    ttft_ms UInt64,
    duration_ms UInt64,
    prompt_length UInt64,
    tool_use_id String CODEC(ZSTD(1)),
    error_type LowCardinality(String),
    error String CODEC(ZSTD(3)),
    input String CODEC(ZSTD(3)),
    output String CODEC(ZSTD(3)),
    text String CODEC(ZSTD(3)),
    command String CODEC(ZSTD(3)),
    project LowCardinality(String),
    branch String CODEC(ZSTD(1)),
    t3_thread_id String CODEC(ZSTD(1)),
    t3_title String CODEC(ZSTD(3)),
    INDEX session_idx session_id TYPE bloom_filter(0.01) GRANULARITY 1,
    INDEX ingested_idx ingested_at TYPE minmax GRANULARITY 1
)
ENGINE = MergeTree
PARTITION BY toMonday(ts)
ORDER BY (event, ts)
TTL toDateTime(ts) + toIntervalDay(90)
SETTINGS ttl_only_drop_parts = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.event_log_mv TO ai.event_log AS
SELECT
    Timestamp AS ts,
    if(Body != '', Body, LogAttributes['event.name']) AS event,
    ResourceAttributes['host.name'] AS host,
    multiIf(ServiceName LIKE 'codex%', 'codex', ServiceName = 'antigravity', 'antigravity', ServiceName = 'ai-setup', 'ai-setup', 'claude') AS agent,
    if(ServiceName LIKE 'codex%', LogAttributes['conversation.id'], LogAttributes['session.id']) AS session_id,
    LogAttributes['user.email'] AS account,
    if(LogAttributes['origin'] = 'backfill', 'backfill', 'live') AS origin,
    LogAttributes['model'] AS model,
    multiIf(
        ServiceName LIKE 'codex%', LogAttributes['originator'],
        LogAttributes['query_source'] != '', LogAttributes['query_source'],
        LogAttributes['skill.source'] != '', LogAttributes['skill.source'],
        LogAttributes['source']
    ) AS source,
    multiIf(
        LogAttributes['event.kind'] != '', LogAttributes['event.kind'],
        LogAttributes['decision'] != '', LogAttributes['decision'],
        LogAttributes['invocation_trigger']
    ) AS kind,
    multiIf(
        LogAttributes['tool_name'] = 'mcp_tool',
        concat('mcp__', JSONExtractString(LogAttributes['tool_parameters'], 'mcp_server_name'), '__', JSONExtractString(LogAttributes['tool_parameters'], 'mcp_tool_name')),
        LogAttributes['tool_name'] != '', LogAttributes['tool_name'],
        LogAttributes['skill.name'] != '', LogAttributes['skill.name'],
        LogAttributes['hook']
    ) AS name,
    LogAttributes['success'] = 'true' AS success,
    if(
        ServiceName LIKE 'codex%',
        toUInt64(greatest(toInt64OrZero(LogAttributes['input_token_count']) - toInt64OrZero(LogAttributes['cached_token_count']), 0)),
        toUInt64OrZero(LogAttributes['input_tokens'])
    ) AS input_tokens,
    toUInt64OrZero(if(ServiceName LIKE 'codex%', LogAttributes['cached_token_count'], LogAttributes['cache_read_tokens'])) AS cached_tokens,
    toUInt64OrZero(if(ServiceName LIKE 'codex%', LogAttributes['cache_write_token_count'], LogAttributes['cache_creation_tokens'])) AS cache_write_tokens,
    toUInt64OrZero(if(ServiceName LIKE 'codex%', LogAttributes['output_token_count'], LogAttributes['output_tokens'])) AS output_tokens,
    if(ServiceName = 'claude-code', toFloat64OrNull(LogAttributes['cost_usd']), CAST(NULL, 'Nullable(Float64)')) AS raw_cost_usd,
    toUInt64OrZero(LogAttributes['ttft_ms']) AS ttft_ms,
    toUInt64OrZero(LogAttributes['duration_ms']) AS duration_ms,
    toUInt64OrZero(LogAttributes['prompt_length']) AS prompt_length,
    LogAttributes['tool_use_id'] AS tool_use_id,
    LogAttributes['error_type'] AS error_type,
    LogAttributes['error'] AS error,
    if(event = 'codex.tool_result', LogAttributes['arguments'], LogAttributes['tool_input']) AS input,
    LogAttributes['output'] AS output,
    multiIf(
        event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt'), LogAttributes['prompt'],
        event IN ('claude_code.assistant_response', 'antigravity.assistant_response'), LogAttributes['response'],
        event IN ('claude_code.api_error', 'antigravity.api_error'),
        toJSONString(mapFilter((key, value) -> key NOT IN ('user.email', 'user.id', 'user.account_id', 'user.account_uuid', 'organization.id'), LogAttributes)),
        event = 'hook_block', LogAttributes['reason'],
        ''
    ) AS text,
    multiIf(
        event = 'tool_failure', LogAttributes['command'],
        event = 'claude_code.tool_decision', JSONExtractString(LogAttributes['tool_parameters'], 'full_command'),
        ''
    ) AS command,
    LogAttributes['project'] AS project,
    LogAttributes['branch'] AS branch,
    LogAttributes['t3_thread_id'] AS t3_thread_id,
    LogAttributes['t3_title'] AS t3_title
FROM otel.otel_logs
WHERE (
        ServiceName IN ('claude-code', 'antigravity')
        OR ServiceName LIKE 'codex%'
        OR (ServiceName = 'ai-setup' AND Body IN ('session_context', 'hook_block', 'tool_failure'))
    )
    AND NOT (LogAttributes['event.name'] = 'codex.sse_event' AND LogAttributes['event.kind'] != 'response.completed');

CREATE TABLE IF NOT EXISTS ai.timing_log
(
    ts DateTime64(9) CODEC(Delta, ZSTD(1)),
    ingested_at DateTime DEFAULT now() CODEC(Delta, ZSTD(1)),
    host LowCardinality(String),
    session_id String CODEC(ZSTD(1)),
    account LowCardinality(String),
    phase LowCardinality(String),
    name LowCardinality(String),
    duration_ms UInt64,
    INDEX session_idx session_id TYPE bloom_filter(0.01) GRANULARITY 1
)
ENGINE = MergeTree
PARTITION BY toMonday(ts)
ORDER BY (phase, ts)
TTL toDateTime(ts) + toIntervalDay(90)
SETTINGS ttl_only_drop_parts = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.timing_log_mv TO ai.timing_log AS
SELECT
    Timestamp AS ts,
    ResourceAttributes['host.name'] AS host,
    SpanAttributes['session.id'] AS session_id,
    SpanAttributes['user.email'] AS account,
    if(SpanName = 'claude_code.llm_request', 'model', 'permission_wait') AS phase,
    if(SpanName = 'claude_code.llm_request', SpanAttributes['model'], concat(SpanAttributes['source'], ':', SpanAttributes['decision'])) AS name,
    toUInt64(Duration / 1000000) AS duration_ms
FROM otel.otel_traces
WHERE SpanName IN ('claude_code.llm_request', 'claude_code.tool.blocked_on_user');

CREATE TABLE IF NOT EXISTS ai.outcome_log
(
    ts DateTime64(9) CODEC(Delta, ZSTD(1)),
    ingested_at DateTime DEFAULT now() CODEC(Delta, ZSTD(1)),
    host LowCardinality(String),
    session_id String CODEC(ZSTD(1)),
    account LowCardinality(String),
    metric LowCardinality(String),
    value Float64,
    INDEX session_idx session_id TYPE bloom_filter(0.01) GRANULARITY 1
)
ENGINE = MergeTree
PARTITION BY toMonday(ts)
ORDER BY (metric, ts)
TTL toDateTime(ts) + toIntervalDay(90)
SETTINGS ttl_only_drop_parts = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.outcome_log_mv TO ai.outcome_log AS
SELECT
    TimeUnix AS ts,
    ResourceAttributes['host.name'] AS host,
    Attributes['session.id'] AS session_id,
    Attributes['user.email'] AS account,
    MetricName AS metric,
    Value AS value
FROM otel.otel_metrics_sum
WHERE ServiceName = 'claude-code'
    AND MetricName IN ('claude_code.commit.count', 'claude_code.pull_request.count', 'claude_code.lines_of_code.count');

CREATE OR REPLACE VIEW ai.activity AS
SELECT ts, ingested_at, host, agent, session_id, account, origin, event, name, success
FROM ai.event_log
WHERE agent != 'ai-setup';

CREATE OR REPLACE VIEW ai.requests AS
SELECT
    req.ts AS ts,
    req.host AS host,
    req.agent AS agent,
    req.session_id AS session_id,
    req.account AS account,
    req.model AS model,
    req.source AS source,
    req.input_tokens AS input_tokens,
    req.cached_tokens AS cached_tokens,
    req.cache_write_tokens AS cache_write_tokens,
    req.output_tokens AS output_tokens,
    coalesce(
        req.raw_cost_usd,
        if(
            mp.input_per_m > 0 OR mp.output_per_m > 0,
            (
                req.input_tokens * mp.input_per_m
                + req.cached_tokens * mp.cached_per_m
                + req.cache_write_tokens * mp.cache_write_per_m
                + req.output_tokens * mp.output_per_m
            ) / 1000000.0,
            CAST(NULL, 'Nullable(Float64)')
        )
    ) AS cost_usd,
    req.ttft_ms AS ttft_ms,
    req.duration_ms AS duration_ms,
    req.origin AS origin
FROM
(
    SELECT
        ts, host, agent, session_id, account, origin, model, source,
        input_tokens, cached_tokens, cache_write_tokens, output_tokens, raw_cost_usd, ttft_ms,
        if(agent = 'codex', toUInt64(0), duration_ms) AS duration_ms
    FROM ai.event_log
    WHERE event IN ('claude_code.api_request', 'codex.sse_event', 'antigravity.api_request')
        AND NOT (event = 'codex.sse_event' AND kind != 'response.completed')
        AND NOT (event = 'antigravity.api_request' AND model = '' AND input_tokens + output_tokens + cached_tokens = 0)
) AS req
LEFT JOIN ai.model_pricing_latest AS mp
    ON replaceRegexpOne(lower(req.model), '-(high|medium|low|minimal|xhigh)$', '') = mp.model;

CREATE OR REPLACE VIEW ai.prompts AS
SELECT ts, host, agent, session_id, account, text AS prompt, prompt_length
FROM ai.event_log
WHERE event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt');

CREATE OR REPLACE VIEW ai.responses AS
SELECT ts, host, agent, session_id, account, model, text AS response
FROM ai.event_log
WHERE event IN ('claude_code.assistant_response', 'antigravity.assistant_response');

CREATE OR REPLACE VIEW ai.tools AS
SELECT
    ts, host, agent, session_id, account,
    name AS tool,
    success,
    duration_ms,
    input,
    output,
    tool_use_id,
    error_type,
    error
FROM ai.event_log
WHERE event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result');

CREATE OR REPLACE VIEW ai.decisions AS
SELECT ts, host, agent, session_id, account, name AS tool, kind AS decision, source, command
FROM ai.event_log
WHERE event = 'claude_code.tool_decision';

CREATE OR REPLACE VIEW ai.hook_blocks AS
SELECT ts, host, session_id, name AS hook, text AS reason
FROM ai.event_log
WHERE event = 'hook_block';

CREATE OR REPLACE VIEW ai.skills AS
SELECT ts, host, agent, session_id, account, name AS skill, source, kind AS trigger
FROM ai.event_log
WHERE event = 'claude_code.skill_activated';

CREATE OR REPLACE VIEW ai.api_errors AS
SELECT ts, host, agent, session_id, account, model, text AS detail
FROM ai.event_log
WHERE event IN ('claude_code.api_error', 'antigravity.api_error');

CREATE OR REPLACE VIEW ai.timings AS
SELECT
    ts, host, agent, session_id, account,
    'tool' AS phase,
    tool AS name,
    substring(input, 1, 500) AS detail,
    duration_ms
FROM ai.tools
WHERE NOT (agent = 'codex' AND tool = 'exec')
UNION ALL
SELECT
    ts, host,
    'claude' AS agent,
    session_id, account, phase, name,
    '' AS detail,
    duration_ms
FROM ai.timing_log;

CREATE OR REPLACE VIEW ai.session_context AS
SELECT
    session_id,
    coalesce(
        nullIf(argMaxIf(raw_project, ts, raw_branch != ''), ''),
        nullIf(argMaxIf(raw_project, ts, reported AND raw_project != '' AND NOT match(raw_project, '^(t3-[0-9a-f]{8}|claude-[0-9]+|tmp[A-Za-z0-9_]+|logs|opus(-[ab])?|[0-9a-f]{8})$')), ''),
        nullIf(argMaxIf(raw_project, ts, reported AND raw_project != ''), ''),
        nullIf(argMaxIf(raw_project, ts, raw_project != '' AND NOT match(raw_project, '^(t3-[0-9a-f]{8}|claude-[0-9]+|tmp[A-Za-z0-9_]+|logs|opus(-[ab])?|[0-9a-f]{8})$')), ''),
        argMax(raw_project, ts)
    ) AS project,
    argMaxIf(raw_branch, ts, raw_branch != '') AS branch,
    argMaxIf(raw_t3_thread_id, ts, raw_t3_thread_id != '') AS t3_thread_id,
    argMaxIf(raw_t3_title, ts, raw_t3_title != '') AS t3_title
FROM
(
    SELECT
        ts,
        session_id,
        toString(project) AS raw_project,
        branch AS raw_branch,
        t3_thread_id AS raw_t3_thread_id,
        t3_title AS raw_t3_title,
        true AS reported
    FROM ai.event_log
    WHERE event = 'session_context'
    UNION ALL
    SELECT
        ts,
        session_id,
        multiIf(
            extract(workdir, '/[.]t3/worktrees/([^/]+)/') != '', extract(workdir, '/[.]t3/worktrees/([^/]+)/'),
            extract(workdir, '/([^/]+)/[.]claude/worktrees/') != '', extract(workdir, '/([^/]+)/[.]claude/worktrees/'),
            match(workdir, '^(/tmp|/var/tmp)(/|$)|/[.]t3/scratch(/|$)'), '',
            splitByChar('/', trimRight(workdir, '/'))[-1]
        ) AS raw_project,
        '' AS raw_branch,
        '' AS raw_t3_thread_id,
        '' AS raw_t3_title,
        false AS reported
    FROM
    (
        SELECT ts, session_id, JSONExtractString(input, 'workdir') AS workdir
        FROM ai.event_log
        WHERE event = 'codex.tool_result'
    )
    WHERE workdir != ''
)
GROUP BY session_id;

CREATE OR REPLACE VIEW ai.sessions AS
SELECT
    session_id,
    any(agent) AS agent,
    any(host) AS host,
    any(account) AS account,
    min(ts) AS started,
    max(ts) AS ended,
    countIf(event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt')) AS prompts,
    countIf(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result')) AS tool_calls,
    countIf(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND NOT success) AS tool_failures
FROM ai.activity
WHERE session_id != ''
GROUP BY session_id;

CREATE OR REPLACE VIEW ai.session_markers AS
SELECT
    session_id,
    minIf(ts, kind = 'edit') AS t_edit,
    minIf(ts, kind = 'review') AS t_review,
    minIf(ts, kind = 'pr') AS t_pr,
    arrayMin(arrayFilter(x -> t_pr > toDateTime(0) AND x > t_pr, groupArrayIf(ts, kind = 'human_prompt'))) AS t_follow_up
FROM
(
    SELECT
        session_id,
        ts,
        multiIf(
            tool IN ('Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'apply_patch'), 'edit',
            (tool IN ('Bash', 'exec_command', 'run_command') AND positionCaseInsensitive(input, 'gh pr create') > 0)
                OR tool IN ('pull_request_create', 'mcp__t3-code__pull_request_create', 'watch_pull_request', 'mcp__t3-code__watch_pull_request')
                OR (tool = 'Skill' AND (positionCaseInsensitive(input, 'open-pr') > 0 OR positionCaseInsensitive(input, 'watch-pr') > 0 OR positionCaseInsensitive(input, 'file-pr') > 0 OR positionCaseInsensitive(input, 'babysit-pr') > 0)), 'pr',
            (tool = 'Skill' AND (positionCaseInsensitive(input, 'review') > 0 OR positionCaseInsensitive(input, 'sol-loop') > 0 OR positionCaseInsensitive(input, 'council') > 0))
                OR (tool IN ('Bash', 'exec_command', 'run_command') AND (positionCaseInsensitive(input, 'coderabbit') > 0 OR match(input, 'cr\\s+review')))
                OR (tool IN ('Agent', 'delegate_task') AND positionCaseInsensitive(input, 'review') > 0), 'review',
            ''
        ) AS kind
    FROM ai.tools
    UNION ALL
    SELECT
        session_id,
        ts,
        multiIf(
            skill IN ('open-pr', 'watch-pr', 'file-pr', 'babysit-pr', 'babysit-prs'), 'pr',
            skill IN ('review-swarm', 'sol-loop', 'council', 'precision-review', 'review-pr', 'review'), 'review',
            ''
        ) AS kind
    FROM ai.skills
    UNION ALL
    SELECT session_id, ts, 'human_prompt' AS kind
    FROM ai.prompts
    WHERE prompt != '' AND NOT startsWith(prompt, '[T3 Code:') AND NOT startsWith(prompt, '<')
)
WHERE kind != ''
GROUP BY session_id;

CREATE TABLE IF NOT EXISTS ai.session_rollup
(
    session_id String,
    agent LowCardinality(String),
    host LowCardinality(String),
    account LowCardinality(String),
    project LowCardinality(String),
    branch String,
    t3_title String,
    task String,
    started DateTime64(9),
    ended DateTime64(9),
    prompts UInt64,
    tool_calls UInt64,
    tool_failures UInt64,
    requests UInt64,
    input_tokens UInt64,
    cached_tokens UInt64,
    cache_write_tokens UInt64,
    output_tokens UInt64,
    total_tokens UInt64,
    api_usd Nullable(Float64),
    init_tokens UInt64,
    tool_minutes Float64,
    top_phase LowCardinality(String),
    api_errors UInt64,
    commits Float64,
    pull_requests Float64,
    lines_changed Float64,
    refreshed_at DateTime
)
ENGINE = ReplacingMergeTree(refreshed_at)
ORDER BY session_id;

CREATE OR REPLACE VIEW ai.session_rollup_source AS
WITH
recent AS
(
    SELECT DISTINCT session_id
    FROM
    (
        SELECT session_id FROM ai.event_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
        UNION ALL
        SELECT session_id FROM ai.timing_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
        UNION ALL
        SELECT session_id FROM ai.outcome_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
    )
    WHERE session_id != ''
),
partly_expired AS
(
    SELECT r.session_id AS session_id
    FROM ai.session_rollup AS r FINAL
    INNER JOIN
    (
        SELECT session_id, min(ts) AS first_detail
        FROM ai.activity
        WHERE session_id IN (SELECT session_id FROM recent)
        GROUP BY session_id
    ) AS d ON d.session_id = r.session_id
    WHERE r.started < d.first_detail - toIntervalMinute(1)
),
touched AS
(
    SELECT session_id
    FROM recent
    WHERE session_id NOT IN (SELECT session_id FROM partly_expired)
)
SELECT
    s.session_id AS session_id,
    s.agent AS agent,
    s.host AS host,
    s.account AS account,
    multiIf(
        r.requests = 0 AND s.prompts = 0 AND c.project = '', 'no-requests',
        r.approval_review_only, 'side-call',
        s.prompts <= 1 AND s.tool_calls = 0 AND match(p.task, '^(Predict the next message the user will send|You generate concise git branch names|Generate a title that will help the user recognize|Reply with OK only[.]$)'), 'side-call',
        c.project = '', 'unattributed',
        c.project
    ) AS project,
    c.branch AS branch,
    c.t3_title AS t3_title,
    p.task AS task,
    s.started AS started,
    s.ended AS ended,
    s.prompts AS prompts,
    s.tool_calls AS tool_calls,
    s.tool_failures AS tool_failures,
    r.requests AS requests,
    r.session_input AS input_tokens,
    r.session_cached AS cached_tokens,
    r.session_cache_write AS cache_write_tokens,
    r.session_output AS output_tokens,
    r.session_input + r.session_cached + r.session_cache_write + r.session_output AS total_tokens,
    r.api_usd AS api_usd,
    r.init_tokens AS init_tokens,
    t.tool_minutes AS tool_minutes,
    ph.top_phase AS top_phase,
    e.api_errors AS api_errors,
    o.commits AS commits,
    o.pull_requests AS pull_requests,
    o.lines_changed AS lines_changed,
    now() AS refreshed_at
FROM
(
    SELECT
        session_id,
        any(agent) AS agent,
        any(host) AS host,
        anyIf(account, account != '') AS account,
        min(ts) AS started,
        max(ts) AS ended,
        countIf(event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt')) AS prompts,
        countIf(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result')) AS tool_calls,
        countIf(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND NOT success) AS tool_failures
    FROM ai.activity
    WHERE session_id IN touched
    GROUP BY session_id
) AS s
LEFT JOIN
(
    SELECT session_id, project, branch, t3_title
    FROM ai.session_context
    WHERE session_id IN touched
) AS c ON s.session_id = c.session_id
LEFT JOIN
(
    SELECT session_id, argMin(substring(replaceRegexpAll(prompt, '[[:space:]]+', ' '), 1, 100), ts) AS task
    FROM ai.prompts
    WHERE session_id IN touched
    GROUP BY session_id
) AS p ON s.session_id = p.session_id
LEFT JOIN
(
    SELECT
        session_id,
        count() AS requests,
        sum(input_tokens) AS session_input,
        sum(cached_tokens) AS session_cached,
        sum(cache_write_tokens) AS session_cache_write,
        sum(output_tokens) AS session_output,
        sum(cost_usd) AS api_usd,
        countIf(model = 'codex-auto-review') = count() AS approval_review_only,
        argMinIf(
            input_tokens + cached_tokens + cache_write_tokens,
            ts,
            (source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity') OR source LIKE 'repl_main_thread:%')
                AND input_tokens + cached_tokens + cache_write_tokens >= 5000
        ) AS init_tokens
    FROM ai.requests
    WHERE session_id IN touched
    GROUP BY session_id
) AS r ON s.session_id = r.session_id
LEFT JOIN
(
    SELECT session_id, sum(duration_ms) / 60000 AS tool_minutes
    FROM ai.tools
    WHERE session_id IN touched AND NOT (agent = 'codex' AND tool = 'exec')
    GROUP BY session_id
) AS t ON s.session_id = t.session_id
LEFT JOIN
(
    SELECT session_id, argMax(phase, phase_weight) AS top_phase
    FROM
    (
        SELECT
            q.session_id AS session_id,
            multiIf(
                q.source = 'compact', 'compaction',
                m.t_follow_up > toDateTime(0) AND q.ts >= m.t_follow_up, 'follow_up',
                m.t_pr > toDateTime(0) AND q.ts >= m.t_pr, 'post_pr',
                m.t_review > toDateTime(0) AND q.ts >= m.t_review, 'review',
                m.t_edit > toDateTime(0) AND q.ts >= m.t_edit, 'build',
                m.t_edit > toDateTime(0) AND q.ts < m.t_edit, 'explore',
                'qa_only'
            ) AS phase,
            if(sum(q.cost_usd) > 0, sum(q.cost_usd), toFloat64(sum(q.input_tokens + q.output_tokens + q.cached_tokens + q.cache_write_tokens))) AS phase_weight
        FROM ai.requests AS q
        LEFT JOIN
        (
            SELECT session_id, t_edit, t_review, t_pr, t_follow_up
            FROM ai.session_markers
            WHERE session_id IN touched
        ) AS m ON q.session_id = m.session_id
        WHERE q.session_id IN touched
        GROUP BY session_id, phase
    )
    GROUP BY session_id
) AS ph ON s.session_id = ph.session_id
LEFT JOIN
(
    SELECT session_id, count() AS api_errors
    FROM ai.api_errors
    WHERE session_id IN touched
    GROUP BY session_id
) AS e ON s.session_id = e.session_id
LEFT JOIN
(
    SELECT
        session_id,
        sumIf(value, metric = 'claude_code.commit.count') AS commits,
        sumIf(value, metric = 'claude_code.pull_request.count') AS pull_requests,
        sumIf(value, metric = 'claude_code.lines_of_code.count') AS lines_changed
    FROM ai.outcome_log
    WHERE session_id IN touched
    GROUP BY session_id
) AS o ON s.session_id = o.session_id;

CREATE TABLE IF NOT EXISTS ai.request_daily
(
    day Date,
    session_id String,
    model LowCardinality(String),
    source LowCardinality(String),
    host LowCardinality(String),
    agent LowCardinality(String),
    account LowCardinality(String),
    project LowCardinality(String),
    requests UInt64,
    input_tokens UInt64,
    cached_tokens UInt64,
    cache_write_tokens UInt64,
    output_tokens UInt64,
    api_usd Nullable(Float64),
    duration_ms UInt64,
    ttft_p95 AggregateFunction(quantile(0.95), UInt64),
    refreshed_at DateTime
)
ENGINE = ReplacingMergeTree(refreshed_at)
PARTITION BY toYear(day)
ORDER BY (day, session_id, model, source);

CREATE OR REPLACE VIEW ai.request_daily_source AS
WITH touched AS
(
    SELECT DISTINCT session_id
    FROM ai.event_log
    WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32}) AND session_id != ''
)
SELECT
    toDate(r.ts) AS day,
    r.session_id AS session_id,
    r.model AS model,
    r.source AS source,
    any(r.host) AS host,
    any(r.agent) AS agent,
    anyIf(r.account, r.account != '') AS account,
    if(any(c.project) = '', 'unattributed', any(c.project)) AS project,
    count() AS requests,
    sum(r.input_tokens) AS input_tokens,
    sum(r.cached_tokens) AS cached_tokens,
    sum(r.cache_write_tokens) AS cache_write_tokens,
    sum(r.output_tokens) AS output_tokens,
    sum(r.cost_usd) AS api_usd,
    sum(r.duration_ms) AS duration_ms,
    quantileStateIf(0.95)(r.ttft_ms, r.ttft_ms > 0) AS ttft_p95,
    now() AS refreshed_at
FROM ai.requests AS r
LEFT JOIN
(
    SELECT session_id, project
    FROM ai.session_rollup FINAL
    WHERE session_id IN touched
) AS c ON r.session_id = c.session_id
WHERE r.session_id IN touched
GROUP BY day, session_id, model, source;

CREATE TABLE IF NOT EXISTS ai.session_daily
(
    day Date,
    session_id String,
    host LowCardinality(String),
    agent LowCardinality(String),
    account LowCardinality(String),
    project LowCardinality(String),
    prompts UInt64,
    tool_calls UInt64,
    tool_failures UInt64,
    tool_minutes Float64,
    wait_minutes Float64,
    api_errors UInt64,
    rate_limits UInt64,
    commits Float64,
    pull_requests Float64,
    lines_changed Float64,
    refreshed_at DateTime
)
ENGINE = ReplacingMergeTree(refreshed_at)
PARTITION BY toYear(day)
ORDER BY (day, session_id);

CREATE OR REPLACE VIEW ai.session_daily_source AS
WITH touched AS
(
    SELECT DISTINCT session_id
    FROM
    (
        SELECT session_id FROM ai.event_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
        UNION ALL
        SELECT session_id FROM ai.timing_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
        UNION ALL
        SELECT session_id FROM ai.outcome_log WHERE ingested_at >= now() - toIntervalMinute({window_minutes:UInt32})
    )
    WHERE session_id != ''
)
SELECT
    u.day AS day,
    u.session_id AS session_id,
    anyIf(u.host, u.host != '') AS host,
    anyIf(u.agent, u.agent != '') AS agent,
    anyIf(u.account, u.account != '') AS account,
    if(any(c.project) = '', 'unattributed', any(c.project)) AS project,
    sum(u.prompts) AS prompts,
    sum(u.tool_calls) AS tool_calls,
    sum(u.tool_failures) AS tool_failures,
    sum(u.tool_ms) / 60000 AS tool_minutes,
    sum(u.wait_ms) / 60000 AS wait_minutes,
    sum(u.api_errors) AS api_errors,
    sum(u.rate_limits) AS rate_limits,
    sum(u.commits) AS commits,
    sum(u.pull_requests) AS pull_requests,
    sum(u.lines_changed) AS lines_changed,
    now() AS refreshed_at
FROM
(
    SELECT
        toDate(ts) AS day, session_id, host, agent, account,
        toUInt64(event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt')) AS prompts,
        toUInt64(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND NOT (agent = 'codex' AND name = 'exec')) AS tool_calls,
        toUInt64(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND NOT (agent = 'codex' AND name = 'exec') AND NOT success) AS tool_failures,
        if(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND NOT (agent = 'codex' AND name = 'exec'), duration_ms, 0) AS tool_ms,
        toUInt64(0) AS wait_ms,
        toUInt64(event IN ('claude_code.api_error', 'antigravity.api_error')) AS api_errors,
        toUInt64(
            event IN ('claude_code.api_error', 'antigravity.api_error')
            AND (positionCaseInsensitive(text, 'rate limit') > 0 OR positionCaseInsensitive(text, 'rate_limit') > 0 OR positionCaseInsensitive(text, '429') > 0)
        ) AS rate_limits,
        toFloat64(0) AS commits,
        toFloat64(0) AS pull_requests,
        toFloat64(0) AS lines_changed
    FROM ai.event_log
    WHERE session_id IN touched
        AND agent != 'ai-setup'
        AND event IN (
            'claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt',
            'claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result',
            'claude_code.api_error', 'antigravity.api_error'
        )
    UNION ALL
    SELECT
        toDate(ts) AS day, session_id, host, 'claude' AS agent, account,
        toUInt64(0), toUInt64(0), toUInt64(0), toUInt64(0),
        duration_ms AS wait_ms,
        toUInt64(0), toUInt64(0),
        toFloat64(0), toFloat64(0), toFloat64(0)
    FROM ai.timing_log
    WHERE session_id IN touched AND phase = 'permission_wait' AND name NOT LIKE 'config:%'
    UNION ALL
    SELECT
        toDate(ts) AS day, session_id, host, 'claude' AS agent, account,
        toUInt64(0), toUInt64(0), toUInt64(0), toUInt64(0), toUInt64(0), toUInt64(0), toUInt64(0),
        if(metric = 'claude_code.commit.count', value, 0) AS commits,
        if(metric = 'claude_code.pull_request.count', value, 0) AS pull_requests,
        if(metric = 'claude_code.lines_of_code.count', value, 0) AS lines_changed
    FROM ai.outcome_log
    WHERE session_id IN touched
) AS u
LEFT JOIN
(
    SELECT session_id, project
    FROM ai.session_rollup FINAL
    WHERE session_id IN touched
) AS c ON u.session_id = c.session_id
GROUP BY day, session_id;

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.session_rollup_refresh
REFRESH EVERY 1 MINUTE APPEND TO ai.session_rollup AS
SELECT * FROM ai.session_rollup_source(window_minutes = 120);

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.request_daily_refresh
REFRESH EVERY 1 MINUTE APPEND TO ai.request_daily AS
SELECT * FROM ai.request_daily_source(window_minutes = 120);

CREATE MATERIALIZED VIEW IF NOT EXISTS ai.session_daily_refresh
REFRESH EVERY 1 MINUTE APPEND TO ai.session_daily AS
SELECT * FROM ai.session_daily_source(window_minutes = 120);

CREATE OR REPLACE VIEW ai.tasks AS
SELECT
    session_id, agent, host, account, started, ended, prompts, tool_calls, tool_failures,
    project, branch, t3_title, task, total_tokens, api_usd, tool_minutes,
    requests, input_tokens, cached_tokens, cache_write_tokens, output_tokens,
    init_tokens, top_phase, api_errors, commits, pull_requests, lines_changed
FROM ai.session_rollup FINAL;

CREATE OR REPLACE VIEW ai.soft_failures AS
SELECT
    f.ts AS ts,
    f.host AS host,
    f.session_id AS session_id,
    f.tool_use_id AS tool_use_id,
    f.command AS command,
    f.error AS error,
    c.project AS project,
    c.branch AS branch,
    c.t3_title AS t3_title
FROM ai.event_log AS f
LEFT JOIN ai.session_context AS c ON f.session_id = c.session_id
WHERE f.event = 'tool_failure' AND f.error_type = 'soft_failure';

CREATE OR REPLACE VIEW ai.tool_failures AS
SELECT
    t.ts AS ts,
    t.host AS host,
    t.session_id AS session_id,
    t.tool AS tool,
    t.error_type AS error_type,
    if(f.error != '', f.error, t.error) AS error,
    if(f.command != '', f.command, substring(t.input, 1, 300)) AS command,
    c.project AS project,
    c.branch AS branch,
    c.t3_title AS t3_title
FROM ai.tools AS t
LEFT JOIN
(
    SELECT tool_use_id, any(error) AS error, any(command) AS command
    FROM ai.event_log
    WHERE event = 'tool_failure' AND error_type != 'soft_failure'
    GROUP BY tool_use_id
) AS f ON t.tool_use_id = f.tool_use_id
LEFT JOIN ai.session_context AS c ON t.session_id = c.session_id
WHERE t.agent IN ('claude', 'antigravity') AND NOT t.success;
