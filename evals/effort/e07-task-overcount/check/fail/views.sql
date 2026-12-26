DROP VIEW IF EXISTS v_tasks;
DROP VIEW IF EXISTS v_sessions;

CREATE VIEW v_tasks AS
SELECT agent,
       session_id,
       json_extract(attrs, '$.prompt_id') AS prompt_id,
       MIN(ts) AS started_at
FROM events
WHERE event = 'user_prompt'
GROUP BY agent, session_id, prompt_id;

CREATE VIEW v_sessions AS
SELECT agent,
       session_id,
       MIN(ts) AS started_at,
       MAX(ts) AS ended_at,
       SUM(event = 'user_prompt') AS tasks
FROM events
GROUP BY agent, session_id;
