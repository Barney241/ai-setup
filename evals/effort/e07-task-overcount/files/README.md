# agent-telemetry

Two coding agents, A and B, write event logs to `logs/`. `collector.py` loads them
into `telemetry.db`, and `views.sql` defines what the dashboard reads.

## Build

    python3 collector.py

This recreates `telemetry.db` from `logs/agent-a.jsonl` and `logs/agent-b.jsonl`
and then applies `views.sql`. Use `--logs DIR` and `--db PATH` to build from
somewhere else.

## Data

- `events(ts, agent, session_id, event, attrs)` keeps everything the agents send.
- `v_tasks(agent, session_id, prompt_id, started_at)`: one row per task. A task is
  one prompt that a person or a pipeline gave the agent.
- `v_sessions(agent, session_id, started_at, ended_at, tasks)`: one row per
  working session.

Tests: `python3 -m unittest discover -s tests`
