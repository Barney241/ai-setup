SELECT
    session_id,
    project,
    branch,
    t3_title,
    agent,
    host,
    if(t3_title != '', t3_title, task) AS task,
    toString(toStartOfMinute(started)) AS started_at,
    dateDiff('second', started, ended) / 60 AS minutes,
    prompts,
    tool_calls,
    tool_failures,
    total_tokens AS tokens,
    api_usd,
    tool_minutes,
    init_tokens,
    top_phase
FROM ai.session_rollup FINAL
WHERE started >= now() - toIntervalDay({days:UInt32})
    AND (total_tokens > 0 OR startsWith(session_id, 'history:'))
    AND in_filter
ORDER BY total_tokens DESC, prompts DESC
LIMIT 100
