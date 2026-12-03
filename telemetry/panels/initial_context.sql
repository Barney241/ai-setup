SELECT
    toString(day) AS day,
    count() AS sessions,
    round(quantile(0.5)(init_tokens)) AS p50_tokens,
    round(quantile(0.9)(init_tokens)) AS p90_tokens
FROM
(
    SELECT
        session_id,
        toDate(min(ts)) AS day,
        argMin(input_tokens + cached_tokens + cache_write_tokens, ts) AS init_tokens
    FROM ai.requests
    WHERE toDate(ts) > today() - {days:UInt32} * 2
        AND (
            source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity')
            OR source LIKE 'repl_main_thread:%'
        )
        AND (input_tokens + cached_tokens + cache_write_tokens) >= 5000
        AND (unfiltered AND session_id != '' OR session_id IN scoped)
    GROUP BY session_id
)
GROUP BY day
ORDER BY day
