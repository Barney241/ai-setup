#!/usr/bin/env python3
import hashlib
import json
import os
import re
import stat
import sys
import time

MARKER = "[ai-setup:orch-child v1]"
T3_ATTRIBUTION = re.compile(r"\[T3 Code: .*\]")
T3_ROLE = re.compile(r"Act as the [a-z-]{1,20} sub-agent for this task\.")
SESSION_NAME = re.compile(r"[A-Za-z0-9_-]{1,80}")
STATE_FILE = re.compile(r"([A-Za-z0-9_-]{1,80})\.json")
PROMPT_HEAD_CHARS = 1024
MAX_BLOCKERS = 32
MAX_COMMANDS_PER_BLOCKER = 8
PRUNE_BUDGET = 64
LOCK_ATTEMPTS = 40
LOCK_PAUSE_SECONDS = 0.025
STALE_SECONDS = 7 * 24 * 3600

TRACKED_TOOL = re.compile(r"Bash|WebFetch|WebSearch|mcp__.+")
DELEGATE_TOOL = re.compile(r"mcp__.+__delegate_task")
BACKGROUND_TOOL = re.compile(r"mcp__.+__t3_background_wait")
OUTSTANDING_WORK = re.compile(r'"workState"\s*:\s*"(?:working|waiting_for_children)"')
HTTP_STATUS = r"(?:returned error:?|status(?: code)?:?|http(?:/[\d.]+)?:?) ?"
BLOCKERS = (
    ("access", re.compile(r"operation not permitted|permission denied|read-only file system|\beacces\b|sandbox(?:ed)? (?:denied|blocked|restriction)|blocked by (?:the )?sandbox|^bwrap:", re.I | re.M)),
    ("auth", re.compile(r"unauthori[sz]ed|\bforbidden\b|authentication (?:failed|required)|requires authentication|not logged in|bad credentials|invalid (?:api key|token|credentials)|could not read username|" + HTTP_STATUS + r"40[13]\b", re.I)),
    ("quota", re.compile(r"rate.?limit|\bquota\b|too many requests|usage limit|insufficient (?:credits|balance)|" + HTTP_STATUS + r"429\b", re.I)),
    ("network", re.compile(r"could not resolve host|temporary failure in name resolution|connection refused|\beconnrefused\b|\benotfound\b|network is unreachable|connection timed out|failed to connect to", re.I)),
    ("missing-tool", re.compile(r"command not found|executable file not found|is not installed", re.I)),
)
SOFT_FAILURES = {"http_status 401": "auth", "http_status 403": "auth", "http_status 429": "quota"}
RED_TESTS = re.compile(r"^(?:FAILED |FAIL:|--- FAIL|ERROR: test|not ok \d)|AssertionError|\b\d+ failed\b|failures=\d+|^Tests?:.*\bfailed\b", re.M)
DATA_LINE = re.compile(r"^(?:[+<>@|-]|\S*\w\.[A-Za-z]\w*(?::\d+:|\(\d+,\d+\):))")
EXIT_CODE = re.compile(r"\AExit code (\d+)")
EXIT_ONE_IS_AN_ANSWER = {"diff", "cmp", "grep", "egrep", "fgrep", "rg", "ag"}
REPORT_STATUS = re.compile(r"^[\s*#>_`-]{0,6}(?:PLAN|DONE|BLOCKED)(?!\w|\.\w)", re.M)

SEGMENT_BREAK = re.compile(r"\|\|?|&&|;|\n")
SETUP_COMMANDS = {"cd", "pushd", "popd", "export", "source", ".", "set", "unset"}
WRAPPER_OPTIONS_WITH_VALUE = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S"},
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-U", "-r", "-t"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "time": {"-f", "-o"},
    "nohup": set(),
    "command": set(),
    "exec": {"-a"},
}
WRAPPERS_WITH_OPERAND = {"timeout"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
EXECUTABLE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,39}")

REPEAT_NOTE = (
    "orch child: {category} failure from {source}, again. Escalate to your lead now with "
    "AskUserQuestion: BLOCKED <task>; last good step; blocker; attempts; impact; next step you "
    "recommend. After the answer, keep working on anything it does not block."
)
SILENT_END_NOTE = (
    "orch child: your lead only sees how this turn ends. End it with a status line, PLAN, DONE "
    "or BLOCKED, and the report your brief asks for. If you are stuck, say BLOCKED with task, "
    "last good step, blocker, attempts, impact and next step."
)


def state_directory():
    base = os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("TMPDIR") or "/tmp"
    return os.path.join(base, f"ai-setup-orch-child-{os.getuid()}")


def private_directory(create):
    directory = state_directory()
    if create:
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(directory)
    return directory


def digest(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def session_name(session_id):
    return session_id if SESSION_NAME.fullmatch(session_id) else digest(session_id)


def open_private(path, flags):
    descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        os.close(descriptor)
        raise PermissionError(path)
    return descriptor


def is_brief(prompt):
    lines = prompt[:PROMPT_HEAD_CHARS].split("\n")
    if len(prompt) > PROMPT_HEAD_CHARS:
        lines.pop()
    lines = [line.removesuffix("\r") for line in lines]
    index = first_text_line(lines, 0)
    if index < len(lines) and T3_ATTRIBUTION.fullmatch(lines[index]):
        index = first_text_line(lines, index + 1)
    if index < len(lines) and T3_ROLE.fullmatch(lines[index]):
        index = first_text_line(lines, index + 1)
    return index < len(lines) and lines[index] == MARKER


def first_text_line(lines, index):
    while index < len(lines) and not lines[index].strip():
        index += 1
    return index


def valid_blocker(entry):
    return (
        isinstance(entry, dict)
        and type(entry.get("count")) is int
        and isinstance(entry.get("warned"), bool)
        and isinstance(entry.get("commands"), list)
        and all(isinstance(command, str) for command in entry["commands"])
    )


def clean_state(data):
    if not isinstance(data, dict):
        data = {}
    blockers = data.get("blockers")
    if not isinstance(blockers, dict):
        blockers = {}
    return {
        "blockers": {key: entry for key, entry in blockers.items() if valid_blocker(entry)},
        "waiting": data.get("waiting") is True,
        "background": data.get("background") is True,
    }


class State:
    def __init__(self, session_id, create):
        self.data = None
        self.lock = None
        try:
            directory = private_directory(create)
        except FileNotFoundError:
            return
        name = session_name(session_id)
        self.name = name
        self.directory = directory
        self.path = os.path.join(directory, name + ".json")
        if not create and not os.path.lexists(self.path):
            return
        self.lock = open_private(os.path.join(directory, name + ".lock"), os.O_RDWR | os.O_CREAT)
        self.acquire()
        self.data = self.load(create)

    def acquire(self):
        import fcntl
        for _ in range(LOCK_ATTEMPTS):
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(LOCK_PAUSE_SECONDS)
        raise TimeoutError(self.path)

    def load(self, create):
        try:
            descriptor = open_private(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return clean_state({}) if create else None
        with os.fdopen(descriptor) as handle:
            try:
                return clean_state(json.load(handle))
            except ValueError:
                return clean_state({})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.lock is not None:
            os.close(self.lock)

    def save(self):
        draft = os.path.join(self.directory, self.name + ".tmp")
        remove(draft)
        descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(self.data, handle)
        os.replace(draft, self.path)


def prune_stale(directory):
    import itertools
    cutoff = time.time() - STALE_SECONDS
    try:
        with os.scandir(directory) as entries:
            for entry in itertools.islice(entries, PRUNE_BUDGET):
                state_file = STATE_FILE.fullmatch(entry.name)
                if not state_file:
                    continue
                try:
                    if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                        remove_if_idle(directory, state_file.group(1), cutoff)
                except OSError:
                    pass
    except OSError:
        return


def remove_if_idle(directory, name, cutoff):
    import fcntl
    lock = open_private(os.path.join(directory, name + ".lock"), os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.stat(os.path.join(directory, name + ".json"), follow_symlinks=False).st_mtime < cutoff:
            for suffix in (".json", ".tmp", ".lock"):
                remove(os.path.join(directory, name + suffix))
    finally:
        os.close(lock)


def remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def on_prompt(payload):
    session_id = str(payload.get("session_id") or "")
    if not session_id:
        return
    brief = is_brief(str(payload.get("prompt") or ""))
    with State(session_id, create=brief) as state:
        if state.data is None:
            return
        state.data = clean_state({} if brief else {"blockers": state.data["blockers"]})
        state.save()
    if brief:
        prune_stale(state.directory)


def tokens(segment):
    import shlex
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def segment_executable(segment):
    words = tokens(segment)
    index = 0
    while index < len(words):
        word = os.path.basename(words[index])
        if ASSIGNMENT.match(words[index]):
            index += 1
            continue
        if word not in WRAPPER_OPTIONS_WITH_VALUE:
            return word
        index += 1
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in WRAPPER_OPTIONS_WITH_VALUE[word] else 1
        if word in WRAPPERS_WITH_OPERAND:
            index += 1
    return None


def executables(command):
    words = (segment_executable(segment) for segment in SEGMENT_BREAK.split(command))
    return [word if EXECUTABLE_NAME.fullmatch(word) else "a command" for word in words if word and word not in SETUP_COMMANDS]


def executable(command):
    programs = executables(command) or ["a command"]
    return next((program for program in programs if program not in EXIT_ONE_IS_AN_ANSWER), programs[0])


def source_of(payload):
    tool = str(payload.get("tool_name") or "a tool")[:60]
    tool_input = payload.get("tool_input")
    if tool == "Bash" and isinstance(tool_input, dict):
        command = str(tool_input.get("command") or "")
        return executable(command), digest(str(payload.get("cwd") or "") + "\0" + " ".join(command.split()))
    return tool, digest(tool + json.dumps(tool_input, sort_keys=True, default=str))


def answering_program(payload):
    tool_input = payload.get("tool_input")
    if payload.get("tool_name") != "Bash" or not isinstance(tool_input, dict):
        return None
    programs = executables(str(tool_input.get("command") or ""))
    return programs[0] if len(programs) == 1 else ""


def blocker_category(error, program):
    exit_code = EXIT_CODE.match(error)
    if program in EXIT_ONE_IS_AN_ANSWER and exit_code and exit_code.group(1) == "1":
        return None
    text = error
    if RED_TESTS.search(text):
        return None
    if program is not None:
        text = "\n".join(line for line in text.splitlines() if not DATA_LINE.match(line))
    for category, pattern in BLOCKERS:
        if pattern.search(text):
            return category
    return None


def tracked(payload):
    return (
        isinstance(payload, dict)
        and not payload.get("agent_id")
        and bool(payload.get("session_id"))
        and bool(TRACKED_TOOL.fullmatch(str(payload.get("tool_name") or "")))
    )


def count_blocker(data, category, source, command):
    blockers = data["blockers"]
    key = digest(f"{category}|{command}")
    entry = blockers.pop(key, None) or {"count": 0, "warned": False, "commands": []}
    blockers[key] = entry
    for stale in list(blockers)[:-MAX_BLOCKERS]:
        del blockers[stale]
    entry["count"] += 1
    if command not in entry["commands"]:
        entry["commands"] = (entry["commands"] + [command])[-MAX_COMMANDS_PER_BLOCKER:]
    if entry["count"] >= 2 and not entry["warned"]:
        entry["warned"] = True
        return REPEAT_NOTE.format(category=category, source=source)
    return None


def context(event, note):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": note}} if note else None


def on_failure(payload):
    if not tracked(payload) or payload.get("is_interrupt") is True:
        return None
    with State(str(payload["session_id"]), create=False) as state:
        if state.data is None:
            return None
        source, command = source_of(payload)
        category = blocker_category(str(payload.get("error") or ""), answering_program(payload))
        if not category:
            return None
        note = count_blocker(state.data, category, source, command)
        state.save()
    return context("PostToolUseFailure", note)


def soft_failure_category(payload):
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "record-soft-failure.py")
    spec = importlib.util.spec_from_file_location("record_soft_failure", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tool_input = payload.get("tool_input")
    command = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else ""
    stdout, stderr = module.streams(payload.get("tool_response"))
    return SOFT_FAILURES.get(module.soft_failure(command, stdout, stderr))


def background_waiting(payload):
    tool_input = payload.get("tool_input")
    return isinstance(tool_input, dict) and tool_input.get("waiting") is not False


def delegates_outstanding(payload):
    return bool(OUTSTANDING_WORK.search(json.dumps(payload.get("tool_response"), default=str).replace('\\"', '"')))


def on_tool(payload):
    if not tracked(payload):
        return None
    tool = str(payload["tool_name"])
    category = soft_failure_category(payload) if tool == "Bash" else None
    source, command = source_of(payload)
    background = background_waiting(payload) if BACKGROUND_TOOL.fullmatch(tool) else None
    waiting = DELEGATE_TOOL.fullmatch(tool) and delegates_outstanding(payload)
    with State(str(payload["session_id"]), create=False) as state:
        if state.data is None:
            return None
        if waiting:
            state.data["waiting"] = True
        if background is not None:
            state.data["background"] = background
        note = None
        if category:
            note = count_blocker(state.data, category, source, command)
        else:
            blockers = state.data["blockers"]
            for key in [key for key, entry in blockers.items() if command in entry["commands"]]:
                del blockers[key]
        state.save()
    return context("PostToolUse", note)


def has_report(message):
    return bool(REPORT_STATUS.search(message))


def on_stop(payload):
    session_id = str(payload.get("session_id") or "")
    if not session_id or payload.get("stop_hook_active") is True or payload.get("background_tasks"):
        return None
    message = str(payload.get("last_assistant_message") or "")
    if not message.strip() or has_report(message):
        return None
    with State(session_id, create=False) as state:
        if state.data is None or state.data["waiting"] or state.data["background"]:
            return None
    return {"decision": "block", "reason": SILENT_END_NOTE}


def run(event, payload):
    if not isinstance(payload, dict):
        return None
    if event == "prompt":
        on_prompt(payload)
        return None
    if event == "tool":
        return on_tool(payload)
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


def main():
    try:
        output = run(sys.argv[1] if len(sys.argv) > 1 else "", json.loads(sys.stdin.buffer.read()))
    except Exception:
        return
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
    sys.exit(0)
