SELECT
    r.day AS day,
    r.agent AS agent,
    r.tokens AS tokens,
    r.api_usd AS api_usd,
    r.tasks AS tasks,
    r.cache_hit AS cache_hit,
    t.tool_calls AS tool_calls,
    t.tool_failures AS tool_failures,
    t.api_errors AS api_errors,
    t.rate_limits AS rate_limits
FROM
(
    SELECT
        toString(day) AS day,
        agent,
        sum(input_tokens + output_tokens + cached_tokens + cache_write_tokens) AS tokens,
        sum(api_usd) AS api_usd,
        uniqExactIf(session_id, project != 'side-call') AS tasks,
        sum(cached_tokens) / nullIf(sum(input_tokens + cached_tokens + cache_write_tokens), 0) AS cache_hit
    FROM ai.request_daily AS d FINAL
    WHERE d.day > today() - {days:UInt32} * 2 AND in_filter
    GROUP BY d.day, agent
) AS r
LEFT JOIN
(
    SELECT
        toString(day) AS day,
        agent,
        sum(tool_calls) AS tool_calls,
        sum(tool_failures) AS tool_failures,
        sum(api_errors) AS api_errors,
        sum(rate_limits) AS rate_limits
    FROM ai.session_daily AS d FINAL
    WHERE d.day > today() - {days:UInt32} * 2 AND in_filter
    GROUP BY d.day, agent
) AS t ON r.day = t.day AND r.agent = t.agent
ORDER BY day, agent
