#!/usr/bin/env python3
import http.client
import json
import os
import re
import socket
import sqlite3
import sys
import urllib.request
from pathlib import Path

from project_name import project_for

CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CURSOR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ai-setup" / "codex-context-cursor"
BATCH_SIZE = 200


def state_db():
    versioned = [(int(match.group(1)), path) for path in CODEX_HOME.glob("state_*.sqlite") if (match := re.fullmatch(r"state_(\d+)", path.stem))]
    return max(versioned)[1] if versioned else None


def started_ms_column(connection):
    columns = {row[1] for row in connection.execute("PRAGMA table_info(threads)")}
    return "coalesce(created_at_ms, created_at * 1000)" if "created_at_ms" in columns else "created_at * 1000"


def new_threads(db, cursor):
    after_ms, after_id = cursor
    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
    try:
        started_ms = started_ms_column(connection)
        return connection.execute(
            f"SELECT id, cwd, coalesce(git_branch, ''), git_origin_url, {started_ms} AS started_ms "
            f"FROM threads WHERE {started_ms} > ? OR ({started_ms} = ? AND id > ?) ORDER BY started_ms, id",
            (after_ms, after_ms, after_id),
        ).fetchall()
    finally:
        connection.close()


def attribute(name, value):
    return {"key": name, "value": {"stringValue": str(value)}}


def context_record(thread_id, cwd, branch, origin_url, started_ms):
    project = project_for(cwd, origin_url)
    if not project:
        return None
    attributes = {"session.id": thread_id, "project": project, "branch": branch}
    return {
        "timeUnixNano": str(started_ms * 1_000_000),
        "body": {"stringValue": "session_context"},
        "attributes": [attribute(name, value) for name, value in attributes.items() if value],
    }


def send(endpoint, records):
    payload = {"resourceLogs": [{
        "resource": {"attributes": [attribute("service.name", "ai-setup"), attribute("host.name", socket.gethostname())]},
        "scopeLogs": [{"logRecords": records}],
    }]}
    request = urllib.request.Request(
        f"{endpoint.rstrip('/')}/v1/logs",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    response = urllib.request.urlopen(request, timeout=10).read()
    partial = json.loads(response or b"{}").get("partialSuccess") or {}
    return int(partial.get("rejectedLogRecords") or 0)


def read_cursor():
    try:
        started_ms, _, thread_id = CURSOR.read_text().strip().partition(" ")
        return int(started_ms), thread_id
    except (OSError, ValueError):
        return 0, ""


def write_cursor(thread):
    CURSOR.parent.mkdir(parents=True, exist_ok=True)
    CURSOR.write_text(f"{thread[4]} {thread[0]}")


def sync(endpoint):
    db = state_db()
    if not db:
        return 0, 0
    threads = new_threads(db, read_cursor())
    sent = rejected = 0
    for start in range(0, len(threads), BATCH_SIZE):
        batch = threads[start:start + BATCH_SIZE]
        records = [record for record in (context_record(*thread) for thread in batch) if record]
        if records:
            batch_rejected = send(endpoint, records)
            rejected += batch_rejected
            sent += len(records) - batch_rejected
            if batch_rejected:
                break
        write_cursor(batch[-1])
    return sent, rejected


def main():
    endpoint = os.environ.get("AI_SETUP_TELEMETRY_ENDPOINT", "")
    if not endpoint:
        return
    sent, rejected = sync(endpoint)
    if sent:
        print(f"codex session context: sent {sent}")
    if rejected:
        sys.exit(f"codex session context: collector rejected {rejected}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error, http.client.HTTPException) as error:
        sys.exit(f"codex session context: {error}")
