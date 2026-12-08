SELECT
    toString(day) AS day,
    multiIf(
        source = 'compact', 'compaction',
        source LIKE 'agent:%', 'subagents',
        'main'
    ) AS source_group,
    sum(api_usd) AS api_usd,
    sum(requests) AS requests
FROM ai.request_daily AS d FINAL
WHERE d.day > today() - {days:UInt32}
    AND d.api_usd IS NOT NULL
    AND in_filter
GROUP BY d.day, source_group
ORDER BY day, source_group
