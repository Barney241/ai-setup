SELECT
    t.session_id AS session_id,
    t.project AS project,
    t.branch AS branch,
    t.agent AS agent,
    t.host AS host,
    t.task AS task,
    toString(toDateTime(t.started)) AS started_at,
    dateDiff('second', t.started, t.ended) / 60 AS minutes,
    t.prompts AS prompts,
    t.tool_calls AS tool_calls,
    t.tool_failures AS tool_failures,
    t.total_tokens AS tokens,
    t.api_usd AS api_usd,
    t.tool_minutes AS tool_minutes,
    i.init_tokens AS init_tokens
FROM ai.tasks AS t
LEFT JOIN
(
    SELECT
        session_id,
        argMin(input_tokens + cached_tokens + cache_write_tokens, ts) AS init_tokens
    FROM ai.requests
    WHERE session_id = {session:String}
        AND (
            source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity')
            OR source LIKE 'repl_main_thread:%'
        )
        AND (input_tokens + cached_tokens + cache_write_tokens) >= 5000
    GROUP BY session_id
) AS i ON t.session_id = i.session_id
WHERE t.session_id = {session:String}
LIMIT 1
