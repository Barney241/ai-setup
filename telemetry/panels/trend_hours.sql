SELECT
    toDayOfWeek(e.ts) AS weekday,
    toHour(e.ts) AS hour,
    count() AS requests
FROM ai.event_log AS e
WHERE e.ts >= now() - toIntervalDay({days:UInt32})
    AND e.event IN ('claude_code.api_request', 'antigravity.api_request', 'codex.sse_event')
    AND NOT (e.event = 'codex.sse_event' AND e.kind != 'response.completed')
    AND NOT (e.event = 'antigravity.api_request' AND e.model = '' AND e.input_tokens + e.output_tokens + e.cached_tokens = 0)
    AND ({host:String} = '' OR e.host = {host:String})
    AND ({agent:String} = '' OR e.agent = {agent:String})
    AND ({project:String} = '' OR e.session_id IN scoped)
GROUP BY weekday, hour
ORDER BY weekday, hour
