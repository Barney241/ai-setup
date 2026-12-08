#!/usr/bin/env python3
import argparse
import collections
import datetime
import glob
import gzip
import json
import os
import re
import socket
import subprocess
import sys
import urllib.parse
import urllib.request

DEFAULT_CONFIG_DIRS = ["~/.claude", "~/.claude-hub", "~/.claude-nextap"]
BATCH_SIZE = 500
SESSION_QUERY_CHUNK = 400
SKIPPED_PROMPT_PREFIXES = ("<local-command-stdout>", "<local-command-stderr>", "[Request interrupted")
DEFAULT_QUERY_SOURCE = "sdk"


def parse_ts(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def unix_nanos(moment):
    return int(moment.timestamp() * 1_000_000_000)


def minute_of(moment):
    return int(moment.timestamp()) // 60 * 60


class Session:
    def __init__(self, session_id, config_dir):
        self.session_id = session_id
        self.config_dir = config_dir
        self.cwd = ""
        self.branch = ""
        self.requests = {}
        self.prompts = []
        self.tools = []

    def first_seen(self):
        moments = [r["ts"] for r in self.requests.values()] + [p["ts"] for p in self.prompts]
        return min(moments) if moments else None


def prompt_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(block.get("type") == "tool_result" for block in content):
        return None
    texts = [block.get("text", "") for block in content if block.get("type") == "text"]
    return "\n".join(texts) if texts else None


def is_real_prompt(entry, text):
    if text is None or not text.strip():
        return False
    if entry.get("isMeta") or entry.get("isCompactSummary") or entry.get("isVisibleInTranscriptOnly"):
        return False
    return not text.startswith(SKIPPED_PROMPT_PREFIXES)


def read_transcript(path, config_dir):
    session = Session(os.path.basename(path)[: -len(".jsonl")], config_dir)
    query_sources = {}
    tool_uses = {}
    with open(path, errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            kind = entry.get("type")
            if kind == "api-request":
                query_sources[entry.get("id")] = entry.get("querySource") or DEFAULT_QUERY_SOURCE
                continue
            if kind not in ("user", "assistant") or entry.get("isSidechain") or not entry.get("timestamp"):
                continue
            session.cwd = entry.get("cwd") or session.cwd
            session.branch = entry.get("gitBranch") or session.branch
            moment = parse_ts(entry["timestamp"])
            message = entry.get("message") or {}
            if kind == "assistant":
                collect_assistant(session, entry, message, moment, query_sources, tool_uses)
            else:
                collect_user(session, entry, message, moment, tool_uses)
    return session


def collect_assistant(session, entry, message, moment, query_sources, tool_uses):
    usage = message.get("usage") or {}
    message_id = message.get("id")
    model = message.get("model", "")
    if message_id and usage and model != "<synthetic>":
        session.requests[message_id] = {
            "ts": session.requests.get(message_id, {}).get("ts", moment),
            "model": model,
            "source": query_sources.get(entry.get("requestRef"), DEFAULT_QUERY_SOURCE),
            "input_tokens": usage.get("input_tokens", 0),
            "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
            "cache_creation_tokens": usage.get("cache_creation_input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
        }
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            tool_uses[block.get("id")] = (block.get("name", ""), block.get("input"), moment)


def collect_user(session, entry, message, moment, tool_uses):
    content = message.get("content")
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                collect_tool_result(session, block, moment, tool_uses)
    text = prompt_text(message)
    if is_real_prompt(entry, text):
        session.prompts.append({"ts": moment, "prompt": text})


def collect_tool_result(session, block, moment, tool_uses):
    use = tool_uses.get(block.get("tool_use_id"))
    if not use:
        return
    name, tool_input, started = use
    session.tools.append({
        "ts": moment,
        "tool_name": name,
        "tool_use_id": block.get("tool_use_id"),
        "success": not block.get("is_error", False),
        "duration_ms": max(int((moment - started).total_seconds() * 1000), 0),
        "tool_input": json.dumps(tool_input) if tool_input is not None else "",
    })


def discover(config_dirs):
    for config_dir in config_dirs:
        root = os.path.expanduser(config_dir)
        for path in sorted(glob.glob(os.path.join(root, "projects", "*", "*.jsonl"))):
            yield path, root


class Telemetry:
    def __init__(self, query_url):
        self.query_url = query_url.rstrip("/")

    def rows(self, sql):
        params = urllib.parse.urlencode({"user": "agent", "default_format": "TabSeparated"})
        request = urllib.request.Request(f"{self.query_url}/?{params}", data=sql.encode())
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read().decode()
        return [line.split("\t") for line in body.splitlines() if line]

    def per_session(self, sql_template, session_ids):
        ids = sorted(session_ids)
        for start in range(0, len(ids), SESSION_QUERY_CHUNK):
            chunk = ids[start : start + SESSION_QUERY_CHUNK]
            quoted = ",".join("'" + re.sub(r"[^0-9a-zA-Z-]", "", value) + "'" for value in chunk)
            yield from self.rows(sql_template.format(ids=quoted))


def load_coverage(telemetry, session_ids):
    covered = collections.defaultdict(set)
    for session_id, minutes in telemetry.per_session(
        "SELECT session_id, arrayStringConcat(groupUniqArray(toUnixTimestamp(toStartOfMinute(ts))), ',') "
        "FROM ai.event_log WHERE agent = 'claude' AND session_id IN ({ids}) GROUP BY session_id",
        session_ids,
    ):
        covered[session_id] = {int(value) for value in minutes.split(",") if value}
    with_context = {row[0] for row in telemetry.per_session(
        "SELECT DISTINCT session_id FROM ai.event_log WHERE event = 'session_context' AND session_id IN ({ids})",
        session_ids,
    )}
    rolled_up = {row[0] for row in telemetry.per_session(
        "SELECT session_id FROM ai.session_rollup FINAL WHERE session_id IN ({ids})",
        session_ids,
    )}
    accounts = {row[0]: row[1] for row in telemetry.per_session(
        "SELECT session_id, anyIf(account, account != '') FROM ai.event_log "
        "WHERE agent = 'claude' AND session_id IN ({ids}) GROUP BY session_id",
        session_ids,
    ) if len(row) > 1 and row[1]}
    return covered, with_context, rolled_up, accounts


def chunks(values):
    ordered = sorted(values)
    for start in range(0, len(ordered), SESSION_QUERY_CHUNK):
        yield ordered[start : start + SESSION_QUERY_CHUNK]


def load_recorded(telemetry, sessions, covered, window):
    request_keys, tool_ids = set(), set()
    for session in sessions:
        minutes = covered.get(session.session_id, set())
        request_keys |= {request_key(r) for r in session.requests.values() if missed(r, minutes, window)}
        tool_ids |= {t["tool_use_id"] for t in session.tools if missed(t, minutes, window)}
    recorded = set()
    for chunk in chunks(request_keys):
        tuples = ",".join("(" + ",".join(str(int(n)) for n in key) + ")" for key in chunk)
        recorded |= {tuple(map(int, row)) for row in telemetry.rows(
            "SELECT DISTINCT input_tokens, cached_tokens, cache_write_tokens, output_tokens FROM ai.event_log "
            f"WHERE event = 'claude_code.api_request' AND (input_tokens, cached_tokens, cache_write_tokens, output_tokens) IN ({tuples})"
        )}
    for chunk in chunks(tool_ids):
        quoted = ",".join("'" + re.sub(r"[^0-9a-zA-Z_-]", "", value) + "'" for value in chunk)
        recorded |= {row[0] for row in telemetry.rows(
            f"SELECT DISTINCT tool_use_id FROM ai.event_log WHERE event = 'claude_code.tool_result' AND tool_use_id IN ({quoted})"
        )}
    return recorded


def project_for(cwd):
    match = re.search(r"/\.t3/worktrees/([^/]+)(/|$)", cwd) or re.search(r"/([^/]+)/\.claude/worktrees/", cwd)
    if match:
        return match.group(1)
    if os.path.isdir(cwd):
        common = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True,
        ).stdout.strip()
        if common.endswith("/.git"):
            return os.path.basename(os.path.dirname(common))
    if not cwd or cwd == "/tmp" or cwd.startswith(("/tmp/", "/var/tmp")):
        return ""
    return os.path.basename(cwd.rstrip("/"))


def attribute(name, value):
    return {"key": name, "value": {"stringValue": str(value)}}


def record(moment, body, attributes):
    return {
        "timeUnixNano": str(unix_nanos(moment)),
        "observedTimeUnixNano": str(unix_nanos(moment)),
        "body": {"stringValue": body},
        "attributes": [attribute(name, value) for name, value in attributes.items() if value != ""],
    }


def request_key(request):
    return (
        request["input_tokens"],
        request["cache_read_tokens"],
        request["cache_creation_tokens"],
        request["output_tokens"],
    )


def missed(item, covered, window):
    oldest, cutoff = window
    return oldest <= item["ts"] < cutoff and minute_of(item["ts"]) not in covered


def claude_records(session, account, covered, recorded, window):
    def request_missed(request):
        return missed(request, covered, window) and request_key(request) not in recorded

    def tool_missed(tool):
        return missed(tool, covered, window) and tool["tool_use_id"] not in recorded

    def prompt_missed(prompt):
        return missed(prompt, covered, window)

    common = {"session.id": session.session_id, "user.email": account, "origin": "backfill"}
    for request in filter(request_missed, session.requests.values()):
        yield "api_request", request, record(request["ts"], "claude_code.api_request", {
            **common,
            "event.name": "api_request",
            "event.timestamp": request["ts"].isoformat(),
            "model": request["model"],
            "query_source": request["source"],
            "input_tokens": request["input_tokens"],
            "cache_read_tokens": request["cache_read_tokens"],
            "cache_creation_tokens": request["cache_creation_tokens"],
            "output_tokens": request["output_tokens"],
        })
    for prompt in filter(prompt_missed, session.prompts):
        yield "user_prompt", prompt, record(prompt["ts"], "claude_code.user_prompt", {
            **common,
            "event.name": "user_prompt",
            "prompt": prompt["prompt"],
            "prompt_length": len(prompt["prompt"]),
        })
    for tool in filter(tool_missed, session.tools):
        yield "tool_result", tool, record(tool["ts"], "claude_code.tool_result", {
            **common,
            "event.name": "tool_result",
            "tool_name": tool["tool_name"],
            "tool_use_id": tool["tool_use_id"],
            "success": "true" if tool["success"] else "false",
            "duration_ms": tool["duration_ms"],
            "tool_input": tool["tool_input"],
        })


def context_record(session):
    project = project_for(session.cwd)
    started = session.first_seen()
    if not project or not started:
        return None
    return record(started, "session_context", {
        "session.id": session.session_id,
        "project": project,
        "branch": session.branch,
        "origin": "backfill",
    })


def resource_logs(service, host, records):
    return {
        "resource": {"attributes": [attribute("service.name", service), attribute("host.name", host)]},
        "scopeLogs": [{"scope": {"name": "ai-setup-backfill"}, "logRecords": records}],
    }


def send(endpoint, payload):
    request = urllib.request.Request(
        f"{endpoint.rstrip('/')}/v1/logs",
        data=gzip.compress(json.dumps({"resourceLogs": payload}).encode()),
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        response.read()


def flush(endpoint, host, claude, contexts, dry_run):
    payload = []
    if claude:
        payload.append(resource_logs("claude-code", host, claude))
    if contexts:
        payload.append(resource_logs("ai-setup", host, contexts))
    if payload and not dry_run:
        send(endpoint, payload)


def account_defaults(sessions, accounts):
    votes = collections.defaultdict(collections.Counter)
    for session in sessions:
        if session.session_id in accounts:
            votes[session.config_dir][accounts[session.session_id]] += 1
    return {config_dir: counter.most_common(1)[0][0] for config_dir, counter in votes.items()}


def main():
    parser = argparse.ArgumentParser(description="Replay Claude transcripts the collector missed into telemetry.")
    parser.add_argument("--dry-run", action="store_true", help="count what would be sent, send nothing")
    parser.add_argument("--host", default=socket.gethostname(), help="host.name to record")
    parser.add_argument("--config-dir", action="append", help="Claude config dir to scan (repeatable)")
    parser.add_argument("--settle-minutes", type=int, default=60, help="skip events newer than this, live export may still deliver them")
    parser.add_argument("--max-age-days", type=int, default=85, help="skip events older than this, their detail rows may have expired so coverage is unknown")
    args = parser.parse_args()

    endpoint = os.environ.get("AI_SETUP_TELEMETRY_ENDPOINT", "")
    query_url = os.environ.get("AI_SETUP_TELEMETRY_QUERY_URL", "")
    if not query_url or (not endpoint and not args.dry_run):
        sys.exit("backfill needs AI_SETUP_TELEMETRY_ENDPOINT and AI_SETUP_TELEMETRY_QUERY_URL")

    sessions = [read_transcript(path, root) for path, root in discover(args.config_dir or DEFAULT_CONFIG_DIRS)]
    sessions = [s for s in sessions if s.requests or s.prompts]
    telemetry = Telemetry(query_url)
    covered, with_context, rolled_up, accounts = load_coverage(telemetry, {s.session_id for s in sessions})
    defaults = account_defaults(sessions, accounts)

    now = datetime.datetime.now(datetime.timezone.utc)
    window = (now - datetime.timedelta(days=args.max_age_days), now - datetime.timedelta(minutes=args.settle_minutes))
    recorded = load_recorded(telemetry, sessions, covered, window)
    totals = collections.Counter()
    by_day = collections.defaultdict(collections.Counter)
    claude, contexts = [], []
    for session in sessions:
        if session.session_id in rolled_up and session.session_id not in covered:
            totals["sessions_expired"] += 1
            continue
        account = accounts.get(session.session_id) or defaults.get(session.config_dir, "")
        emitted = 0
        for kind, item, entry in claude_records(session, account, covered.get(session.session_id, set()), recorded, window):
            claude.append(entry)
            emitted += 1
            totals[kind] += 1
            by_day[item["ts"].date().isoformat()][kind] += 1
            if kind == "api_request":
                by_day[item["ts"].date().isoformat()]["tokens"] += (
                    item["input_tokens"] + item["cache_read_tokens"] + item["cache_creation_tokens"] + item["output_tokens"]
                )
        if emitted:
            totals["sessions_touched"] += 1
            if session.session_id not in covered:
                totals["sessions_new"] += 1
            if session.session_id not in with_context:
                context = context_record(session)
                if context:
                    contexts.append(context)
                    totals["session_context"] += 1
        if len(claude) + len(contexts) >= BATCH_SIZE:
            flush(endpoint, args.host, claude, contexts, args.dry_run)
            claude, contexts = [], []
    flush(endpoint, args.host, claude, contexts, args.dry_run)

    print(f"{'dry run: ' if args.dry_run else ''}scanned {len(sessions)} sessions")
    for key in ("sessions_touched", "sessions_new", "sessions_expired", "api_request", "user_prompt", "tool_result", "session_context"):
        print(f"  {key}: {totals[key]}")
    print("day\tapi_request\tuser_prompt\ttool_result\ttokens")
    for day in sorted(by_day):
        counts = by_day[day]
        print(f"{day}\t{counts['api_request']}\t{counts['user_prompt']}\t{counts['tool_result']}\t{counts['tokens']}")


if __name__ == "__main__":
    main()
