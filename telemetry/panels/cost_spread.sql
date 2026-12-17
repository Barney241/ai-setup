SELECT
    b.bucket AS bucket,
    b.sessions AS sessions,
    b.api_usd AS api_usd,
    s.total_sessions AS total_sessions,
    s.median_usd AS median_usd,
    s.p90_usd AS p90_usd,
    s.max_usd AS max_usd,
    s.top10_share AS top10_share
FROM
(
    SELECT
        multiIf(usd < 1, 0, usd < 5, 1, usd < 20, 2, usd < 50, 3, usd < 100, 4, 5) AS bucket,
        count() AS sessions,
        sum(usd) AS api_usd
    FROM
    (
        SELECT sum(d.api_usd) AS usd
        FROM ai.request_daily AS d FINAL
        WHERE d.day > today() - {days:UInt32}
            AND d.api_usd IS NOT NULL
            AND d.project != 'side-call'
            AND in_filter
        GROUP BY session_id
        HAVING usd > 0
    )
    GROUP BY bucket
) AS b
CROSS JOIN
(
    SELECT
        length(spends) AS total_sessions,
        spends[toUInt32(floor(0.5 * (length(spends) - 1))) + 1] AS median_usd,
        spends[toUInt32(floor(0.9 * (length(spends) - 1))) + 1] AS p90_usd,
        spends[length(spends)] AS max_usd,
        arraySum(arrayFilter(value -> value >= p90_usd, spends)) / arraySum(spends) AS top10_share
    FROM
    (
        SELECT arraySort(groupArray(usd)) AS spends
        FROM
        (
            SELECT sum(d.api_usd) AS usd
            FROM ai.request_daily AS d FINAL
            WHERE d.day > today() - {days:UInt32}
                AND d.api_usd IS NOT NULL
                AND d.project != 'side-call'
                AND in_filter
            GROUP BY session_id
            HAVING usd > 0
        )
    )
    WHERE length(spends) > 0
) AS s
ORDER BY bucket
