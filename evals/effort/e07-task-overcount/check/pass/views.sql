DROP VIEW IF EXISTS v_tasks;
DROP VIEW IF EXISTS v_sessions;
DROP VIEW IF EXISTS v_real_events;

CREATE VIEW v_real_events AS
SELECT *
FROM events
WHERE session_id NOT IN (
    SELECT session_id FROM events
    WHERE event = 'session_start' AND json_extract(attrs, '$.originator') = 'b_doctor'
);

CREATE VIEW v_tasks AS
SELECT agent,
       session_id,
       json_extract(attrs, '$.prompt_id') AS prompt_id,
       MIN(ts) AS started_at
FROM v_real_events
WHERE event = 'user_prompt'
GROUP BY agent, session_id, prompt_id;

CREATE VIEW v_sessions AS
SELECT e.agent,
       e.session_id,
       MIN(e.ts) AS started_at,
       MAX(e.ts) AS ended_at,
       (SELECT COUNT(*) FROM v_tasks t WHERE t.agent = e.agent AND t.session_id = e.session_id) AS tasks
FROM v_real_events e
GROUP BY e.agent, e.session_id;
