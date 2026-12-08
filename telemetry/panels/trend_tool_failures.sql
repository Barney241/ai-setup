SELECT
    toString(toStartOfWeek(ts, 1)) AS week,
    tool,
    count() AS calls,
    countIf(NOT success) AS failures
FROM ai.tools
WHERE ts >= now() - toIntervalDay({days:UInt32})
    AND NOT (agent = 'codex' AND tool = 'exec')
    AND (unfiltered AND session_id != '' OR session_id IN scoped)
    AND tool IN
    (
        SELECT tool
        FROM ai.tools
        WHERE ts >= now() - toIntervalDay({days:UInt32})
            AND NOT (agent = 'codex' AND tool = 'exec')
            AND (unfiltered AND session_id != '' OR session_id IN scoped)
        GROUP BY tool
        HAVING count() >= 50
        ORDER BY countIf(NOT success) DESC
        LIMIT 6
    )
GROUP BY week, tool
ORDER BY week, tool
