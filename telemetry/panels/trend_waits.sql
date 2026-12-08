SELECT
    toString(toStartOfWeek(t.ts, 1)) AS week,
    count() AS waits,
    sum(least(t.duration_ms, 600000)) / 60000 AS minutes
FROM ai.timing_log AS t
WHERE t.ts >= now() - toIntervalDay({days:UInt32})
    AND t.phase = 'permission_wait'
    AND t.name NOT LIKE 'config:%'
    AND (unfiltered OR t.session_id IN scoped)
GROUP BY week
ORDER BY week
