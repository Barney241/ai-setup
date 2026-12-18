SELECT
    toDate(ts) AS day,
    agent,
    count() AS requests,
    uniqExactIf(session_id, session_id NOT IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')) AS sessions,
    uniqExactIf(session_id, session_id IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')) AS side_call_sessions,
    sum(input_tokens + output_tokens + cached_tokens + cache_write_tokens) AS total_tokens,
    round(sum(cached_tokens) / nullIf(sum(input_tokens + cached_tokens + cache_write_tokens), 0), 3) AS cache_hit_ratio,
    round(sum(cost_usd), 2) AS api_equivalent_usd
FROM ai.requests
WHERE ts >= now() - INTERVAL {days:UInt32} DAY
GROUP BY day, agent
ORDER BY day DESC, agent
