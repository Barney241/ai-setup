SELECT
    p.period AS period,
    r.requests AS requests,
    r.tokens AS tokens,
    r.api_usd AS api_usd,
    r.tasks AS tasks,
    r.cache_hit AS cache_hit,
    r.ttft_p95_ms AS ttft_p95_ms,
    r.model_minutes AS model_minutes,
    q.history_tasks AS history_tasks,
    q.prompts AS prompts,
    q.prompted_tasks AS prompted_tasks,
    q.one_prompt_tasks AS one_prompt_tasks,
    q.tool_calls AS tool_calls,
    q.tool_failures AS tool_failures,
    q.tool_minutes AS tool_minutes,
    q.wait_minutes AS wait_minutes,
    q.api_errors AS api_errors,
    q.rate_limits AS rate_limits,
    q.commits AS commits,
    q.pull_requests AS pull_requests,
    q.lines_changed AS lines_changed
FROM (SELECT arrayJoin(['current', 'previous']) AS period) AS p
LEFT JOIN
(
    SELECT
        if(day > today() - {days:UInt32}, 'current', 'previous') AS period,
        sum(requests) AS requests,
        sum(input_tokens + output_tokens + cached_tokens + cache_write_tokens) AS tokens,
        sum(api_usd) AS api_usd,
        uniqExactIf(session_id, project != 'side-call') AS tasks,
        sum(cached_tokens) / nullIf(sum(input_tokens + cached_tokens + cache_write_tokens), 0) AS cache_hit,
        quantileMerge(0.95)(ttft_p95) AS ttft_p95_ms,
        sum(duration_ms) / 60000 AS model_minutes
    FROM ai.request_daily FINAL
    WHERE day > today() - {days:UInt32} * 2 AND in_filter
    GROUP BY period
) AS r ON p.period = r.period
LEFT JOIN
(
    SELECT
        period,
        countIf(startsWith(session_id, 'history:')) AS history_tasks,
        sumIf(session_prompts, session_project != 'side-call') AS prompts,
        countIf(session_prompts > 0 AND session_project != 'side-call') AS prompted_tasks,
        countIf(session_prompts = 1 AND session_project != 'side-call') AS one_prompt_tasks,
        sum(session_tool_calls) AS tool_calls,
        sum(session_tool_failures) AS tool_failures,
        sum(session_tool_minutes) AS tool_minutes,
        sum(session_wait_minutes) AS wait_minutes,
        sum(session_api_errors) AS api_errors,
        sum(session_rate_limits) AS rate_limits,
        sum(session_commits) AS commits,
        sum(session_pull_requests) AS pull_requests,
        sum(session_lines_changed) AS lines_changed
    FROM
    (
        SELECT
            if(day > today() - {days:UInt32}, 'current', 'previous') AS period,
            session_id,
            any(project) AS session_project,
            sum(prompts) AS session_prompts,
            sum(tool_calls) AS session_tool_calls,
            sum(tool_failures) AS session_tool_failures,
            sum(tool_minutes) AS session_tool_minutes,
            sum(wait_minutes) AS session_wait_minutes,
            sum(api_errors) AS session_api_errors,
            sum(rate_limits) AS session_rate_limits,
            sum(commits) AS session_commits,
            sum(pull_requests) AS session_pull_requests,
            sum(lines_changed) AS session_lines_changed
        FROM ai.session_daily FINAL
        WHERE day > today() - {days:UInt32} * 2 AND in_filter
        GROUP BY period, session_id
    )
    GROUP BY period
) AS q ON p.period = q.period
