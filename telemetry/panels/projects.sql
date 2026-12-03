SELECT
    p.project AS project,
    p.tasks AS tasks,
    p.tokens AS tokens,
    p.previous_tokens AS previous_tokens,
    p.api_usd AS api_usd,
    p.tool_minutes AS tool_minutes,
    p.tool_calls AS tool_calls,
    p.tool_failures AS tool_failures,
    i.init_ctx_p50 AS init_ctx_p50
FROM
(
    SELECT
        project,
        countIf(started >= now() - toIntervalDay({days:UInt32})) AS tasks,
        sumIf(total_tokens, started >= now() - toIntervalDay({days:UInt32})) AS tokens,
        sumIf(total_tokens, started < now() - toIntervalDay({days:UInt32})) AS previous_tokens,
        sumIf(api_usd, started >= now() - toIntervalDay({days:UInt32})) AS api_usd,
        sumIf(tool_minutes, started >= now() - toIntervalDay({days:UInt32})) AS tool_minutes,
        sumIf(tool_calls, started >= now() - toIntervalDay({days:UInt32})) AS tool_calls,
        sumIf(tool_failures, started >= now() - toIntervalDay({days:UInt32})) AS tool_failures
    FROM ai.tasks
    WHERE started >= now() - toIntervalDay({days:UInt32} * 2)
        AND total_tokens > 0
        AND (unfiltered AND session_id != '' OR session_id IN scoped)
    GROUP BY project
    HAVING tokens > 0
) AS p
LEFT JOIN
(
    SELECT
        if(c.project = '', 'unattributed', c.project) AS project,
        round(quantile(0.5)(f.init_tokens)) AS init_ctx_p50
    FROM
    (
        SELECT
            session_id,
            argMin(input_tokens + cached_tokens + cache_write_tokens, ts) AS init_tokens
        FROM ai.requests
        WHERE ts >= now() - toIntervalDay({days:UInt32})
            AND (
                source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity')
                OR source LIKE 'repl_main_thread:%'
            )
            AND (input_tokens + cached_tokens + cache_write_tokens) >= 5000
            AND (unfiltered AND session_id != '' OR session_id IN scoped)
        GROUP BY session_id
    ) AS f
    LEFT JOIN ai.session_context AS c ON f.session_id = c.session_id
    GROUP BY project
) AS i ON p.project = i.project
ORDER BY p.tokens DESC
LIMIT 20
