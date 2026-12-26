#!/usr/bin/env python3
import importlib.util
import json
import os
import sys

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOK_DIR)


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HOOK_DIR, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    session_id = payload.get("session_id", "")

    if tool_name in {"Read", "Edit", "MultiEdit", "Write", "NotebookEdit", "Bash"}:
        secrets = load_module("block_secrets", "block-secrets.py")
        secrets.SESSION["id"] = session_id
        if tool_name == "Bash":
            secrets.check_bash(tool_input.get("command") or "", payload.get("cwd") or os.getcwd())
        else:
            secrets.check_file_tool(tool_input)

    if tool_name in {"Read", "Bash"}:
        papercuts = load_module("block_papercuts_dump", "block-papercuts-dump.py")
        papercuts.SESSION["id"] = session_id
        if tool_name == "Bash":
            papercuts.check_bash(tool_input.get("command") or "")
        else:
            papercuts.check_read(tool_input)

    if tool_name == "Bash":
        sleep_poll = load_module("block_sleep_poll", "block-sleep-poll.py")
        found = sleep_poll.find_foreground_wait(tool_input)
        if found:
            sleep_poll.block(found, session_id)

        command = tool_input.get("command") or ""
        fixed = load_module("fix_tail_count", "fix-tail-count.py").fix_tail_count(command)
        if fixed != command:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": {**tool_input, "command": fixed}}}))

    sys.exit(0)


if __name__ == "__main__":
    main()
