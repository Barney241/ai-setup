SELECT
    t.session_id AS session_id,
    t.project AS project,
    t.branch AS branch,
    t.t3_title AS t3_title,
    t.agent AS agent,
    t.host AS host,
    if(t.t3_title != '', t.t3_title, t.task) AS task,
    toString(toStartOfMinute(t.started)) AS started_at,
    dateDiff('second', t.started, t.ended) / 60 AS minutes,
    t.prompts AS prompts,
    t.tool_calls AS tool_calls,
    t.tool_failures AS tool_failures,
    t.total_tokens AS tokens,
    t.api_usd AS api_usd,
    t.tool_minutes AS tool_minutes,
    i.init_tokens AS init_tokens,
    ph.top_phase AS top_phase
FROM ai.tasks AS t
LEFT JOIN
(
    SELECT
        session_id,
        argMin(input_tokens + cached_tokens + cache_write_tokens, ts) AS init_tokens
    FROM ai.requests
    WHERE ts >= now() - toIntervalDay({days:UInt32} * 2)
        AND (
            source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity')
            OR source LIKE 'repl_main_thread:%'
        )
        AND (input_tokens + cached_tokens + cache_write_tokens) >= 5000
        AND (unfiltered AND session_id != '' OR session_id IN scoped)
    GROUP BY session_id
) AS i ON t.session_id = i.session_id
LEFT JOIN
(
    SELECT
        session_id,
        argMax(phase, phase_weight) AS top_phase
    FROM
    (
        SELECT
            r.session_id AS session_id,
            multiIf(
                r.source = 'compact', 'compaction',
                m.t_pr > toDateTime(0) AND r.ts >= m.t_pr, 'post_pr',
                m.t_review > toDateTime(0) AND r.ts >= m.t_review, 'review',
                m.t_edit > toDateTime(0) AND r.ts >= m.t_edit, 'build',
                m.t_edit > toDateTime(0) AND r.ts < m.t_edit, 'explore',
                'qa_only'
            ) AS phase,
            if(sum(r.cost_usd) > 0, sum(r.cost_usd), toFloat64(sum(r.input_tokens + r.output_tokens + r.cached_tokens + r.cache_write_tokens))) AS phase_weight
        FROM ai.requests AS r
        LEFT JOIN
        (
            SELECT
                session_id,
                minIf(ts, kind = 'edit') AS t_edit,
                minIf(ts, kind = 'review') AS t_review,
                minIf(ts, kind = 'pr') AS t_pr
            FROM
            (
                SELECT
                    session_id,
                    ts,
                    multiIf(
                        tool IN ('Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'apply_patch'), 'edit',
                        (tool IN ('Bash', 'exec_command', 'run_command') AND positionCaseInsensitive(input, 'gh pr create') > 0)
                            OR tool IN ('pull_request_create', 'mcp__t3-code__pull_request_create', 'watch_pull_request', 'mcp__t3-code__watch_pull_request')
                            OR (tool = 'Skill' AND (positionCaseInsensitive(input, 'open-pr') > 0 OR positionCaseInsensitive(input, 'watch-pr') > 0 OR positionCaseInsensitive(input, 'file-pr') > 0 OR positionCaseInsensitive(input, 'babysit-pr') > 0)), 'pr',
                        (tool = 'Skill' AND (positionCaseInsensitive(input, 'review') > 0 OR positionCaseInsensitive(input, 'sol-loop') > 0 OR positionCaseInsensitive(input, 'council') > 0))
                            OR (tool IN ('Bash', 'exec_command', 'run_command') AND (positionCaseInsensitive(input, 'coderabbit') > 0 OR match(input, 'cr\\s+review')))
                            OR (tool IN ('Agent', 'delegate_task') AND positionCaseInsensitive(input, 'review') > 0), 'review',
                        ''
                    ) AS kind
                FROM ai.tools
                WHERE ts >= now() - toIntervalDay({days:UInt32} * 2)
                    AND (unfiltered AND session_id != '' OR session_id IN scoped)
                UNION ALL
                SELECT
                    session_id,
                    ts,
                    multiIf(
                        skill IN ('open-pr', 'watch-pr', 'file-pr', 'babysit-pr', 'babysit-prs'), 'pr',
                        skill IN ('review-swarm', 'sol-loop', 'council', 'precision-review', 'review-pr', 'review'), 'review',
                        ''
                    ) AS kind
                FROM ai.skills
                WHERE ts >= now() - toIntervalDay({days:UInt32} * 2)
                    AND (unfiltered AND session_id != '' OR session_id IN scoped)
            )
            WHERE kind != ''
            GROUP BY session_id
        ) AS m ON r.session_id = m.session_id
        WHERE r.ts >= now() - toIntervalDay({days:UInt32} * 2)
            AND (unfiltered AND r.session_id != '' OR r.session_id IN scoped)
        GROUP BY r.session_id, phase
    )
    GROUP BY session_id
) AS ph ON t.session_id = ph.session_id
WHERE t.started >= now() - toIntervalDay({days:UInt32})
    AND t.total_tokens > 0
    AND (unfiltered AND t.session_id != '' OR t.session_id IN scoped)
ORDER BY t.total_tokens DESC
LIMIT 100
