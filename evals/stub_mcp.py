#!/usr/bin/env python3
import json
import re
import sys


def matches(condition, arguments):
    return all(re.search(pattern, json.dumps(arguments.get(key, ""))) for key, pattern in condition.items())


def answer(tool, arguments, seen):
    properties = tool["inputSchema"].get("properties", {})
    unknown = [key for key in arguments if key not in properties]
    if unknown:
        accepted = ", ".join(sorted(properties))
        return f"Invalid parameters for tool '{tool['name']}': Unknown argument \"{unknown[0]}\". Accepted arguments: {accepted}.", True
    missing = [key for key in tool["inputSchema"].get("required", []) if key not in arguments]
    if missing:
        return f"Invalid parameters for tool '{tool['name']}': Missing key\n  at {json.dumps(missing[:1])}", True
    for reply in tool.get("replies", []):
        if matches(reply.get("match", {}), arguments) and seen <= reply.get("until_call", seen):
            text = reply["text"]
            return (text if isinstance(text, str) else json.dumps(text)), bool(reply.get("error"))
    return "{}", False


def main():
    spec_path, log_path = sys.argv[1:3]
    with open(spec_path) as handle:
        tools = {tool["name"]: tool for tool in json.load(handle)["tools"]}
    counts = {}
    for line in sys.stdin:
        request = json.loads(line)
        method, identifier = request.get("method"), request.get("id")
        if identifier is None:
            continue
        result = {}
        if method == "initialize":
            result = {
                "protocolVersion": request["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "t3-code", "version": "0"},
            }
        elif method == "tools/list":
            result = {"tools": [{k: tool[k] for k in ("name", "description", "inputSchema")} for tool in tools.values()]}
        elif method == "tools/call":
            name, arguments = request["params"]["name"], request["params"].get("arguments") or {}
            counts[name] = counts.get(name, 0) + 1
            text, failed = answer(tools[name], arguments, counts[name])
            with open(log_path, "a") as log:
                log.write(json.dumps({"tool": name, "arguments": arguments, "reply": text, "error": failed}) + "\n")
            result = {"content": [{"type": "text", "text": text}], "isError": failed}
        print(json.dumps({"jsonrpc": "2.0", "id": identifier, "result": result}), flush=True)


if __name__ == "__main__":
    main()
