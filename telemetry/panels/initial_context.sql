SELECT
    toString(toDate(started)) AS day,
    count() AS sessions,
    round(quantile(0.5)(init_tokens)) AS p50_tokens,
    round(quantile(0.9)(init_tokens)) AS p90_tokens
FROM ai.session_rollup FINAL
WHERE toDate(started) > today() - {days:UInt32} * 2
    AND init_tokens > 0
    AND project != 'side-call'
    AND in_filter
GROUP BY day
ORDER BY day
