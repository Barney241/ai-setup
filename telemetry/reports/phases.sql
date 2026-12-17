WITH milestones AS
(
    SELECT
        session_id,
        minIf(ts, kind = 'edit') AS t_edit,
        minIf(ts, kind = 'review') AS t_review,
        minIf(ts, kind = 'pr') AS t_pr,
        arrayMin(arrayFilter(x -> t_pr > toDateTime(0) AND x > t_pr, groupArrayIf(ts, kind = 'human_prompt'))) AS t_follow_up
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
        WHERE session_id IN (SELECT session_id FROM ai.event_log WHERE ts >= now() - toIntervalDay({days:UInt32}) AND session_id != '')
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
        WHERE session_id IN (SELECT session_id FROM ai.event_log WHERE ts >= now() - toIntervalDay({days:UInt32}) AND session_id != '')
        UNION ALL
        SELECT session_id, ts, 'human_prompt' AS kind
        FROM ai.prompts
        WHERE session_id IN (SELECT session_id FROM ai.event_log WHERE ts >= now() - toIntervalDay({days:UInt32}) AND session_id != '')
            AND prompt != '' AND NOT startsWith(prompt, '[T3 Code:') AND NOT startsWith(prompt, '<')
    )
    WHERE kind != ''
    GROUP BY session_id
),
classified AS
(
    SELECT
        multiIf(
            r.source = 'compact', 'compaction',
            m.t_follow_up > toDateTime(0) AND r.ts >= m.t_follow_up, 'follow_up',
            m.t_pr > toDateTime(0) AND r.ts >= m.t_pr, 'post_pr',
            m.t_review > toDateTime(0) AND r.ts >= m.t_review, 'review',
            m.t_edit > toDateTime(0) AND r.ts >= m.t_edit, 'build',
            m.t_edit > toDateTime(0) AND r.ts < m.t_edit, 'explore',
            'qa_only'
        ) AS phase,
        r.cost_usd AS cost_usd,
        r.input_tokens + r.output_tokens + r.cached_tokens + r.cache_write_tokens AS tokens,
        r.session_id AS session_id
    FROM ai.requests AS r
    LEFT JOIN milestones AS m ON r.session_id = m.session_id
    WHERE r.ts >= now() - toIntervalDay({days:UInt32}) AND r.session_id != ''
)
SELECT
    phase,
    round(sum(cost_usd), 2) AS api_usd,
    round(sum(cost_usd) * 100.0 / nullIf((SELECT sum(cost_usd) FROM classified), 0), 1) AS pct_spend,
    sum(tokens) AS tokens,
    count() AS requests,
    uniqExactIf(session_id, session_id NOT IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')) AS sessions
FROM classified
GROUP BY phase
ORDER BY api_usd DESC, tokens DESC
