SELECT
    if(is_current, 'current', 'previous') AS period,
    countIf(depth = 0) AS runs,
    countIf(depth > 0) AS nested_runs,
    uniqExactIf(job_run_id, depth = 0) AS job_runs,
    countIf(depth = 0 AND is_passed) AS passed,
    countIf(depth = 0 AND is_failed) AS failed,
    countIf(depth = 0 AND outcome = 'cancelled') AS cancelled,
    countIf(depth = 0 AND is_finished) AS finished,
    quantileExactIf(0.5)(elapsed_seconds, depth = 0 AND is_finished) AS p50_seconds,
    quantileExactIf(0.95)(elapsed_seconds, depth = 0 AND is_finished) AS p95_seconds,
    countIf(depth = 0 AND queue_seconds IS NOT NULL) AS queue_measured,
    quantileExactIf(0.5)(queue_seconds, depth = 0) AS p50_queue_seconds,
    quantileExactIf(0.95)(queue_seconds, depth = 0) AS p95_queue_seconds,
    countIf(depth = 0 AND cpu_seconds IS NOT NULL) AS cpu_measured,
    sumIf(cpu_seconds, depth = 0) AS cpu_total_seconds,
    countIf(depth = 0 AND tree_rss_peak_bytes IS NOT NULL) AS tree_rss_measured,
    maxIf(tree_rss_peak_bytes, depth = 0) AS peak_tree_rss_bytes,
    countIf(depth = 0 AND max_process_rss_bytes IS NOT NULL) AS process_rss_measured,
    maxIf(max_process_rss_bytes, depth = 0) AS peak_process_rss_bytes,
    countIf(depth = 0 AND read_bytes IS NOT NULL) AS io_measured,
    countIf(depth = 0 AND write_bytes IS NOT NULL) AS write_measured,
    sumIf(read_bytes, depth = 0) AS read_total_bytes,
    sumIf(write_bytes, depth = 0) AS write_total_bytes
FROM scoped_ci
GROUP BY is_current
ORDER BY period
