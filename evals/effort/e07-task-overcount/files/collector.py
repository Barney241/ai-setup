import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

B_EVENTS = {
    "thread.started": "session_start",
    "thread.resumed": "session_start",
    "turn.submitted": "user_prompt",
    "tool.call": "tool_use",
    "thread.closed": "session_end",
}


def from_a(record):
    return record["ts"], record["session"], record["event"], record.get("attrs", {})


def from_b(record):
    moment = datetime.fromtimestamp(record["time"] / 1000, timezone.utc)
    attrs = dict(record.get("data", {}))
    if "turn_id" in attrs:
        attrs["prompt_id"] = attrs.pop("turn_id")
    if record["type"] == "thread.resumed":
        attrs["source"] = "resume"
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ"), record["thread"], B_EVENTS[record["type"]], attrs


SOURCES = {"A": ("agent-a.jsonl", from_a), "B": ("agent-b.jsonl", from_b)}


def rows(logs):
    for agent, (name, convert) in SOURCES.items():
        with open(Path(logs) / name) as handle:
            for line in handle:
                if line.strip():
                    ts, session_id, event, attrs = convert(json.loads(line))
                    yield ts, agent, session_id, event, json.dumps(attrs)


def build(logs, database):
    Path(database).unlink(missing_ok=True)
    connection = sqlite3.connect(database)
    with connection:
        connection.execute("CREATE TABLE events (ts TEXT, agent TEXT, session_id TEXT, event TEXT, attrs TEXT)")
        connection.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?)", rows(logs))
        connection.executescript((HERE / "views.sql").read_text())
    connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--logs", default=HERE / "logs")
    parser.add_argument("--db", default=HERE / "telemetry.db")
    args = parser.parse_args()
    build(args.logs, args.db)
    print(f"built {args.db}")


if __name__ == "__main__":
    main()
