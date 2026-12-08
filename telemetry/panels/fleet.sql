SELECT
    host,
    agent,
    toString(toDateTime(min(first_ts))) AS first_seen,
    dateDiff('minute', max(last_ts), now()) AS minutes_since,
    sum(recent_events) AS events_today
FROM
(
    SELECT host, agent, min(started) AS first_ts, max(ended) AS last_ts, toUInt64(0) AS recent_events
    FROM ai.session_rollup FINAL
    WHERE host != ''
    GROUP BY host, agent
    UNION ALL
    SELECT host, agent, min(ts) AS first_ts, max(ts) AS last_ts, count() AS recent_events
    FROM ai.activity
    WHERE ts >= now() - toIntervalDay(1) AND host != ''
    GROUP BY host, agent
)
GROUP BY host, agent
ORDER BY minutes_since, host, agent
