SELECT
    toString(toStartOfWeek(started, 1)) AS week,
    agent,
    countIf(project != 'side-call') AS sessions,
    countIf(NOT startsWith(s.session_id, 'history:') AND project != 'side-call') AS live_sessions,
    countIf(s.prompts > 0 AND project != 'side-call') AS prompted_sessions,
    countIf(s.prompts = 1 AND project != 'side-call') AS one_prompt_sessions,
    sumIf(s.prompts, project != 'side-call') AS prompts,
    sum(s.tool_calls) AS tool_calls,
    sum(s.tool_failures) AS tool_failures,
    sum(total_tokens) AS tokens,
    sum(s.api_usd) AS api_usd,
    sum(cached_tokens) / nullIf(sum(input_tokens + cached_tokens + cache_write_tokens), 0) AS cache_hit,
    round(quantileIf(0.5)(init_tokens, init_tokens > 0 AND project != 'side-call')) AS init_ctx_p50,
    sum(s.commits) AS commits,
    sum(s.pull_requests) AS pull_requests,
    sumIf(s.commits, NOT startsWith(s.session_id, 'history:')) AS live_commits,
    sumIf(s.pull_requests, NOT startsWith(s.session_id, 'history:')) AS live_pull_requests
FROM ai.session_rollup AS s FINAL
WHERE started >= now() - toIntervalDay({days:UInt32})
    AND (total_tokens > 0 OR startsWith(s.session_id, 'history:'))
    AND in_filter
GROUP BY week, agent
ORDER BY week, agent
