SELECT dimension, value
FROM
(
    SELECT dimension, value
    FROM
    (
        SELECT
            arrayJoin([('project', project_key), ('job', job_key), ('host', host_key)]) AS pair,
            pair.1 AS dimension,
            pair.2 AS value,
            count() AS uses
        FROM ci
        GROUP BY pair
    )
    WHERE lengthUTF8(value) <= 300
    ORDER BY dimension, uses DESC, value
    LIMIT 300 BY dimension
    UNION ALL
    SELECT 'retention', toString({retention:UInt32})
)
ORDER BY dimension, value
