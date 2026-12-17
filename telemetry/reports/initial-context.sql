SELECT
    if(c.project = '', 'unattributed', c.project) AS project,
    f.agent AS agent,
    countIf(f.started >= now() - toIntervalDay({days:UInt32})) AS sessions,
    round(quantileIf(0.5)(f.init_tokens, f.started >= now() - toIntervalDay({days:UInt32}))) AS p50_tokens,
    round(quantileIf(0.9)(f.init_tokens, f.started >= now() - toIntervalDay({days:UInt32}))) AS p90_tokens,
    if(countIf(f.started < now() - toIntervalDay({days:UInt32})) > 0, round(quantileIf(0.5)(f.init_tokens, f.started < now() - toIntervalDay({days:UInt32}))), NULL) AS prev_p50_tokens,
    maxIf(f.init_tokens, f.started >= now() - toIntervalDay({days:UInt32})) AS max_tokens
FROM
(
    SELECT
        session_id,
        any(agent) AS agent,
        min(ts) AS started,
        argMin(input_tokens + cached_tokens + cache_write_tokens, ts) AS init_tokens
    FROM ai.requests
    WHERE ts >= now() - toIntervalDay({days:UInt32} * 2)
        AND session_id != ''
        AND session_id NOT IN (SELECT session_id FROM ai.tasks WHERE project = 'side-call')
        AND (
            source IN ('sdk', 'repl_main_thread', 'T3_Code', 'codex-tui', 'codex_exec', 'antigravity')
            OR source LIKE 'repl_main_thread:%'
        )
        AND (input_tokens + cached_tokens + cache_write_tokens) >= 5000
    GROUP BY session_id
) AS f
LEFT JOIN ai.session_context AS c ON f.session_id = c.session_id
GROUP BY project, agent
HAVING sessions > 0
ORDER BY sessions DESC, p50_tokens DESC
LIMIT 25
