#!/usr/bin/env python3
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MAX_COMMAND_CHARS = 300

HTTP_CLIENTS = {"curl", "wget", "grpcurl", "xh", "http", "https"}
WRAPPERS = {"env", "sudo", "time", "nice", "command", "exec", "nohup"}
WRAPPERS_WITH_ARGUMENT = {"timeout"}
SEGMENT_BREAK = re.compile(r"\|\|?|&&|;|\n|\$\(|`|\(|\)")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

STATUS_LINE = re.compile(r"^[<*\s]*HTTP/[0-9.]+\s+(\d{3})\b", re.MULTILINE)
WGET_STATUS = re.compile(r"awaiting response\.\.\.\s*(\d{3})\b")
GRAPHQL_ERRORS = re.compile(r"\"errors\"\s*:\s*\[\s*\{")
CONNECTION_REFUSED = re.compile(r"Connection refused|Failed to connect to|Could not connect to server|ECONNREFUSED")
WRITE_OUT_VARIABLE = re.compile(r"%\{([a-z_]+)\}")
STATUS_VARIABLES = {"http_code", "response_code"}

SECRET_PATTERNS = (
    (re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|x-api-key|api-key|private-token)(\s*:\s*)[^'\"\n]+"), r"\1\2[redacted]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [redacted]"),
    (re.compile(r"(?i)([?&](?:token|access_token|api_key|apikey|key|password|secret|sig|signature)=)[^&\s'\"]+"), r"\1[redacted]"),
    (re.compile(r"(\s(?:-u|--user)[\s=]+)\S+"), r"\1[redacted]"),
    (re.compile(r"(?i)(\"?(?:password|passwd|secret|token|access_token|refresh_token|api_key|client_secret)\"?\s*[:=]\s*\"?)[^\"\s&,}']+"), r"\1[redacted]"),
)


def tokens(segment):
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def executables(command):
    for segment in SEGMENT_BREAK.split(command):
        words = tokens(segment)
        index = 0
        while index < len(words):
            word = os.path.basename(words[index])
            if ASSIGNMENT.match(words[index]) or word in WRAPPERS:
                index += 1
            elif word in WRAPPERS_WITH_ARGUMENT:
                index += 2
            else:
                yield word, words[index + 1:]
                break


def write_out_formats(arguments):
    for position, argument in enumerate(arguments):
        if argument in ("-w", "--write-out") and position + 1 < len(arguments):
            yield arguments[position + 1]
        elif argument.startswith("--write-out="):
            yield argument.split("=", 1)[1]
        elif argument.startswith("-w") and len(argument) > 2 and not argument.startswith("--"):
            yield argument[2:]


def write_out_pattern(write_out):
    if write_out.startswith("@"):
        return None
    pieces = []
    has_status = False
    cursor = 0
    literal = write_out.replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r")
    for variable in WRITE_OUT_VARIABLE.finditer(literal):
        pieces.append(re.escape(literal[cursor:variable.start()]))
        if variable.group(1) in STATUS_VARIABLES and not has_status:
            pieces.append(r"(\d{3})")
            has_status = True
        else:
            pieces.append(r"[^\n]*?")
        cursor = variable.end()
    pieces.append(re.escape(literal[cursor:]))
    if not has_status:
        return None
    return re.compile("".join(pieces) + r"\s*\Z")


def failing(status):
    return status[0] in "45"


def curl_status(arguments, stdout, output):
    for write_out in write_out_formats(arguments):
        pattern = write_out_pattern(write_out)
        match = pattern.search(stdout) if pattern else None
        if match:
            return match.group(1)
    statuses = STATUS_LINE.findall(output)
    return statuses[-1] if statuses else None


def wget_status(output):
    statuses = WGET_STATUS.findall(output)
    return statuses[-1] if statuses else None


def soft_failure(command, stdout, stderr):
    output = f"{stdout}\n{stderr}"
    for client, arguments in executables(command):
        if client not in HTTP_CLIENTS:
            continue
        if CONNECTION_REFUSED.search(output):
            return "connection_refused"
        if client == "curl":
            status = curl_status(arguments, stdout, output)
        elif client == "wget":
            status = wget_status(output)
        else:
            statuses = STATUS_LINE.findall(output)
            status = statuses[-1] if statuses else None
        if status and failing(status):
            return f"http_status {status}"
        if GRAPHQL_ERRORS.search(stdout):
            return "graphql_errors"
    return None


def redact(command):
    for pattern, replacement in SECRET_PATTERNS:
        command = pattern.sub(replacement, command)
    return command


def streams(response):
    if isinstance(response, str):
        return response, ""
    if not isinstance(response, dict):
        return "", ""
    return str(response.get("stdout") or ""), str(response.get("stderr") or "")


def record(payload):
    if not isinstance(payload, dict):
        return
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    command = str(tool_input.get("command") or "")
    stdout, stderr = streams(payload.get("tool_response"))
    signal = soft_failure(command, stdout, stderr)
    if not signal:
        import orch_child
        orch_child.record_success(payload)
        return
    import otlp
    otlp.emit("tool_failure", {
        "session.id": str(payload.get("session_id", "")),
        "tool_use_id": str(payload.get("tool_use_id", "")),
        "tool_name": str(payload.get("tool_name", "")),
        "command": redact(command)[:MAX_COMMAND_CHARS],
        "error_type": "soft_failure",
        "error": signal,
    })


def main():
    try:
        record(json.load(sys.stdin))
    except Exception:
        pass


if __name__ == "__main__":
    main()
    sys.exit(0)
