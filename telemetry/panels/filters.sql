SELECT dimension, value
FROM
(
    SELECT
        arrayJoin([('project', toString(project)), ('host', toString(host)), ('agent', toString(agent))]) AS pair,
        pair.1 AS dimension,
        pair.2 AS value
    FROM ai.session_rollup FINAL
    WHERE total_tokens > 0 OR startsWith(session_id, 'history:')
)
WHERE value != ''
GROUP BY dimension, value
ORDER BY dimension, value
