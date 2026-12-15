SELECT
    formatDateTime(ts, '%F %T', 'UTC') AS at,
    run_id,
    job_run_id,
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
    count() OVER () AS total
FROM scoped_ci
WHERE is_current
    AND ({step:String} = '' OR step_key = {step:String})
    AND ({kind:String} = '' OR phase_key = {kind:String})
    AND ({name:String} = '' OR (depth > 0) = ({name:String} = 'nested'))
ORDER BY ts DESC, run_id
LIMIT 100
