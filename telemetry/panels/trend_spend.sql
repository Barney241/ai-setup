SELECT
    toString(toStartOfWeek(d.day, 1)) AS week,
    d.agent AS agent,
    d.model AS model,
    multiIf(
        d.source = 'compact', 'compaction',
        d.source LIKE 'agent:%', 'subagents',
        'main'
    ) AS source_group,
    sum(d.api_usd) AS api_usd
FROM ai.request_daily AS d FINAL
WHERE d.day > today() - {days:UInt32}
    AND d.api_usd > 0
    AND in_filter
GROUP BY week, agent, model, source_group
ORDER BY week, agent, model, source_group
