SELECT
    project,
    job,
    step,
    phase,
    toUInt8(depth > 0) AS nested,
    count() AS runs,
    countIf(outcome IN ('failure', 'spawn_error')) AS failed,
    countIf(outcome = 'cancelled') AS cancelled,
    round(quantileExact(0.5)(r.elapsed_seconds), 3) AS p50_seconds,
    round(quantileExact(0.95)(r.elapsed_seconds), 3) AS p95_seconds,
    round(sum(r.elapsed_seconds), 3) AS total_seconds,
    count(r.cpu_user_seconds + r.cpu_system_seconds) AS cpu_measured,
    round(sum(r.cpu_user_seconds + r.cpu_system_seconds), 3) AS cpu_seconds,
    round(sum(r.cpu_user_seconds + r.cpu_system_seconds) / nullIf(sumIf(r.elapsed_seconds, r.cpu_user_seconds + r.cpu_system_seconds IS NOT NULL), 0), 2) AS cores_used,
    count(r.tree_rss_peak_bytes) AS tree_rss_measured,
    max(r.tree_rss_peak_bytes) AS sampled_tree_rss_bytes,
    count(r.max_process_rss_bytes) AS process_rss_measured,
    max(r.max_process_rss_bytes) AS max_process_rss_bytes,
    count(r.read_bytes) AS io_measured,
    sum(r.read_bytes) AS read_bytes,
    sum(r.write_bytes) AS write_bytes,
    count(r.queue_seconds) AS queue_measured,
    round(quantileExact(0.5)(r.queue_seconds), 3) AS p50_queue_seconds
FROM ai.ci_runs AS r
WHERE ts >= now() - INTERVAL {days:UInt32} DAY
GROUP BY project, job, step, phase, nested
ORDER BY total_seconds DESC, project, job, step, phase, nested
