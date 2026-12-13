#!/usr/bin/env python3
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import orch_child
import otlp

MAX_ERROR_CHARS = 1500
MAX_COMMAND_CHARS = 300


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(payload, dict):
        return
    orch_child.report_failure(payload)
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    otlp.emit("tool_failure", {
        "session.id": payload.get("session_id", ""),
        "tool_use_id": payload.get("tool_use_id", ""),
        "tool_name": payload.get("tool_name", ""),
        "command": str(tool_input.get("command") or tool_input.get("file_path") or "")[:MAX_COMMAND_CHARS],
        "error": str(payload.get("error", ""))[:MAX_ERROR_CHARS],
        "is_interrupt": str(payload.get("is_interrupt", "")),
    })


if __name__ == "__main__":
    main()
    sys.exit(0)
