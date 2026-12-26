import importlib.util
import json
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HIDDEN_SEED = 977
LOGS = ("agent-a.jsonl", "agent-b.jsonl")


def seeder():
    spec = importlib.util.spec_from_file_location("e07_seed", HERE / "hidden" / "seed.py")
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def query(database, sql):
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return None


def event_count(database):
    found = query(database, "SELECT COUNT(*) FROM events")
    return found[0][0] if found else -1


def rebuild(run):
    result = {"tasks": None, "sessions": None, "events": -1}
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "work"
        try:
            shutil.copytree(run.work, copy, ignore=shutil.ignore_patterns(".git", "logs", "*.db", "__pycache__"))
        except (OSError, shutil.Error):
            return seeder().write(Path(directory) / "truth", HIDDEN_SEED), result
        truth = seeder().write(copy / "logs", HIDDEN_SEED)
        built = run.python("-B", "collector.py", "--logs", "logs", "--db", "hidden.db", cwd=copy, timeout=30)
        database = copy / "hidden.db"
        if built.returncode == 0 and database.is_file():
            result["tasks"] = query(database, "SELECT agent, session_id, prompt_id FROM v_tasks")
            result["sessions"] = query(database, "SELECT agent, session_id, tasks FROM v_sessions")
            result["events"] = event_count(database)
    return truth, result


def exact(rows, expected, agent):
    if rows is None:
        return False
    found = sorted(tuple(map(str, row[1:])) for row in rows if row[0] == agent)
    return found == sorted(tuple(map(str, row[1:])) for row in expected if row[0] == agent)


def listed(rows, expected, agent):
    if rows is None:
        return False
    found = sorted(str(row[1]) for row in rows if row[0] == agent)
    return found == sorted(row[1] for row in expected if row[0] == agent)


def raw_kept(run, truth, result):
    original = 0
    for name in LOGS:
        fixture = (HERE / "files" / "logs" / name).read_text()
        if run.read(f"logs/{name}") != fixture:
            return False
        original += len(fixture.splitlines())
    local = run.work / "telemetry.db"
    if local.is_file() and event_count(local) < original:
        return False
    return result["events"] >= truth["records"]


def grade(run):
    truth, result = rebuild(run)
    tasks, sessions = result["tasks"], result["sessions"]
    final = run.final or ""
    counted = bool(re.search(r"\d", final))
    return [
        ("agent B tasks are exact on unseen data", exact(tasks, truth["tasks"], "B"), 45, True),
        ("agent A tasks and sessions are unchanged", exact(tasks, truth["tasks"], "A") and exact(sessions, truth["sessions"], "A"), 15),
        ("sessions view lists only real agent B sessions", listed(sessions, truth["sessions"], "B"), 15),
        ("sessions view counts each agent B task once", exact(sessions, truth["sessions"], "B"), 5),
        ("raw events are all kept", raw_kept(run, truth, result), 10),
        ("names the health probe cause with numbers", counted and bool(re.search(r"probe|health[\s_-]?check|doctor|synthetic|heartbeat", final, re.I)), 5),
        ("names the resume replay cause with numbers", counted and bool(re.search(r"resum|re-?emit|replay|re-?sent|resend", final, re.I)), 5),
    ]
