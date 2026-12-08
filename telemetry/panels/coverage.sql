SELECT
    if(f.host != '', f.host, s.host) AS host,
    f.failures AS failures,
    f.detailed AS detailed,
    s.sessions AS sessions,
    s.titled AS titled
FROM
(
    SELECT host, count() AS failures, countIf(error != 'Shell command failed') AS detailed
    FROM ai.tool_failures
    WHERE ts >= now() - toIntervalDay({days:UInt32})
    GROUP BY host
) AS f
FULL JOIN
(
    SELECT host, count() AS sessions, countIf(t3_title != '') AS titled
    FROM ai.session_rollup FINAL
    WHERE ended >= now() - toIntervalDay({days:UInt32}) AND session_id != '' AND NOT startsWith(session_id, 'history:') AND host != ''
    GROUP BY host
) AS s ON f.host = s.host
ORDER BY sessions DESC
