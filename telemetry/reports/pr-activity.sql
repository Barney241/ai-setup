WITH
tool_calls AS
(
    SELECT
        session_id,
        if(
            tool_use_id != '',
            concat('id:', tool_use_id),
            concat('at:', toString(ts), ':', tool, ':', toString(success), ':', toString(duration_ms), ':', hex(cityHash64(input, output)))
        ) AS call_key,
        min(ts) AS at,
        argMin(tool, ts) AS tool_name,
        argMin(input, ts) AS tool_input,
        argMin(output, ts) AS tool_output,
        argMin(duration_ms, ts) AS tool_ms,
        argMin(success, ts) AS tool_ok,
        argMin(tool_use_id, ts) = '' AS unkeyed,
        count() > 1 AS replayed,
        toUInt8(1) AS is_call
    FROM ai.tools
    WHERE ts >= now() - toIntervalDay({days:UInt32} * 2) AND session_id != ''
    GROUP BY session_id, call_key
),
response_evidence AS
(
    SELECT
        session_id,
        concat('response:', toString(ts), ':', hex(cityHash64(response))) AS call_key,
        ts AS at,
        '' AS tool_name,
        response AS tool_input,
        '' AS tool_output,
        toUInt64(0) AS tool_ms,
        true AS tool_ok,
        false AS unkeyed,
        false AS replayed,
        toUInt8(0) AS is_call
    FROM ai.responses
    WHERE ts >= now() - toIntervalDay({days:UInt32} * 2)
        AND session_id != ''
        AND positionCaseInsensitive(response, '/pull/') > 0
        AND positionCaseInsensitive(response, 'head') > 0
    GROUP BY session_id, ts, response
),
shaped AS
(
    SELECT
        *,
        is_call AND tool_name IN ('Bash', 'exec_command', 'exec', 'run_command', 'shell', 'run', 'run_shell_command') AS is_shell,
        is_call AND tool_name IN ('Agent', 'Task') AS is_agent,
        is_agent OR (is_call AND tool_name = 'exec') AS is_wrapper,
        if(tool_name = 'Skill', lower(JSONExtractString(tool_input, 'skill')), '') AS skill,
        lower(left(tool_input, 300)) AS opening,
        is_call AND tool_ok AND (match(tool_name, 'pull_request_create$') OR (is_shell AND match(tool_input, 'gh\\s+pr\\s+create'))) AS is_create,
        is_call AND unkeyed AND (replayed
            OR count() OVER (PARTITION BY session_id, is_call, toStartOfSecond(at), tool_name, cityHash64(tool_input)) > 1) AS ambiguous,
        length(arrayDistinct(arrayConcat(
            extractAll(tool_input, 'github\\.com/[^/\\s"]+/[^/\\s"]+/pull/(\\d+)'),
            extractAll(tool_input, 'repos/[^/\\s"]+/[^/\\s"]+/pulls/(\\d+)'),
            extractAll(tool_input, 'gh\\s+pr\\s+(?:view|checks|diff|comment|review|edit|merge|ready|close|reopen)(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+#?(\\d+)(?:[\\s;&|)"\'\\\\]|$)')
        ))) > 1 AS names_several_prs,
        if(is_call, tool_output, tool_input) AS reported_text,
        regexpExtract(reported_text, '(?i)/pull/(\\d+)\\b[^\\n]{0,120}?\\bhead\\b\\W{0,3}([0-9a-f]{7,40})\\b', 1) AS linked_pr,
        regexpExtract(reported_text, '(?i)/pull/(\\d+)\\b[^\\n]{0,120}?\\bhead\\b\\W{0,3}([0-9a-f]{7,40})\\b', 2) AS linked_sha
    FROM
    (
        SELECT * FROM tool_calls
        UNION ALL
        SELECT * FROM response_evidence
    )
),
signals AS
(
    SELECT
        *,
        is_create OR (is_shell AND tool_ok AND match(tool_input, '\\bgit(\\s+-[cC]\\s+\\S+)*\\s+push\\b')) AS is_push,
        multiIf(
            NOT is_call, '',
            is_create, coalesce(nullIf(extract(tool_output, '/pull/(\\d+)'), ''), 'pending'),
            names_several_prs, 'pending',
            match(tool_name, 'pull_request|ci_logs|ci_rerun') AND extract(tool_input, '"number"\\s*:\\s*(\\d+)') != '',
                extract(tool_input, '"number"\\s*:\\s*(\\d+)'),
            extract(tool_input, 'github\\.com/[^/\\s"]+/[^/\\s"]+/pull/(\\d+)') != '',
                extract(tool_input, 'github\\.com/[^/\\s"]+/[^/\\s"]+/pull/(\\d+)'),
            extract(tool_input, 'repos/[^/\\s"]+/[^/\\s"]+/pulls/(\\d+)') != '',
                extract(tool_input, 'repos/[^/\\s"]+/[^/\\s"]+/pulls/(\\d+)'),
            is_shell AND extract(tool_input, 'gh\\s+pr\\s+(?:view|checks|diff|comment|review|edit|merge|ready|close|reopen)(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+#?(\\d+)(?:[\\s;&|)"\'\\\\]|$)') != '',
                extract(tool_input, 'gh\\s+pr\\s+(?:view|checks|diff|comment|review|edit|merge|ready|close|reopen)(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+#?(\\d+)(?:[\\s;&|)"\'\\\\]|$)'),
            ''
        ) AS pr_seen,
        coalesce(
            nullIf(extract(tool_input, 'gh\\s+pr\\s+view(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+#?(\\d+)(?:[\\s;&|)"\'\\\\]|$)'), ''),
            extract(tool_input, 'gh\\s+pr\\s+view\\s+(?:-[\\w-]+(?:=\\S+)?\\s+)*https?://github\\.com/[^/\\s"]+/[^/\\s"]+/pull/(\\d+)')
        ) AS viewed_pr,
        if(countMatches(tool_input, 'gh\\s+pr\\s+view') = 1 AND countMatches(tool_output, '"headRefOid"') = 1,
            extract(tool_output, '"headRefOid"\\s*:\\s*"([0-9a-f]{40})"'), '') AS view_sha,
        match(tool_output, '(?i)\\b(success|successful|passed|pass)\\b') AS shows_pass,
        match(tool_output, '(?i)\\b(fail|failed|failure|failing|error|errors|cancelled|timed out)\\b') AS shows_fail,
        skill IN ('sol-loop', 'council', 'precision-review', 'review-pr', 'review-checklist', 'proof-check')
            OR ((is_agent OR match(tool_name, '(delegate_task|spawn_agent)$'))
                AND match(opening, '\\b(review|reviewer|sol-loop|council|precision-review|proof-check)\\b')) AS is_review_launch,
        is_call AND (
            match(tool_name, '(t3_background_wait|t3_thread_wait|task_status|watch_pull_request|wait_for)$')
            OR tool_name IN ('wait', 'Monitor', 'ScheduleWakeup', 'TaskOutput')
            OR (is_shell AND match(tool_input, '\\bsleep\\s+\\d|gh\\s+pr\\s+checks|gh\\s+run\\s+watch|\\bpr-wait\\b'))
        ) AS is_wait,
        is_shell AND match(
            tool_input,
            '\\b(go\\s+(test|vet|build)|golangci-lint|pytest|unittest|cargo\\s+(test|clippy|build|check)|(npm|pnpm|yarn|bun)\\s+(run\\s+)?(test|lint|build|typecheck|check)|vitest|jest|playwright\\s+test|nix\\s+(flake\\s+check|build)|make\\s+(test|lint|check|ci)|shellcheck|ruff|mypy|tsc|eslint)\\b|\\./verify\\b'
        ) AS is_check
    FROM shaped
),
evidence AS
(
    SELECT
        *,
        tool_ok AND (match(tool_name, '(ci_logs|ci_rerun)$') OR (is_shell AND match(tool_input, 'gh\\s+run\\s+(view|rerun)'))) AS is_ci,
        is_ci AND NOT match(tool_name, 'ci_rerun$') AND NOT match(tool_input, 'gh\\s+run\\s+rerun') AS is_ci_read,
        is_ci_read AND shows_pass AND NOT shows_fail AS is_green_ci,
        is_ci_read AND shows_pass AND shows_fail AS is_mixed_ci,
        multiIf(
            pr_seen NOT IN ('', 'pending') AND is_shell AND tool_ok AND viewed_pr = pr_seen AND view_sha != '', pr_seen,
            linked_sha != '', linked_pr,
            ''
        ) AS rev_pr,
        left(lower(if(rev_pr = linked_pr AND linked_sha != '', linked_sha, view_sha)), 7) AS rev_sha,
        multiIf(
            is_review_launch
                OR match(tool_name, '(pull_request_respond|pull_request_review)$')
                OR (match(tool_name, 'pull_request_read$') AND match(tool_input, '(?i)thread|review|comment'))
                OR (is_shell AND match(tool_input, 'gh\\s+pr\\s+view[^|;&]*--comments|pulls/\\d+/(comments|reviews)')), 'review',
            is_green_ci, 'green',
            is_mixed_ci, 'unclear',
            is_ci, 'ci',
            ''
        ) AS signal,
        multiIf(
            is_wait, 'wait',
            is_review_launch OR skill = 'prove' OR is_check OR is_green_ci, 'verification',
            ''
        ) AS own_class,
        multiIf(
            is_wait, '',
            skill IN ('prove', 'proof-check'), skill,
            is_review_launch AND match(opening, 'proof-check'), 'proof-check',
            is_review_launch, 'review',
            is_check OR is_green_ci, 'checks',
            ''
        ) AS own_gate
    FROM signals
),
spans AS
(
    SELECT
        session_id,
        at - toIntervalMillisecond(tool_ms) AS started,
        at AS finished,
        call_key AS wrapper_key,
        own_class AS wrapper_class,
        own_gate AS wrapper_gate
    FROM evidence
    WHERE is_wrapper AND tool_ms > 0
),
parents AS
(
    SELECT DISTINCT session_id, call_key, true AS has_children
    FROM
    (
        SELECT s.session_id AS session_id, s.wrapper_key AS call_key
        FROM spans AS s
        ASOF JOIN (SELECT session_id, at, at - toIntervalMillisecond(tool_ms) AS child_start FROM evidence WHERE is_call AND NOT is_wrapper) AS e
            ON s.session_id = e.session_id AND s.started <= e.child_start
        WHERE e.at <= s.finished
        UNION ALL
        SELECT s.session_id, s.wrapper_key
        FROM spans AS s
        ASOF JOIN (SELECT session_id, at, at - toIntervalMillisecond(tool_ms) AS child_start FROM evidence WHERE is_wrapper) AS e
            ON s.session_id = e.session_id AND s.started < e.child_start
        WHERE e.at <= s.finished
    )
),
covered AS
(
    SELECT session_id, call_key, until >= at AS in_verification, cover_gate
    FROM
    (
        SELECT
            session_id,
            call_key,
            at,
            is_cover,
            max(span_end) OVER cover AS until,
            argMax(span_gate, span_end) OVER cover AS cover_gate
        FROM
        (
            SELECT session_id, call_key, at, false AS is_cover, toDateTime64(0, 9) AS span_end, '' AS span_gate
            FROM evidence
            UNION ALL
            SELECT session_id, wrapper_key, started, true, finished, wrapper_gate
            FROM spans
            WHERE wrapper_class = 'verification'
        )
        WINDOW cover AS (PARTITION BY session_id ORDER BY at, is_cover DESC ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
    )
    WHERE NOT is_cover
),
joined AS
(
    SELECT
        n.*,
        c.in_verification AS in_verification,
        c.cover_gate AS cover_gate,
        p.has_children AS has_children
    FROM evidence AS n
    LEFT JOIN (SELECT session_id AS covered_session, call_key AS covered_key, in_verification, cover_gate FROM covered) AS c
        ON n.session_id = c.covered_session AND n.call_key = c.covered_key
    LEFT JOIN (SELECT session_id AS parent_session, call_key AS parent_key, has_children FROM parents) AS p
        ON n.session_id = p.parent_session AND n.call_key = p.parent_key
),
ordered AS
(
    SELECT
        *,
        coalesce(anyLast(nullIf(pr_seen, '')) OVER upto_self, '') AS pr_with_self,
        coalesce(anyLast(nullIf(pr_seen, '')) OVER before_self, '') AS pr_before_self,
        sum(toUInt32(is_push)) OVER before_self AS epoch
    FROM joined
    WINDOW
        upto_self AS (PARTITION BY session_id ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
        before_self AS (PARTITION BY session_id ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
),
attributed AS
(
    SELECT
        *,
        if(is_create, pr_before_self, pr_with_self) AS pr
    FROM ordered
),
stated AS
(
    SELECT
        *,
        coalesce(anyLast(nullIf(if(rev_pr != '' AND rev_pr = pr, rev_sha, ''), '')) OVER revision, '') AS head,
        coalesce(anyLast(nullIf(signal, '')) OVER revision, '') AS mode
    FROM attributed
    WINDOW revision AS (PARTITION BY session_id, pr, epoch ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
classified AS
(
    SELECT
        session_id,
        call_key,
        at,
        is_call,
        tool_ok,
        tool_name,
        tool_input,
        multiIf(pr = '', 'none', pr = 'pending', 'unknown', pr) AS pr_label,
        multiIf(pr = '', '', head = '', 'unknown', head) AS head_label,
        multiIf(
            in_verification, 'verification',
            own_class != '', own_class,
            signal = 'review', 'reviewer_followup',
            signal = 'ci', 'ci_repair',
            mode = 'review', 'reviewer_followup',
            mode = 'ci', 'ci_repair',
            pr = '', 'new_work',
            'unknown'
        ) AS activity,
        multiIf(
            in_verification, cover_gate,
            own_class = 'verification', own_gate,
            activity = 'ci_repair', 'ci',
            ''
        ) AS gate,
        if(is_wrapper AND has_children, toUInt64(0), tool_ms) AS counted_ms,
        ambiguous
    FROM stated
),
requests AS
(
    SELECT
        r.session_id AS session_id,
        r.cost_usd AS cost_usd,
        r.input_tokens + r.output_tokens + r.cached_tokens + r.cache_write_tokens AS tokens,
        r.source = 'compact' AS compacted,
        c.matched AS matched,
        c.pr_label AS pr_label,
        c.head_label AS head_label,
        c.activity AS activity,
        c.gate AS gate
    FROM
    (
        SELECT session_id, ts, cost_usd, input_tokens, output_tokens, cached_tokens, cache_write_tokens, source
        FROM ai.requests
        WHERE ts >= now() - toIntervalDay({days:UInt32}) AND session_id != ''
    ) AS r
    ASOF LEFT JOIN
    (
        SELECT session_id, at, pr_label, head_label, activity, gate, toUInt8(1) AS matched
        FROM classified
    ) AS c ON r.session_id = c.session_id AND r.ts >= c.at
),
replies AS
(
    SELECT
        *,
        match(tool_input, '(?i)\\b(declin\\w*|won\'?t fix|wontfix|not a bug|not an issue|not applicable|false positive|by design|intentional(ly)?|disagree|no change (needed|made)|out of scope|works as intended|not changing)\\b') AS says_rejected,
        match(tool_input, '(?i)\\b(fixed|addressed|good catch|you\'re right|agreed|corrected)\\b')
            AND NOT match(tool_input, '(?i)(\\b(not|never|isnt|wasnt|hasnt|havent|didnt|wont|will|to|needs?|yet|should|would|could|must|can|may|might|shall)|n\'t)\\s+(?:(?:yet|be|been|get|got|being|it|this|that)\\s+)*(fixed|addressed|corrected)\\b') AS says_confirmed,
        row_number() OVER (
            PARTITION BY coalesce(nullIf(extract(tool_input, '"reviewThreadId"\\s*:\\s*"([^"]+)"'), ''), concat(session_id, call_key))
            ORDER BY at DESC, call_key DESC
        ) AS newest_first
    FROM classified
    WHERE is_call AND tool_ok AND match(tool_name, 'pull_request_respond$')
),
facts AS
(
    SELECT
        session_id,
        multiIf(compacted, 'context_recovery', matched = 1, activity, 'new_work') AS activity,
        if(matched = 1, pr_label, 'none') AS pr_label,
        if(matched = 1, head_label, '') AS head_label,
        if(matched = 1 AND NOT compacted, gate, '') AS gate,
        cost_usd,
        tokens,
        toUInt64(1) AS requests,
        toUInt64(0) AS calls,
        toUInt64(0) AS counted_ms,
        toUInt64(0) AS ambiguous_calls,
        toUInt64(0) AS confirmed,
        toUInt64(0) AS rejected,
        toUInt64(0) AS unresolved
    FROM requests
    UNION ALL
    SELECT
        session_id, activity, pr_label, head_label, gate,
        CAST(NULL, 'Nullable(Float64)'), toUInt64(0), toUInt64(0),
        toUInt64(1), counted_ms, toUInt64(ambiguous),
        toUInt64(0), toUInt64(0), toUInt64(0)
    FROM classified
    WHERE is_call AND at >= now() - toIntervalDay({days:UInt32})
    UNION ALL
    SELECT
        session_id, activity, pr_label, head_label, gate,
        CAST(NULL, 'Nullable(Float64)'), toUInt64(0), toUInt64(0),
        toUInt64(0), toUInt64(0), toUInt64(0),
        toUInt64(says_confirmed AND NOT says_rejected),
        toUInt64(says_rejected AND NOT says_confirmed),
        toUInt64(says_confirmed = says_rejected)
    FROM replies
    WHERE newest_first = 1 AND at >= now() - toIntervalDay({days:UInt32})
)
SELECT
    if(sc.project = '', 'unattributed', sc.project) AS project,
    f.pr_label AS pr,
    f.head_label AS head,
    f.activity AS activity,
    f.gate AS gate,
    round(sum(f.cost_usd), 2) AS api_usd,
    sum(f.tokens) AS tokens,
    sum(f.requests) AS requests,
    sum(f.calls) AS tool_calls,
    round(sum(f.counted_ms) / 60000, 1) AS tool_minutes,
    sum(f.ambiguous_calls) AS ambiguous_calls,
    uniqExact(f.session_id) AS sessions,
    sum(f.confirmed) AS confirmed,
    sum(f.rejected) AS rejected,
    sum(f.unresolved) AS unresolved
FROM facts AS f
LEFT JOIN (SELECT session_id, project FROM ai.session_context) AS sc ON f.session_id = sc.session_id
GROUP BY project, pr, head, activity, gate
ORDER BY api_usd DESC, tool_minutes DESC, project, pr, head, activity, gate
