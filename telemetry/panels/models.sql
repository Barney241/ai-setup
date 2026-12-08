SELECT
    agent,
    model,
    sum(requests) AS requests,
    sum(input_tokens + output_tokens + cached_tokens + cache_write_tokens) AS tokens,
    sum(api_usd) AS api_usd,
    sum(cached_tokens) / nullIf(sum(input_tokens + cached_tokens + cache_write_tokens), 0) AS cache_hit,
    quantileMerge(0.95)(ttft_p95) AS ttft_p95_ms
FROM ai.request_daily FINAL
WHERE day > today() - {days:UInt32} AND in_filter
GROUP BY agent, model
ORDER BY tokens DESC
LIMIT 20
