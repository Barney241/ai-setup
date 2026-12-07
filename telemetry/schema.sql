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
    req.duration_ms AS duration_ms
FROM
(
    SELECT
        ts, host, agent, session_id, account,
        attrs['model'] AS model,
        attrs['query_source'] AS source,
        toUInt64OrZero(attrs['input_tokens']) AS input_tokens,
        toUInt64OrZero(attrs['cache_read_tokens']) AS cached_tokens,
        toUInt64OrZero(attrs['cache_creation_tokens']) AS cache_write_tokens,
        toUInt64OrZero(attrs['output_tokens']) AS output_tokens,
        toFloat64OrNull(attrs['cost_usd']) AS raw_cost_usd,
        toUInt64OrZero(attrs['ttft_ms']) AS ttft_ms,
        toUInt64OrZero(attrs['duration_ms']) AS duration_ms
    FROM ai.events
    WHERE event = 'claude_code.api_request'
    UNION ALL
    SELECT
        ts, host, agent, session_id, account,
        attrs['model'] AS model,
        attrs['originator'] AS source,
        toUInt64(greatest(toInt64OrZero(attrs['input_token_count']) - toInt64OrZero(attrs['cached_token_count']), 0)) AS input_tokens,
        toUInt64OrZero(attrs['cached_token_count']) AS cached_tokens,
        toUInt64OrZero(attrs['cache_write_token_count']) AS cache_write_tokens,
        toUInt64OrZero(attrs['output_token_count']) AS output_tokens,
        CAST(NULL, 'Nullable(Float64)') AS raw_cost_usd,
        toUInt64OrZero(attrs['ttft_ms']) AS ttft_ms,
        toUInt64(0) AS duration_ms
    FROM ai.events
    WHERE event = 'codex.sse_event' AND attrs['event.kind'] = 'response.completed'
    UNION ALL
    SELECT
        ts, host, agent, session_id, account,
        attrs['model'] AS model,
        attrs['query_source'] AS source,
        toUInt64OrZero(attrs['input_tokens']) AS input_tokens,
        toUInt64OrZero(attrs['cache_read_tokens']) AS cached_tokens,
        toUInt64OrZero(attrs['cache_creation_tokens']) AS cache_write_tokens,
        toUInt64OrZero(attrs['output_tokens']) AS output_tokens,
        CAST(NULL, 'Nullable(Float64)') AS raw_cost_usd,
        toUInt64OrZero(attrs['ttft_ms']) AS ttft_ms,
        toUInt64OrZero(attrs['duration_ms']) AS duration_ms
    FROM ai.events
    WHERE event = 'antigravity.api_request'
      AND (attrs['model'] != '' OR toUInt64OrZero(attrs['input_tokens']) + toUInt64OrZero(attrs['output_tokens']) + toUInt64OrZero(attrs['cache_read_tokens']) > 0)
) AS req
LEFT JOIN ai.model_pricing_latest AS mp
    ON replaceRegexpOne(lower(req.model), '-(high|medium|low|minimal|xhigh)$', '') = mp.model;

CREATE OR REPLACE VIEW ai.prompts AS
SELECT
    ts, host, agent, session_id, account,
    attrs['prompt'] AS prompt,
    toUInt64OrZero(attrs['prompt_length']) AS prompt_length
FROM ai.events
WHERE event IN ('claude_code.user_prompt', 'codex.user_prompt', 'antigravity.user_prompt');

CREATE OR REPLACE VIEW ai.responses AS
SELECT
    ts, host, agent, session_id, account,
    attrs['model'] AS model,
    attrs['response'] AS response
FROM ai.events
WHERE event IN ('claude_code.assistant_response', 'antigravity.assistant_response');

CREATE OR REPLACE VIEW ai.tools AS
SELECT
    ts, host, agent, session_id, account,
    if(attrs['tool_name'] = 'mcp_tool',
       concat('mcp__', JSONExtractString(attrs['tool_parameters'], 'mcp_server_name'), '__', JSONExtractString(attrs['tool_parameters'], 'mcp_tool_name')),
       attrs['tool_name']) AS tool,
    attrs['success'] = 'true' AS success,
    toUInt64OrZero(attrs['duration_ms']) AS duration_ms,
    if(event = 'codex.tool_result', attrs['arguments'], attrs['tool_input']) AS input,
    attrs['output'] AS output,
    attrs['tool_use_id'] AS tool_use_id,
    attrs['error_type'] AS error_type,
    attrs['error'] AS error
FROM ai.events
WHERE event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result');

CREATE OR REPLACE VIEW ai.decisions AS
SELECT
    ts, host, agent, session_id, account,
    attrs['tool_name'] AS tool,
    attrs['decision'] AS decision,
    attrs['source'] AS source,
    JSONExtractString(attrs['tool_parameters'], 'full_command') AS command
FROM ai.events
WHERE event = 'claude_code.tool_decision';

CREATE OR REPLACE VIEW ai.hook_blocks AS
SELECT
    Timestamp AS ts,
    ResourceAttributes['host.name'] AS host,
    LogAttributes['session.id'] AS session_id,
    LogAttributes['hook'] AS hook,
    LogAttributes['reason'] AS reason
FROM otel.otel_logs
WHERE ServiceName = 'ai-setup' AND Body = 'hook_block';

CREATE OR REPLACE VIEW ai.skills AS
SELECT
    ts, host, agent, session_id, account,
    attrs['skill.name'] AS skill,
    attrs['skill.source'] AS source,
    attrs['invocation_trigger'] AS trigger
FROM ai.events
WHERE event = 'claude_code.skill_activated';

CREATE OR REPLACE VIEW ai.api_errors AS
SELECT
    ts, host, agent, session_id, account,
    attrs['model'] AS model,
    toJSONString(mapFilter((key, value) -> key NOT IN ('user.email', 'user.id', 'user.account_id', 'user.account_uuid', 'organization.id'), attrs)) AS detail
FROM ai.events
WHERE event IN ('claude_code.api_error', 'antigravity.api_error');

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
    countIf(event IN ('claude_code.tool_result', 'codex.tool_result', 'antigravity.tool_result') AND attrs['success'] != 'true') AS tool_failures
FROM ai.events
WHERE session_id != ''
GROUP BY session_id;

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
    Timestamp AS ts,
    ResourceAttributes['host.name'] AS host,
    'claude' AS agent,
    SpanAttributes['session.id'] AS session_id,
    SpanAttributes['user.email'] AS account,
    if(SpanName = 'claude_code.llm_request', 'model', 'permission_wait') AS phase,
    if(SpanName = 'claude_code.llm_request', SpanAttributes['model'], concat(SpanAttributes['source'], ':', SpanAttributes['decision'])) AS name,
    '' AS detail,
    toUInt64(Duration / 1000000) AS duration_ms
FROM otel.otel_traces
WHERE SpanName IN ('claude_code.llm_request', 'claude_code.tool.blocked_on_user');

CREATE OR REPLACE VIEW ai.session_context AS
SELECT
    session_id,
    coalesce(
        nullIf(argMaxIf(raw_project, ts, raw_branch != ''), ''),
        nullIf(argMaxIf(raw_project, ts, raw_project != '' AND NOT match(raw_project, '^(t3-[0-9a-f]{8}|claude-[0-9]+|tmp[A-Za-z0-9_]+|logs|opus(-[ab])?|[0-9a-f]{8})$')), ''),
        argMax(raw_project, ts)
    ) AS project,
    argMaxIf(raw_branch, ts, raw_branch != '') AS branch,
    argMaxIf(raw_t3_thread_id, ts, raw_t3_thread_id != '') AS t3_thread_id,
    argMaxIf(raw_t3_title, ts, raw_t3_title != '') AS t3_title
FROM
(
    SELECT
        Timestamp AS ts,
        LogAttributes['session.id'] AS session_id,
        LogAttributes['project'] AS raw_project,
        LogAttributes['branch'] AS raw_branch,
        LogAttributes['t3_thread_id'] AS raw_t3_thread_id,
        LogAttributes['t3_title'] AS raw_t3_title
    FROM otel.otel_logs
    WHERE ServiceName = 'ai-setup' AND Body = 'session_context'
    UNION ALL
    SELECT
        ts,
        session_id,
        if(
            extract(workdir, '/[.]t3/worktrees/([^/]+)/') != '',
            extract(workdir, '/[.]t3/worktrees/([^/]+)/'),
            splitByChar('/', trimRight(workdir, '/'))[-1]
        ) AS raw_project,
        '' AS raw_branch,
        '' AS raw_t3_thread_id,
        '' AS raw_t3_title
    FROM
    (
        SELECT ts, session_id, JSONExtractString(input, 'workdir') AS workdir
        FROM ai.tools
        WHERE agent = 'codex'
    )
    WHERE workdir != ''
)
GROUP BY session_id;

CREATE OR REPLACE VIEW ai.tasks AS
SELECT
    s.session_id AS session_id,
    s.agent AS agent,
    s.host AS host,
    s.started AS started,
    s.ended AS ended,
    s.prompts AS prompts,
    s.tool_calls AS tool_calls,
    s.tool_failures AS tool_failures,
    if(c.project = '', 'unattributed', c.project) AS project,
    c.branch AS branch,
    c.t3_title AS t3_title,
    p.task AS task,
    r.total_tokens AS total_tokens,
    r.api_usd AS api_usd,
    t.tool_minutes AS tool_minutes
FROM ai.sessions AS s
LEFT JOIN ai.session_context AS c ON s.session_id = c.session_id
LEFT JOIN
(
    SELECT session_id, argMin(substring(replaceRegexpAll(prompt, '[[:space:]]+', ' '), 1, 100), ts) AS task
    FROM ai.prompts
    GROUP BY session_id
) AS p ON s.session_id = p.session_id
LEFT JOIN
(
    SELECT
        session_id,
        sum(input_tokens + output_tokens + cached_tokens + cache_write_tokens) AS total_tokens,
        sum(cost_usd) AS api_usd
    FROM ai.requests
    GROUP BY session_id
) AS r ON s.session_id = r.session_id
LEFT JOIN
(
    SELECT session_id, sum(duration_ms) / 60000 AS tool_minutes
    FROM ai.timings
    WHERE phase = 'tool'
    GROUP BY session_id
) AS t ON s.session_id = t.session_id;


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
    SELECT
        LogAttributes['tool_use_id'] AS tool_use_id,
        any(LogAttributes['error']) AS error,
        any(LogAttributes['command']) AS command
    FROM otel.otel_logs
    WHERE ServiceName = 'ai-setup' AND Body = 'tool_failure'
    GROUP BY tool_use_id
) AS f ON t.tool_use_id = f.tool_use_id
LEFT JOIN ai.session_context AS c ON t.session_id = c.session_id
WHERE t.agent IN ('claude', 'antigravity') AND NOT t.success;
