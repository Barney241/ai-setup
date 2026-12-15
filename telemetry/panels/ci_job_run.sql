SELECT
    formatDateTime(ts, '%F %T', 'UTC') AS at,
    run_id,
    parent_run_id,
    depth,
    host_key AS host,
    project_key AS project,
    job_key AS job,
    step_key AS step,
    phase_key AS phase,
    outcome,
    exit_code,
    signal,
    queue_seconds,
    elapsed_seconds,
    cpu_seconds,
    tree_rss_peak_bytes,
    max_process_rss_bytes,
    read_bytes,
    write_bytes,
    cpu_limit_state,
    cpu_limit_cores,
    memory_limit_state,
    memory_limit_bytes,
    cpus_available,
    count() OVER () AS total
FROM retained_ci
WHERE job_run_id = {name:String}
ORDER BY ts, depth, run_id
LIMIT 200
