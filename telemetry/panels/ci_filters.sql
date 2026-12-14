SELECT dimension, value
FROM
(
    SELECT
        arrayJoin([('project', project_key), ('job', job_key), ('host', host_key)]) AS pair,
        pair.1 AS dimension,
        pair.2 AS value
    FROM ci
    GROUP BY pair
    UNION ALL
    SELECT ('', ''), 'retention', toString({retention:UInt32})
)
ORDER BY dimension, value
