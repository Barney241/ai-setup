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
        AND match(response, '(?i)/pull/\\d+\\b[^\\n/#]{0,120}?\\bhead\\b\\W{0,3}[0-9a-f]{7,40}\\b')
    GROUP BY session_id, ts, response
),
shaped AS
(
    SELECT
        *,
        is_call AND tool_name IN ('Bash', 'exec_command', 'exec', 'run_command', 'shell', 'run', 'run_shell_command') AS is_shell,
        is_call AND tool_name IN ('Agent', 'Task') AS is_agent,
        is_agent OR (is_call AND tool_name = 'exec') AS is_wrapper,
        is_shell OR is_agent OR (is_call AND match(tool_name, 'pull_request|ci_logs|ci_rerun|delegate_task|spawn_agent')) AS names_prs,
        if(tool_name = 'Skill', lower(JSONExtractString(tool_input, 'skill')), '') AS skill,
        lower(left(tool_input, 300)) AS opening,
        is_call AND tool_ok AND (match(tool_name, 'pull_request_create$') OR (is_shell AND match(tool_input, 'gh\\s+pr\\s+create'))) AS is_create,
        is_call AND unkeyed AND (replayed
            OR count() OVER (PARTITION BY session_id, is_call, toStartOfSecond(at), tool_name, cityHash64(tool_input)) > 1) AS ambiguous,
        if(names_prs, arrayDistinct(arrayConcat(
            extractAll(tool_input, 'github\\.com/[^/\\s"]+/[^/\\s"]+/pull/(\\d+)'),
            extractAll(tool_input, 'repos/[^/\\s"]+/[^/\\s"]+/pulls/(\\d+)'),
            extractAll(tool_input, 'gh\\s+pr\\s+(?:view|checks|diff|comment|review|edit|merge|ready|close|reopen)(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+#?(\\d+)(?:[\\s;&|)"\'\\\\]|$)')
        )), []) AS prs_named,
        extract(tool_input, '"number"\\s*:\\s*(\\d+)') AS json_number,
        if(is_call, tool_output, tool_input) AS reported_text,
        extractGroups(reported_text, '(?i)(?:github\\.com/([^/\\s"]+/[^/\\s"]+))?/pull/(\\d+)\\b([^\\n/#]{0,120}?)\\bhead\\b\\W{0,3}([0-9a-f]{7,40})\\b') AS linked,
        lower(linked[1]) AS linked_repo,
        linked[2] AS linked_pr,
        if(match(linked[3], '(?i)\\b(?:pr|pull(?:\\s+request)?)\\W{0,3}\\d'), '', linked[4]) AS linked_sha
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
        tool_ok OR (is_shell AND match(tool_input, 'gh\\s+pr\\s+checks')) AS names_pr_state,
        multiIf(
            NOT is_call, '',
            is_create, coalesce(nullIf(extract(tool_output, '/pull/(\\d+)'), ''), 'pending'),
            NOT names_pr_state, '',
            match(tool_name, 'pull_request|ci_logs|ci_rerun') AND json_number != '', json_number,
            length(prs_named) > 1, 'pending',
            length(prs_named) = 1, prs_named[1],
            ''
        ) AS pr_seen,
        lower(multiIf(
            is_create, extract(tool_output, 'github\\.com/([^/\\s"]+/[^/\\s"]+)/pull/\\d+'),
            NOT (names_pr_state AND names_prs), '',
            extract(tool_input, '"repository"\\s*:\\s*"(?:\\\\")?([\\w.-]+/[\\w.-]+)') != '',
                extract(tool_input, '"repository"\\s*:\\s*"(?:\\\\")?([\\w.-]+/[\\w.-]+)'),
            match(tool_name, 'pull_request|ci_logs|ci_rerun') AND json_number != '', '',
            extract(tool_input, 'github\\.com/([^/\\s"]+/[^/\\s"]+)/pull/\\d+') != '',
                extract(tool_input, 'github\\.com/([^/\\s"]+/[^/\\s"]+)/pull/\\d+'),
            extract(tool_input, 'repos/([^/\\s"]+/[^/\\s"]+)/pulls/\\d+') != '',
                extract(tool_input, 'repos/([^/\\s"]+/[^/\\s"]+)/pulls/\\d+'),
            is_shell, extract(tool_input, '(?:--repo|\\s-R)[=\\s]+([\\w.-]+/[\\w.-]+)'),
            ''
        )) AS repo_seen,
        extract(tool_input, 'gh\\s+pr\\s+view(?:\\s+(?:-[\\w-]+(?:=\\S+)?|[^\\s\\d#;&|\\\\-][^\\s;&|\\\\]*))*\\s+(?:#?|https?://github\\.com/[^/\\s"]+/[^/\\s"]+/pull/)(\\d+)(?:[\\s;&|)"\'\\\\]|$)') AS viewed_pr,
        multiIf(
            is_shell AND countMatches(tool_input, 'gh\\s+pr\\s+view') = 1 AND countMatches(tool_output, '"headRefOid"') = 1,
                extract(tool_output, '"headRefOid"\\s*:\\s*"([0-9a-f]{40})"'),
            match(tool_name, 'pull_request_read$') AND countMatches(tool_output, '"headSha"') = 1,
                extract(tool_output, '"headSha"\\s*:\\s*"([0-9a-f]{40})"'),
            ''
        ) AS view_sha,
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
evidence AS MATERIALIZED
(
    SELECT
        *,
        is_call AND tool_ok AND match(tool_name, 'pull_request_respond$') AS is_reply,
        tool_ok AND (match(tool_name, '(ci_logs|ci_rerun)$') OR (is_shell AND match(tool_input, 'gh\\s+run\\s+(view|rerun)'))) AS is_ci,
        is_ci AND NOT match(tool_name, 'ci_rerun$') AND NOT match(tool_input, 'gh\\s+run\\s+rerun') AS is_ci_read,
        is_ci_read AND shows_pass AND NOT shows_fail AS is_green_ci,
        is_ci_read AND shows_pass AND shows_fail AS is_mixed_ci,
        is_ci_read AND shows_fail AND NOT shows_pass AS is_red_ci,
        tool_ok AND view_sha != '' AND pr_seen NOT IN ('', 'pending')
            AND (match(tool_name, 'pull_request_read$') OR (is_shell AND viewed_pr = pr_seen)) AS by_view,
        multiIf(by_view, pr_seen, tool_ok AND linked_sha != '', linked_pr, '') AS rev_pr,
        if(by_view, '', linked_repo) AS rev_repo,
        left(lower(if(by_view, view_sha, linked_sha)), 7) AS rev_sha,
        multiIf(
            NOT tool_ok, '',
            is_review_launch
                OR match(tool_name, '(pull_request_respond|pull_request_review)$')
                OR (match(tool_name, 'pull_request_read$') AND match(tool_input, '(?i)thread|review|comment'))
                OR (is_shell AND match(tool_input, 'gh\\s+pr\\s+view[^|;&]*--comments|pulls/\\d+/(comments|reviews)')), 'review',
            is_green_ci, 'green',
            is_mixed_ci, 'unclear',
            is_red_ci OR (is_ci AND NOT is_ci_read), 'ci',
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
        is_agent AS wrapper_is_agent,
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
        UNION ALL
        SELECT session_id, wrapper_key
        FROM
        (
            SELECT
                session_id,
                wrapper_key,
                row_number() OVER same_start AS position,
                count() OVER (PARTITION BY session_id, started) AS peers
            FROM spans
            WINDOW same_start AS (PARTITION BY session_id, started ORDER BY finished DESC, wrapper_key)
        )
        WHERE position < peers
    )
),
verification_spans AS
(
    SELECT
        session_id,
        started + toIntervalNanosecond(row_number() OVER same_start - 1) AS opened,
        finished AS closed,
        wrapper_gate AS gate
    FROM spans
    WHERE wrapper_is_agent AND wrapper_class = 'verification'
    WINDOW same_start AS (PARTITION BY session_id, started ORDER BY finished DESC, wrapper_key)
),
marks AS
(
    SELECT
        session_id,
        point AS started,
        arrayFilter(span -> span.1 <= point AND span.2 >= point, spans_of_session) AS open_spans,
        notEmpty(open_spans) AS active,
        if(active, arrayReverseSort(span -> span.1, open_spans)[1].3, '') AS gate
    FROM
    (
        SELECT session_id, groupArray((opened, closed, gate)) AS spans_of_session
        FROM verification_spans
        GROUP BY session_id
    )
    ARRAY JOIN arrayDistinct(arrayConcat(
        arrayMap(span -> span.1, spans_of_session),
        arrayMap(span -> span.2 + toIntervalNanosecond(1), spans_of_session)
    )) AS point
),
covered AS
(
    SELECT
        n.session_id AS session_id,
        n.call_key AS call_key,
        n.at AS at,
        n.is_call AS is_call,
        n.tool_ok AS tool_ok,
        n.tool_ms AS tool_ms,
        n.ambiguous AS ambiguous,
        n.is_agent AS is_agent,
        n.is_wrapper AS is_wrapper,
        n.is_push AS is_push,
        n.is_create AS is_create,
        n.pr_seen AS pr_seen,
        n.repo_seen AS repo_seen,
        n.rev_pr AS rev_pr,
        n.rev_sha AS rev_sha,
        n.rev_repo AS rev_repo,
        n.signal AS signal,
        n.own_class AS own_class,
        n.own_gate AS own_gate,
        if(n.is_reply, extract(n.tool_input, '"(?:reviewThreadId|threadId)"\\s*:\\s*"([^"]+)"'), '') AS thread,
        if(n.is_reply, JSONExtractString(n.tool_input, 'body'), '') AS body,
        coalesce(m.active, false) AS in_verification,
        coalesce(m.gate, '') AS cover_gate
    FROM evidence AS n
    ASOF LEFT JOIN marks AS m ON n.session_id = m.session_id AND n.at >= m.started
),
joined AS
(
    SELECT
        c.*,
        coalesce(p.has_children, false) AS has_children,
        c.is_wrapper AND NOT c.is_agent AND coalesce(p.has_children, false) AS code_mode_parent
    FROM covered AS c
    LEFT JOIN (SELECT session_id AS parent_session, call_key AS parent_key, has_children FROM parents) AS p
        ON c.session_id = p.parent_session AND c.call_key = p.parent_key
),
muted AS
(
    SELECT * REPLACE (
        is_push AND NOT code_mode_parent AS is_push,
        is_create AND NOT code_mode_parent AS is_create,
        if(code_mode_parent, '', pr_seen) AS pr_seen,
        if(code_mode_parent, '', repo_seen) AS repo_seen,
        if(code_mode_parent, '', rev_pr) AS rev_pr,
        if(code_mode_parent, '', signal) AS signal,
        if(code_mode_parent, '', own_class) AS own_class,
        if(code_mode_parent, '', own_gate) AS own_gate
    )
    FROM joined
),
ordered AS
(
    SELECT
        *,
        coalesce(anyLast(nullIf(repo_seen, '')) OVER before_self, '') AS repo_before_self
    FROM muted
    WINDOW before_self AS (PARTITION BY session_id ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
),
scoped AS
(
    SELECT
        *,
        sum(toUInt32(repo_seen != '' AND repo_seen != repo_before_self)) OVER upto_self AS repo_epoch,
        if(repo_seen != '', repo_seen, repo_before_self) AS repo
    FROM ordered
    WINDOW upto_self AS (PARTITION BY session_id ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
attributed AS
(
    SELECT
        *,
        coalesce(anyLast(nullIf(pr_seen, '')) OVER upto_self, '') AS pr_with_self,
        coalesce(anyLast(nullIf(pr_seen, '')) OVER before_self, '') AS pr_before_self,
        sum(toUInt32(is_push)) OVER before_self AS pushes
    FROM scoped
    WINDOW
        upto_self AS (PARTITION BY session_id, repo_epoch ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
        before_self AS (PARTITION BY session_id, repo_epoch ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
),
stated AS
(
    SELECT
        *,
        coalesce(anyLast(nullIf(if(rev_pr != '' AND rev_pr = pr AND (rev_repo = '' OR repo = '' OR rev_repo = repo), rev_sha, ''), '')) OVER revision, '') AS head,
        coalesce(anyLast(nullIf(signal, '')) OVER revision, '') AS mode
    FROM (SELECT *, if(is_create, pr_before_self, pr_with_self) AS pr FROM attributed)
    WINDOW revision AS (PARTITION BY session_id, repo_epoch, pr, pushes ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),
classified AS MATERIALIZED
(
    SELECT
        session_id,
        call_key,
        at,
        is_call,
        code_mode_parent,
        thread,
        body,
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
        if(is_create, pr_with_self, pr) AS pr_after,
        multiIf(pr_after = '', 'none', pr_after = 'pending', 'unknown', pr_after) AS after_pr_label,
        if(is_push, if(pr_after = '', '', 'unknown'), head_label) AS after_head_label,
        if(is_push, if(pr_after = '', 'new_work', 'unknown'), activity) AS after_activity,
        if(is_push, '', gate) AS after_gate,
        if(is_wrapper AND has_children, toUInt64(0), tool_ms) AS counted_ms,
        ambiguous
    FROM stated
),
states AS
(
    SELECT
        session_id,
        at,
        argMax(tuple(after_pr_label, after_head_label, carried_activity, carried_gate), call_key) AS state
    FROM
    (
        SELECT
            session_id,
            at,
            call_key,
            after_pr_label,
            after_head_label,
            if(is_call, after_activity, coalesce(anyLast(if(is_call, after_activity, NULL)) OVER before_self, after_activity)) AS carried_activity,
            if(is_call, after_gate, coalesce(anyLast(if(is_call, after_gate, NULL)) OVER before_self, after_gate)) AS carried_gate
        FROM classified
        WHERE NOT code_mode_parent
        WINDOW before_self AS (PARTITION BY session_id ORDER BY at, call_key ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
    )
    GROUP BY session_id, at
),
requests AS
(
    SELECT
        r.session_id AS session_id,
        r.cost_usd AS cost_usd,
        r.tokens AS tokens,
        r.compacted AS compacted,
        r.matched AS matched,
        r.pr_label AS pr_label,
        r.head_label AS head_label,
        r.activity AS activity,
        r.gate AS gate,
        coalesce(m.active, false) AS in_verification,
        coalesce(m.gate, '') AS cover_gate
    FROM
    (
        SELECT
            q.session_id AS session_id,
            q.ts AS ts,
            q.cost_usd AS cost_usd,
            q.input_tokens + q.output_tokens + q.cached_tokens + q.cache_write_tokens AS tokens,
            q.source = 'compact' AS compacted,
            s.matched AS matched,
            tupleElement(s.state, 1) AS pr_label,
            tupleElement(s.state, 2) AS head_label,
            tupleElement(s.state, 3) AS activity,
            tupleElement(s.state, 4) AS gate
        FROM
        (
            SELECT session_id, ts, cost_usd, input_tokens, output_tokens, cached_tokens, cache_write_tokens, source
            FROM ai.requests
            WHERE ts >= now() - toIntervalDay({days:UInt32}) AND session_id != ''
        ) AS q
        ASOF LEFT JOIN (SELECT session_id, at, state, toUInt8(1) AS matched FROM states) AS s
            ON q.session_id = s.session_id AND q.ts >= s.at
    ) AS r
    ASOF LEFT JOIN marks AS m ON r.session_id = m.session_id AND r.ts >= m.started
),
replies AS
(
    SELECT
        *,
        match(body, '(?i)\\b(declin\\w*|won\'?t fix|wontfix|not a bug|not an issue|not applicable|false positive|by design|intentional(ly)?|disagree|no change (needed|made)|out of scope|works as intended|not changing)\\b') AS says_rejected,
        match(body, '(?i)\\b(fixed|addressed|good catch|you\'re right|agreed|corrected)\\b')
            AND NOT match(body, '(?i)(\\b(not|never|isnt|wasnt|hasnt|havent|didnt|wont|will|to|needs?|yet|should|would|could|must|can|may|might|shall)|n\'t)\\s+(?:(?:yet|be|been|get|got|being|it|this|that)\\s+)*(fixed|addressed|corrected)\\b') AS says_confirmed,
        row_number() OVER (PARTITION BY thread ORDER BY at DESC, call_key DESC) AS newest_first
    FROM classified
    WHERE thread != '' AND body != ''
),
facts AS
(
    SELECT
        session_id,
        multiIf(compacted, 'context_recovery', in_verification, 'verification', matched = 1, activity, 'new_work') AS activity,
        if(matched = 1, pr_label, 'none') AS pr_label,
        if(matched = 1, head_label, '') AS head_label,
        multiIf(compacted, '', in_verification, cover_gate, matched = 1, gate, '') AS gate,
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
),
labelled AS
(
    SELECT
        f.session_id AS session_id,
        if(coalesce(sc.project, '') = '', 'unattributed', sc.project) AS project_name,
        f.pr_label AS pr_name,
        f.head_label AS head_name,
        f.activity AS activity_name,
        f.gate AS gate_name,
        f.cost_usd AS cost_usd,
        f.tokens AS tokens,
        f.requests AS requests,
        f.calls AS calls,
        f.counted_ms AS counted_ms,
        f.ambiguous_calls AS ambiguous_calls,
        f.confirmed AS confirmed,
        f.rejected AS rejected,
        f.unresolved AS unresolved
    FROM facts AS f
    LEFT JOIN (SELECT session_id AS context_session, project FROM ai.session_context) AS sc ON f.session_id = sc.context_session
),
kept AS
(
    SELECT project_name, pr_name, head_name, activity_name, gate_name, toUInt8(1) AS is_kept
    FROM labelled
    GROUP BY project_name, pr_name, head_name, activity_name, gate_name
    ORDER BY coalesce(sum(cost_usd), 0) DESC, sum(counted_ms) DESC, sum(calls) DESC, project_name, pr_name, head_name, activity_name, gate_name
    LIMIT 4000
),
folded AS
(
    SELECT
        l.*,
        coalesce(k.is_kept, 0) = 1 AS kept_row
    FROM labelled AS l
    LEFT JOIN kept AS k
        ON l.project_name = k.project_name AND l.pr_name = k.pr_name AND l.head_name = k.head_name
            AND l.activity_name = k.activity_name AND l.gate_name = k.gate_name
)
SELECT
    if(kept_row, project_name, 'other') AS project,
    if(kept_row, pr_name, 'other') AS pr,
    if(kept_row, head_name, 'other') AS head,
    activity_name AS activity,
    if(kept_row, gate_name, 'other') AS gate,
    round(sum(cost_usd), 2) AS api_usd,
    sum(tokens) AS tokens,
    sum(requests) AS requests,
    sum(calls) AS tool_calls,
    round(sum(counted_ms) / 60000, 1) AS tool_minutes,
    sum(ambiguous_calls) AS ambiguous_calls,
    uniqExact(session_id) AS sessions,
    sum(confirmed) AS confirmed,
    sum(rejected) AS rejected,
    sum(unresolved) AS unresolved
FROM folded
GROUP BY project, pr, head, activity, gate
ORDER BY api_usd DESC, tool_minutes DESC, project, pr, head, activity, gate
SETTINGS enable_materialized_cte = 1
