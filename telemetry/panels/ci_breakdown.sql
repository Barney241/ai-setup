SELECT
    dimension,
    value,
    count() AS runs,
    countIf(is_passed) AS passed,
    countIf(is_failed) AS failed,
    countIf(outcome = 'cancelled') AS cancelled,
    countIf(is_finished) AS finished,
    quantileExactIf(0.5)(elapsed_seconds, is_finished) AS p50_seconds,
    quantileExactIf(0.95)(elapsed_seconds, is_finished) AS p95_seconds,
    count(queue_seconds) AS queue_measured,
    quantileExact(0.5)(queue_seconds) AS p50_queue_seconds,
    count(cpu_seconds) AS cpu_measured,
    sum(cpu_seconds) AS cpu_total_seconds,
    count(tree_rss_peak_bytes) AS tree_rss_measured,
    max(tree_rss_peak_bytes) AS peak_tree_rss_bytes,
    count(read_bytes) AS io_measured,
    count(write_bytes) AS write_measured,
    sum(read_bytes) AS read_total_bytes,
    sum(write_bytes) AS write_total_bytes
FROM
(
    SELECT
        *,
        arrayJoin([('project', project_key), ('job', job_key), ('host', host_key)]) AS pair,
        pair.1 AS dimension,
        pair.2 AS value
    FROM scoped_ci
    WHERE is_current AND depth = 0
)
GROUP BY dimension, value
ORDER BY dimension, runs DESC, value
LIMIT 300 BY dimension
