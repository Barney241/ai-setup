WITH
retained_ci AS
(
    SELECT
        *,
        if(project = '', '(none)', project) AS project_key,
        if(job = '', '(none)', job) AS job_key,
        if(step = '', '(none)', step) AS step_key,
        if(phase = '', '(none)', phase) AS phase_key,
        if(host = '', '(none)', host) AS host_key,
        cpu_user_seconds + cpu_system_seconds AS cpu_seconds,
        outcome = 'success' AS is_passed,
        outcome IN ('failure', 'spawn_error') AS is_failed,
        outcome IN ('success', 'failure') AS is_finished
    FROM ai.ci_runs
    WHERE ts >= now('UTC') - toIntervalDay({retention:UInt32})
        AND ts < toStartOfDay(now('UTC')) + toIntervalDay(1)
),
ci AS
(
    SELECT * FROM retained_ci WHERE ts >= now('UTC') - toIntervalDay({days:UInt32} * 2)
),
scoped_ci AS
(
    SELECT *, ts >= now('UTC') - toIntervalDay({days:UInt32}) AS is_current
    FROM ci
    WHERE ({project:String} = '' OR project_key = {project:String})
        AND ({host:String} = '' OR host_key = {host:String})
        AND ({job:String} = '' OR job_key = {job:String})
)
