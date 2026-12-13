#!/usr/bin/env python3
import fcntl
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time

MARKER = "[ai-setup:orch-child v1]"
T3_ATTRIBUTION = re.compile(r"^\[T3 Code: .*\]$")
PROMPT_HEAD_CHARS = 1024
ERROR_EDGE_CHARS = 4000
REPORT_EDGE_CHARS = 1500
MAX_COMMANDS_PER_BLOCKER = 8
STALE_SECONDS = 7 * 24 * 3600

BLOCKERS = (
    ("access", re.compile(r"operation not permitted|permission denied|read-only file system|\beacces\b|\bsandbox", re.I)),
    ("auth", re.compile(r"unauthori[sz]ed|\bforbidden\b|authentication (?:failed|required)|requires authentication|not logged in|bad credentials|invalid (?:api key|token|credentials)|could not read username", re.I)),
    ("quota", re.compile(r"rate.?limit|\bquota\b|too many requests|usage limit|insufficient (?:credits|balance)", re.I)),
    ("network", re.compile(r"could not resolve host|temporary failure in name resolution|connection refused|\beconnrefused\b|\benotfound\b|network is unreachable|connection timed out|failed to connect to", re.I)),
    ("missing-tool", re.compile(r"command not found|executable file not found|is not installed", re.I)),
)
RED_TESTS = re.compile(r"^(?:FAILED|FAIL:|--- FAIL|ERROR: test)|AssertionError|\b\d+ failed\b|failures=\d+|^Tests?:.*\bfailed\b", re.I | re.M)
REPORT_STATUS = re.compile(r"^[\s*#>_`-]{0,6}(?:PLAN|DONE|BLOCKED)\b", re.M)
WRAPPERS = {"env", "sudo", "time", "nice", "command", "exec", "nohup"}
WRAPPERS_WITH_ARGUMENT = {"timeout"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
EXECUTABLE_NAME = re.compile(r"^[A-Za-z0-9_.+-]{1,40}$")

REPEAT_NOTE = (
    "orch child: this is a repeated {category} failure from {source}. If you cannot clear it "
    "yourself now, escalate to your lead at once with AskUserQuestion: task, last good step, "
    "blocker, attempts, impact, recommended next step. Keep working on anything it does not block."
)
SILENT_END_NOTE = (
    "orch child: your lead only sees how this turn ends. End it with a status line, PLAN, DONE "
    "or BLOCKED, and the report your brief asks for. If you are stuck, say BLOCKED with task, "
    "last good step, blocker, attempts, impact and next step."
)


def state_directory():
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(base, f"ai-setup-orch-child-{os.getuid()}")


def digest(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def state_path(session_id):
    return os.path.join(state_directory(), digest(session_id) + ".json")


def is_brief(prompt):
    lines = prompt[:PROMPT_HEAD_CHARS].splitlines()
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index < len(lines) and T3_ATTRIBUTION.match(lines[index].strip()):
        index += 1
        while index < len(lines) and not lines[index].strip():
            index += 1
    return index < len(lines) and lines[index].strip() == MARKER


class State:
    def __init__(self, path, create):
        self.path = path
        self.handle = None
        self.data = None
        if create:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        else:
            try:
                descriptor = os.open(path, os.O_RDWR)
            except FileNotFoundError:
                return
        self.handle = os.fdopen(descriptor, "r+")
        fcntl.flock(self.handle, fcntl.LOCK_EX)
        try:
            self.data = json.loads(self.handle.read() or "{}")
        except ValueError:
            self.data = {}
        self.data.setdefault("blockers", {})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.handle:
            self.handle.close()

    def save(self):
        self.handle.seek(0)
        self.handle.truncate()
        json.dump(self.data, self.handle)
        self.handle.flush()


def prune_stale(directory, keep):
    cutoff = time.time() - STALE_SECONDS
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        try:
            if entry.path != keep and entry.stat().st_mtime < cutoff:
                os.unlink(entry.path)
        except OSError:
            pass


def on_prompt(payload):
    session_id = str(payload.get("session_id") or "")
    if not session_id:
        return
    path = state_path(session_id)
    brief = is_brief(str(payload.get("prompt") or ""))
    with State(path, create=brief) as state:
        if state.data is None:
            return
        state.data["blockers"] = {}
        state.save()
    if brief:
        prune_stale(state_directory(), path)


def executable(command):
    try:
        words = shlex.split(command.split("\n", 1)[0])
    except ValueError:
        words = command.split()
    index = 0
    while index < len(words):
        word = os.path.basename(words[index])
        if ASSIGNMENT.match(words[index]) or word in WRAPPERS:
            index += 1
        elif word in WRAPPERS_WITH_ARGUMENT:
            index += 2
        else:
            return word if EXECUTABLE_NAME.match(word) else "a command"
    return "a command"


def source_of(payload):
    tool = str(payload.get("tool_name") or "a tool")[:60]
    tool_input = payload.get("tool_input")
    if tool == "Bash" and isinstance(tool_input, dict):
        command = str(tool_input.get("command") or "")
        return executable(command), digest(" ".join(command.split()))
    return tool, digest(tool + json.dumps(tool_input, sort_keys=True, default=str))


def blocker_category(error):
    text = error if len(error) <= 2 * ERROR_EDGE_CHARS else error[:ERROR_EDGE_CHARS] + "\n" + error[-ERROR_EDGE_CHARS:]
    if RED_TESTS.search(text):
        return None
    for category, pattern in BLOCKERS:
        if pattern.search(text):
            return category
    return None


def on_failure(payload):
    if not isinstance(payload, dict) or payload.get("is_interrupt") is True:
        return None
    session_id = str(payload.get("session_id") or "")
    if not session_id:
        return None
    with State(state_path(session_id), create=False) as state:
        if state.data is None:
            return None
        category = blocker_category(str(payload.get("error") or ""))
        if not category:
            return None
        source, command = source_of(payload)
        key = digest(f"{category}|{source}")
        entry = state.data["blockers"].setdefault(key, {"count": 0, "warned": False, "commands": []})
        entry["count"] += 1
        if command not in entry["commands"]:
            entry["commands"] = (entry["commands"] + [command])[-MAX_COMMANDS_PER_BLOCKER:]
        note = None
        if entry["count"] >= 2 and not entry["warned"]:
            entry["warned"] = True
            note = REPEAT_NOTE.format(category=category, source=source)
        state.save()
    if not note:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PostToolUseFailure", "additionalContext": note}}


def on_success(payload):
    if not isinstance(payload, dict):
        return
    session_id = str(payload.get("session_id") or "")
    if not session_id:
        return
    with State(state_path(session_id), create=False) as state:
        if state.data is None or not state.data["blockers"]:
            return
        _, command = source_of(payload)
        recovered = [key for key, entry in state.data["blockers"].items() if command in entry.get("commands", [])]
        if not recovered:
            return
        for key in recovered:
            del state.data["blockers"][key]
        state.save()


def has_report(message):
    text = message if len(message) <= 2 * REPORT_EDGE_CHARS else message[:REPORT_EDGE_CHARS] + "\n" + message[-REPORT_EDGE_CHARS:]
    return bool(REPORT_STATUS.search(text))


def on_stop(payload):
    session_id = str(payload.get("session_id") or "")
    if not session_id or payload.get("stop_hook_active") is True or payload.get("background_tasks"):
        return None
    if not os.path.exists(state_path(session_id)):
        return None
    message = str(payload.get("last_assistant_message") or "")
    if not message.strip() or has_report(message):
        return None
    return {"decision": "block", "reason": SILENT_END_NOTE}


def run(event, payload):
    if not isinstance(payload, dict):
        return None
    if event == "prompt":
        on_prompt(payload)
        return None
    if event == "stop":
        return on_stop(payload)
    return None


def report_failure(payload):
    try:
        output = on_failure(payload)
    except Exception:
        return
    if output:
        print(json.dumps(output))


def record_success(payload):
    try:
        on_success(payload)
    except Exception:
        pass


def main():
    try:
        output = run(sys.argv[1] if len(sys.argv) > 1 else "", json.load(sys.stdin))
    except Exception:
        return
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
    sys.exit(0)
