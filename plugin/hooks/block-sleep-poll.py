#!/usr/bin/env python3
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from shell_text import executed_scripts

COMMAND_START = r"(?:^|[\n;&|({!]|\b(?:do|then|else|time)\s|\btimeout\s+\S+\s)[ \t]*"

LOOP_PART = re.compile(COMMAND_START + r"(?P<word>until|while|for|done|sleep\s+(?P<seconds>\$\S*|\d+)(?P<unit>[smhd]?))(?=[\s;&|)]|$)")

DETACHED_LAUNCH = re.compile(r"(^|[\s;&|('\"])(setsid|nohup|systemd-run)\s")

BACKGROUND_GROUP = re.compile(r"\([^()]*\)\s*&(?!&)")

UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}

SHORTEST_POLL_SECONDS = 5

LONGEST_SINGLE_SLEEP_SECONDS = 59

HINT = (
    "Waiting in the foreground holds the turn, and each further check replays the whole context. "
    "A background Bash task re-invokes you when it exits, so never poll its output file. "
    "To wait on a detached job, have it touch a .done file and run the until-loop on that file in one Bash call "
    "with run_in_background: true. "
    "Under T3, then call t3_background_wait with taskIds: [\"<id that Bash call returned>\"]."
)


def sleep_seconds(part):
    if part["seconds"].startswith("$"):
        return None
    return int(part["seconds"]) * UNIT_SECONDS[part["unit"]]


def foreground_wait(script):
    depth = 0
    position = 0
    while part := LOOP_PART.search(script, position):
        position = part.end("word")
        word = part["word"]
        if word == "done":
            depth = max(0, depth - 1)
        elif word in ("until", "while", "for"):
            depth += 1
        else:
            seconds = sleep_seconds(part)
            if depth and (seconds is None or seconds >= SHORTEST_POLL_SECONDS):
                return "a foreground polling loop with sleep"
            if seconds and seconds > LONGEST_SINGLE_SLEEP_SECONDS:
                return "a foreground sleep of a minute or more"
    return None


def is_monitor_call(tool_input):
    return "timeout_ms" in tool_input or "persistent" in tool_input


def find_foreground_wait(tool_input):
    if tool_input.get("run_in_background") or is_monitor_call(tool_input):
        return None
    command = tool_input.get("command") or ""
    if DETACHED_LAUNCH.search(command):
        return None
    for script in executed_scripts(command):
        found = foreground_wait(BACKGROUND_GROUP.sub("", script))
        if found:
            return found
    return None


def block(found, session_id):
    import otlp
    otlp.emit("hook_block", {"session.id": session_id, "hook": "block-sleep-poll", "reason": found})
    print(f"BLOCKED: {found}.", file=sys.stderr)
    print(HINT, file=sys.stderr)
    sys.exit(2)


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    if payload.get("tool_name") != "Bash":
        sys.exit(0)
    found = find_foreground_wait(payload.get("tool_input") or {})
    if found:
        block(found, payload.get("session_id", ""))
    sys.exit(0)


if __name__ == "__main__":
    main()
