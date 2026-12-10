#!/usr/bin/env python3
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MAX_TAIL_CHARS = 1500
MAX_COMMAND_CHARS = 300

HTTP_CLIENT = re.compile(r"(?:^|[\s|;&(`$])(?:curl|wget|grpcurl|xh|http|https)(?:\s|$)")

SIGNALS = (
    ("http_status", re.compile(r"\bHTTP/[0-9.]+\s+([45]\d\d)\b")),
    ("http_status", re.compile(r"\bhttp(?:_code|_status|[ _]?status)?\s*[=:]\s*([45]\d\d)\b", re.IGNORECASE)),
    ("graphql_errors", re.compile(r"\"errors\"\s*:\s*\[\s*\{")),
    ("connection_refused", re.compile(r"Connection refused|Failed to connect to|Could not connect to server|ECONNREFUSED")),
)


def soft_failure(command, output):
    if not HTTP_CLIENT.search(command):
        return None
    for kind, pattern in SIGNALS:
        match = pattern.search(output)
        if match:
            status = match.group(1) if match.groups() else ""
            return f"{kind} {status}".strip()
    return None


def response_text(response):
    if isinstance(response, str):
        return response
    if not isinstance(response, dict):
        return ""
    return "\n".join(str(response.get(key) or "") for key in ("stdout", "stderr"))


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    command = str((payload.get("tool_input") or {}).get("command") or "")
    output = response_text(payload.get("tool_response"))
    signal = soft_failure(command, output)
    if not signal:
        return
    import otlp
    otlp.emit("tool_failure", {
        "session.id": payload.get("session_id", ""),
        "tool_use_id": payload.get("tool_use_id", ""),
        "tool_name": payload.get("tool_name", ""),
        "command": command[:MAX_COMMAND_CHARS],
        "error_type": "soft_failure",
        "error": f"{signal}: {output[-MAX_TAIL_CHARS:]}",
    })


if __name__ == "__main__":
    main()
    sys.exit(0)
