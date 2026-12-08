SELECT
    project,
    countIf(started >= now() - toIntervalDay({days:UInt32})) AS tasks,
    sumIf(total_tokens, started >= now() - toIntervalDay({days:UInt32})) AS tokens,
    sumIf(total_tokens, started < now() - toIntervalDay({days:UInt32})) AS previous_tokens,
    sumIf(api_usd, started >= now() - toIntervalDay({days:UInt32})) AS api_usd,
    sumIf(tool_minutes, started >= now() - toIntervalDay({days:UInt32})) AS tool_minutes,
    sumIf(tool_calls, started >= now() - toIntervalDay({days:UInt32})) AS tool_calls,
    sumIf(tool_failures, started >= now() - toIntervalDay({days:UInt32})) AS tool_failures,
    round(quantileIf(0.5)(init_tokens, init_tokens > 0 AND started >= now() - toIntervalDay({days:UInt32}))) AS init_ctx_p50
FROM ai.session_rollup FINAL
WHERE started >= now() - toIntervalDay({days:UInt32} * 2)
    AND (total_tokens > 0 OR startsWith(session_id, 'history:'))
    AND in_filter
GROUP BY project
HAVING tasks > 0
ORDER BY tokens DESC, tasks DESC
LIMIT 20
