SELECT
    agent,
    model,
    count() AS requests,
    uniqExactIf(session_id, session_id NOT IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')) AS sessions,
    uniqExactIf(session_id, session_id IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')) AS side_call_sessions,
    sum(input_tokens) AS input,
    sum(output_tokens) AS output,
    sum(cached_tokens) AS cached,
    sum(cache_write_tokens) AS cache_written,
    round(cached / nullIf(input + cached + cache_written, 0), 3) AS cache_hit_ratio,
    round(sum(cost_usd), 2) AS api_equivalent_usd,
    round(avg(ttft_ms)) AS avg_ttft_ms
FROM ai.requests
WHERE ts >= now() - INTERVAL {days:UInt32} DAY
GROUP BY agent, model
ORDER BY input + output + cached DESC
