#!/usr/bin/env python3
import argparse
import bisect
import collections
import datetime
import glob
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill import BATCH_SIZE, parse_ts, project_for, record, resource_logs, send

HISTORY_PREFIX = "history:"
CLAUDE_HISTORY_FILES = ["~/.claude/history.jsonl", "~/.claude-hub/history.jsonl", "~/.claude-nextap/history.jsonl"]
CODEX_SESSIONS = "~/.codex/sessions"
T3_STATE = "~/.t3/userdata/state.sqlite"
SESSION_GAP = datetime.timedelta(minutes=30)
ATTRIBUTION_LEAD = datetime.timedelta(minutes=5)
ATTRIBUTION_TAIL = datetime.timedelta(hours=3)
CLAUDE_PR_MARKER = '"Generated with Claude Code" in:body'
CLAUDE_COMMIT_MARKER = "Co-Authored-By: Claude"
GITHUB_COMMITTER = "noreply@github.com"
TASK_LENGTH = 100
CHANGED_LINES_CAP = 2000
SEARCH_ATTEMPTS = 4
SEARCH_BACKOFF_SECONDS = 30


class ClickHouse:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def post(self, sql, body=b"", **settings):
        params = urllib.parse.urlencode({"query": sql, **settings})
        request = urllib.request.Request(f"{self.url}/?{params}", data=body or None, method="POST")
        with urllib.request.urlopen(request, timeout=300) as response:
            return response.read().decode()

    def rows(self, sql):
        return [line.split("\t") for line in self.post(sql + " FORMAT TabSeparated").splitlines() if line]

    def scalar(self, sql):
        rows = self.rows(sql)
        return rows[0][0] if rows else ""

    def insert(self, table, rows):
        if rows:
            body = "\n".join(json.dumps(row) for row in rows).encode()
            self.post(f"INSERT INTO {table} FORMAT JSONEachRow", body, date_time_input_format="best_effort")

    def purge(self, table):
        self.post(f"ALTER TABLE {table} DELETE WHERE startsWith(session_id, '{HISTORY_PREFIX}')", mutations_sync="2")


class HistorySession:
    def __init__(self, session_id, project, title="", branch=""):
        self.session_id = session_id
        self.project = project
        self.title = title
        self.branch = branch
        self.prompts = []
        self.tools = []
        self.commits = []
        self.pull_requests = []

    @property
    def started(self):
        return self.prompts[0][0]

    @property
    def ended(self):
        return self.prompts[-1][0]


def read_claude_history(paths):
    entries = []
    for path in paths:
        path = os.path.expanduser(path)
        if not os.path.exists(path):
            continue
        with open(path, errors="replace") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                    moment = datetime.datetime.fromtimestamp(entry["timestamp"] / 1000, datetime.timezone.utc)
                except (ValueError, KeyError, TypeError):
                    continue
                text = entry.get("display") or ""
                if text.strip():
                    entries.append((moment, entry.get("sessionId") or "", entry.get("project") or "", text))
    entries.sort(key=lambda entry: entry[0])
    return entries


def group_sessions(entries):
    projects = {}
    sessions = {}
    open_by_project = {}
    for moment, session_id, path, text in entries:
        if path not in projects:
            projects[path] = project_for(path) or "unattributed"
        if not session_id:
            current = open_by_project.get(path)
            if current is None or moment - current.ended > SESSION_GAP:
                session_id = f"{projects[path]}-{int(moment.timestamp())}"
                open_by_project[path] = sessions.setdefault(session_id, HistorySession(session_id, projects[path]))
            session_id = open_by_project[path].session_id
        session = sessions.setdefault(session_id, HistorySession(session_id, projects[path]))
        session.prompts.append((moment, text))
    return list(sessions.values())


def read_t3_threads(path, cutoff):
    if not os.path.exists(path):
        return []
    database = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    sessions = {}
    for thread_id, title, branch, worktree, root in database.execute(
        "SELECT t.thread_id, t.title, coalesce(t.branch, ''), coalesce(t.worktree_path, ''), coalesce(p.workspace_root, '') "
        "FROM projection_threads t JOIN projection_thread_sessions s USING (thread_id) "
        "LEFT JOIN projection_projects p USING (project_id) WHERE s.provider_name = 'claudeAgent'"
    ):
        sessions[thread_id] = HistorySession(f"t3-{thread_id}", project_for(worktree or root) or "unattributed", title, branch)
    for thread_id, created, text in database.execute(
        "SELECT thread_id, created_at, text FROM projection_thread_messages WHERE role = 'user' ORDER BY created_at"
    ):
        if thread_id in sessions and text.strip():
            sessions[thread_id].prompts.append((parse_ts(created), text))
    started = {}
    for thread_id, kind, created, call_id, status in database.execute(
        "SELECT thread_id, kind, created_at, json_extract(payload_json, '$.toolCallId'), json_extract(payload_json, '$.status') "
        "FROM projection_thread_activities WHERE kind IN ('tool.started', 'tool.completed') ORDER BY created_at"
    ):
        if thread_id not in sessions:
            continue
        moment = parse_ts(created)
        if kind == "tool.started":
            started[call_id] = moment
        elif status in ("completed", "failed"):
            duration = moment - started.get(call_id, moment)
            sessions[thread_id].tools.append((moment, status == "completed", int(duration.total_seconds() * 1000)))
    database.close()
    return [s for s in sessions.values() if s.prompts and s.started < cutoff]


def git_repositories(roots):
    for root in roots:
        for marker in glob.glob(os.path.join(os.path.expanduser(root), "**", ".git"), recursive=True):
            if "/node_modules/" not in marker and "/.claude/worktrees/" not in marker:
                yield os.path.dirname(marker)


def changed_lines(numstat):
    total = 0
    for line in numstat:
        added, deleted, _ = (line.split("\t", 2) + ["", ""])[:3]
        if added.isdigit() and deleted.isdigit():
            total += int(added) + int(deleted)
    return min(total, CHANGED_LINES_CAP)


def claude_commits(roots, authors, until):
    seen = {}
    for repository in git_repositories(roots):
        log = subprocess.run(
            ["git", "-C", repository, "log", "--all", "-E", "-i", f"--until={until.isoformat()}",
             *[f"--author={author}" for author in authors], f"--grep={CLAUDE_COMMIT_MARKER}",
             "--numstat", "--format=%x1e%aI%x09%ce%x09%s"],
            capture_output=True, text=True, errors="replace",
        ).stdout
        project = project_for(repository)
        for block in log.split("\x1e")[1:]:
            header, *numstat = block.strip("\n").split("\n")
            authored, committer, subject = header.split("\t", 2)
            if GITHUB_COMMITTER not in committer:
                seen.setdefault((authored, subject), (parse_ts(authored), project, changed_lines(numstat)))
    return list(seen.values())


def github_search(query):
    items, page = [], 1
    while True:
        for attempt in range(SEARCH_ATTEMPTS):
            result = subprocess.run(
                ["gh", "api", "-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=100", "-f", f"page={page}"],
                capture_output=True, text=True,
            )
            if result.returncode == 0:
                break
            if attempt == SEARCH_ATTEMPTS - 1:
                sys.exit(f"GitHub search failed: {result.stderr.strip()}")
            time.sleep(SEARCH_BACKOFF_SECONDS)
        batch = json.loads(result.stdout)["items"]
        items.extend(batch)
        if len(batch) < 100 or len(items) >= 1000:
            return items
        page += 1


def claude_pull_requests(since, until):
    found = {}
    month = since.replace(day=1)
    while month < until:
        following = (month + datetime.timedelta(days=32)).replace(day=1)
        window = f"{month.isoformat()}..{(min(following, until) - datetime.timedelta(days=1)).isoformat()}"
        for item in github_search(f"author:@me is:pr created:{window} {CLAUDE_PR_MARKER}"):
            moment = parse_ts(item["created_at"])
            if moment.date() < until:
                found[item["html_url"]] = (moment, item["repository_url"].rsplit("/", 1)[-1], 0)
        month = following
    return list(found.values())


class SessionIndex:
    def __init__(self, sessions):
        self.sessions = sorted(sessions, key=lambda session: session.started)
        self.starts = [session.started for session in self.sessions]
        self.longest = max((s.ended - s.started for s in self.sessions), default=datetime.timedelta(0))

    def active_at(self, moment):
        index = bisect.bisect_right(self.starts, moment + ATTRIBUTION_LEAD) - 1
        horizon = moment - self.longest - ATTRIBUTION_TAIL
        while index >= 0 and self.starts[index] >= horizon:
            if moment <= self.sessions[index].ended + ATTRIBUTION_TAIL:
                return self.sessions[index]
            index -= 1
        return None


def attribute(sessions, events, kind):
    by_project = collections.defaultdict(list)
    for session in sessions:
        by_project[session.project].append(session)
    project_indexes = {project: SessionIndex(items) for project, items in by_project.items()}
    fleet_index = SessionIndex(sessions)
    outcome = collections.Counter()
    for moment, project, lines in events:
        session = project_indexes[project].active_at(moment) if project in project_indexes else None
        outcome["same_project" if session else "other_project"] += 1
        session = session or fleet_index.active_at(moment)
        if session:
            getattr(session, kind).append((moment, lines))
        else:
            outcome["other_project"] -= 1
            outcome["dropped"] += 1
    return outcome


def task_of(text):
    return re.sub(r"\s+", " ", text)[:TASK_LENGTH]


def rollup_rows(session, host, account, timezone, refreshed):
    stamp = lambda moment: moment.astimezone(timezone).strftime("%Y-%m-%d %H:%M:%S.%f")
    session_id = HISTORY_PREFIX + session.session_id
    common = {"session_id": session_id, "agent": "claude", "host": host, "account": account, "project": session.project}
    summary = {
        **common,
        "branch": session.branch, "t3_title": session.title, "task": task_of(session.prompts[0][1]),
        "started": stamp(session.started), "ended": stamp(max([session.ended, *(t[0] for t in session.tools)])),
        "prompts": len(session.prompts), "tool_calls": len(session.tools),
        "tool_failures": sum(1 for _, succeeded, _ in session.tools if not succeeded), "requests": 0,
        "input_tokens": 0, "cached_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0, "total_tokens": 0,
        "api_usd": None, "init_tokens": 0, "tool_minutes": sum(t[2] for t in session.tools) / 60000,
        "top_phase": "", "api_errors": 0,
        "commits": len(session.commits), "pull_requests": len(session.pull_requests),
        "lines_changed": sum(lines for _, lines in session.commits),
        "refreshed_at": refreshed,
    }
    per_day = collections.defaultdict(collections.Counter)
    for moment, _ in session.prompts:
        per_day[moment.astimezone(timezone).date()]["prompts"] += 1
    for moment, lines in session.commits:
        per_day[moment.astimezone(timezone).date()]["commits"] += 1
        per_day[moment.astimezone(timezone).date()]["lines_changed"] += lines
    for moment, _ in session.pull_requests:
        per_day[moment.astimezone(timezone).date()]["pull_requests"] += 1
    for moment, succeeded, duration_ms in session.tools:
        counts = per_day[moment.astimezone(timezone).date()]
        counts["tool_calls"] += 1
        counts["tool_failures"] += not succeeded
        counts["tool_ms"] += duration_ms
    daily = [{
        **common, "day": day.isoformat(),
        "prompts": counts["prompts"], "tool_calls": counts["tool_calls"], "tool_failures": counts["tool_failures"],
        "tool_minutes": counts["tool_ms"] / 60000, "wait_minutes": 0,
        "api_errors": 0, "rate_limits": 0,
        "commits": counts["commits"], "pull_requests": counts["pull_requests"], "lines_changed": counts["lines_changed"],
        "refreshed_at": refreshed,
    } for day, counts in sorted(per_day.items())]
    return summary, daily


def known_sessions(clickhouse, agent):
    return {row[0] for row in clickhouse.rows(
        f"SELECT DISTINCT session_id FROM ai.session_rollup FINAL WHERE agent = '{agent}' "
        f"UNION DISTINCT SELECT DISTINCT session_id FROM ai.event_log WHERE agent = '{agent}'"
    )}


def import_claude(args, clickhouse):
    cutoff = parse_ts(clickhouse.scalar(
        f"SELECT toString(min(started), 'UTC') FROM ai.session_rollup FINAL "
        f"WHERE agent = 'claude' AND NOT startsWith(session_id, '{HISTORY_PREFIX}')"
    ) + "+00:00")
    timezone = zoneinfo.ZoneInfo(clickhouse.scalar("SELECT timezone()"))
    account = args.account or clickhouse.scalar(
        "SELECT topK(1)(account)[1] FROM ai.session_rollup FINAL "
        f"WHERE agent = 'claude' AND host = '{args.host}' AND account != ''"
    )
    known = known_sessions(clickhouse, "claude")
    sessions = [
        s for s in group_sessions(read_claude_history(CLAUDE_HISTORY_FILES))
        if s.started < cutoff and s.session_id not in known
    ]
    linked_threads = {row[0] for row in clickhouse.rows("SELECT DISTINCT t3_thread_id FROM ai.session_context WHERE t3_thread_id != ''")}
    threads = [s for s in read_t3_threads(os.path.expanduser(T3_STATE), cutoff) if s.session_id[len("t3-"):] not in linked_threads]
    sessions += threads
    first = min(s.started for s in sessions)
    commits = claude_commits(args.repo_root, args.author, cutoff)
    commits = [c for c in commits if first - ATTRIBUTION_LEAD <= c[0] < cutoff]
    pull_requests = [] if args.skip_github else claude_pull_requests(first.date(), cutoff.date())
    commit_outcome = attribute(sessions, commits, "commits")
    pull_request_outcome = attribute(sessions, pull_requests, "pull_requests")

    refreshed = datetime.datetime.now(timezone).strftime("%Y-%m-%d %H:%M:%S")
    summaries, daily = [], []
    for session in sessions:
        summary, days = rollup_rows(session, args.host, account, timezone, refreshed)
        summaries.append(summary)
        daily.extend(days)

    months = collections.defaultdict(collections.Counter)
    for session in sessions:
        counts = months[session.started.astimezone(timezone).strftime("%Y-%m")]
        counts["sessions"] += 1
        counts["prompts"] += len(session.prompts)
        counts["commits"] += len(session.commits)
        counts["pull_requests"] += len(session.pull_requests)
        counts["lines_changed"] += sum(lines for _, lines in session.commits)
    print(f"claude history before {cutoff.astimezone(timezone):%Y-%m-%d %H:%M}, host {args.host}, account {account}")
    print(f"  sessions {len(sessions)} ({len(threads)} from T3), prompts {sum(len(s.prompts) for s in sessions)}")
    print(f"  tool calls {sum(len(s.tools) for s in sessions)}, failed {sum(1 for s in sessions for t in s.tools if not t[1])}")
    for label, outcome in (("commits", commit_outcome), ("pull requests", pull_request_outcome)):
        print(f"  {label}: {dict(outcome)}")
    print("month\tsessions\tprompts\tcommits\tpull_requests\tlines_changed")
    for month in sorted(months):
        counts = months[month]
        print(f"{month}\t{counts['sessions']}\t{counts['prompts']}\t{counts['commits']}\t{counts['pull_requests']}\t{counts['lines_changed']}")

    if args.dry_run:
        return
    for table in ("ai.session_rollup", "ai.session_daily"):
        clickhouse.purge(table)
    for start in range(0, len(summaries), BATCH_SIZE * 4):
        clickhouse.insert("ai.session_rollup", summaries[start : start + BATCH_SIZE * 4])
    for start in range(0, len(daily), BATCH_SIZE * 4):
        clickhouse.insert("ai.session_daily", daily[start : start + BATCH_SIZE * 4])
    print(f"inserted {len(summaries)} session rows and {len(daily)} daily rows")


class CodexSession:
    def __init__(self, path):
        self.path = path
        self.session_id = ""
        self.cwd = ""
        self.source = ""
        self.requests = {}
        self.prompts = []

    def first_seen(self):
        moments = [r["ts"] for r in self.requests.values()] + [p["ts"] for p in self.prompts]
        return min(moments) if moments else None


def read_codex(path):
    session = CodexSession(path)
    model = ""
    with open(path, errors="replace") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            payload = entry.get("payload") or {}
            kind = entry.get("type")
            if kind == "session_meta":
                session.session_id = payload.get("id", "")
                session.cwd = payload.get("cwd", "")
                session.source = (payload.get("originator") or "").replace(" ", "_")
            elif kind == "turn_context":
                model = payload.get("model") or model
            elif kind == "token_usage_record" and payload.get("response_id"):
                usage = payload.get("usage") or {}
                session.requests.setdefault(payload["response_id"], {
                    "ts": parse_ts(entry["timestamp"]),
                    "model": model,
                    "input": usage.get("input_tokens", 0),
                    "cached": usage.get("cached_input_tokens", 0),
                    "cache_write": usage.get("cache_write_input_tokens", 0),
                    "output": usage.get("output_tokens", 0),
                    "reasoning": usage.get("reasoning_output_tokens", 0),
                })
            elif kind == "event_msg" and payload.get("type") == "item_completed":
                item = payload.get("item") or {}
                if item.get("type") == "UserMessage":
                    text = "\n".join(part.get("text", "") for part in item.get("content") or [] if part.get("type") == "text")
                    if text.strip():
                        session.prompts.append({"ts": parse_ts(entry["timestamp"]), "prompt": text})
    return session


def codex_records(session, account):
    common = {"conversation.id": session.session_id, "user.email": account, "originator": session.source, "origin": "backfill"}
    for request in session.requests.values():
        yield record(request["ts"], "codex.sse_event", {
            **common,
            "event.name": "codex.sse_event",
            "event.kind": "response.completed",
            "event.timestamp": request["ts"].isoformat(),
            "model": request["model"],
            "input_token_count": request["input"],
            "cached_token_count": request["cached"],
            "cache_write_token_count": request["cache_write"],
            "output_token_count": request["output"],
            "reasoning_token_count": request["reasoning"],
        })
    for prompt in session.prompts:
        yield record(prompt["ts"], "codex.user_prompt", {
            **common,
            "event.name": "codex.user_prompt",
            "model": next(iter(session.requests.values()), {}).get("model", ""),
            "prompt": prompt["prompt"],
            "prompt_length": len(prompt["prompt"]),
        })


def import_codex(args, clickhouse):
    endpoint = os.environ.get("AI_SETUP_TELEMETRY_ENDPOINT", "")
    if not endpoint and not args.dry_run:
        sys.exit("codex import needs AI_SETUP_TELEMETRY_ENDPOINT")
    cutoff = parse_ts(clickhouse.scalar(
        f"SELECT toString(min(started), 'UTC') FROM ai.session_rollup FINAL WHERE agent = 'codex' AND host = '{args.host}'"
    ) + "+00:00")
    oldest = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=args.max_age_days)
    account = args.account or clickhouse.scalar(
        f"SELECT topK(1)(account)[1] FROM ai.session_rollup FINAL WHERE agent = 'codex' AND account != ''"
    )
    known = known_sessions(clickhouse, "codex")
    totals = collections.Counter()
    by_day = collections.defaultdict(collections.Counter)
    batch, contexts = [], []

    def flush():
        payload = []
        if batch:
            payload.append(resource_logs("codex-backfill", args.host, batch))
        if contexts:
            payload.append(resource_logs("ai-setup", args.host, contexts))
        if payload and not args.dry_run:
            send(endpoint, payload)
        batch.clear()
        contexts.clear()

    for path in sorted(glob.glob(os.path.join(os.path.expanduser(CODEX_SESSIONS), "*", "*", "*", "rollout-*.jsonl"))):
        session = read_codex(path)
        started = session.first_seen()
        if not session.session_id or not started or session.session_id in known:
            continue
        if started >= cutoff:
            continue
        if started < oldest:
            totals["sessions_too_old"] += 1
            continue
        totals["sessions"] += 1
        for entry in codex_records(session, account):
            batch.append(entry)
        totals["requests"] += len(session.requests)
        totals["prompts"] += len(session.prompts)
        day = started.date().isoformat()
        by_day[day]["sessions"] += 1
        by_day[day]["requests"] += len(session.requests)
        by_day[day]["tokens"] += sum(r["input"] + r["output"] for r in session.requests.values())
        project = project_for(session.cwd)
        if project:
            contexts.append(record(started, "session_context", {
                "session.id": session.session_id, "project": project, "origin": "backfill",
            }))
        if len(batch) + len(contexts) >= BATCH_SIZE:
            flush()
    flush()

    print(f"{'dry run: ' if args.dry_run else ''}codex sessions before {cutoff:%Y-%m-%d %H:%M} UTC, account {account}")
    for key in ("sessions", "sessions_too_old", "requests", "prompts"):
        print(f"  {key}: {totals[key]}")
    print("day\tsessions\trequests\ttokens")
    for day in sorted(by_day):
        counts = by_day[day]
        print(f"{day}\t{counts['sessions']}\t{counts['requests']}\t{counts['tokens']}")


def main():
    parser = argparse.ArgumentParser(
        description="Recover agent history from before telemetry began: Claude prompt history with the commits and "
        "pull requests Claude made go into the rollups as history: sessions, older Codex sessions are replayed as OTLP."
    )
    parser.add_argument("part", choices=["claude", "codex"], help="which history to import")
    parser.add_argument("--dry-run", action="store_true", help="report what would be imported, write nothing")
    parser.add_argument("--host", default=socket.gethostname(), help="host.name to record")
    parser.add_argument("--account", default="", help="account to record, defaults to the host's most common one")
    parser.add_argument("--clickhouse-url", default="http://127.0.0.1:8123", help="ClickHouse HTTP URL with insert rights")
    parser.add_argument("--repo-root", action="append", default=None, help="where to look for git repositories (repeatable)")
    parser.add_argument("--author", action="append", default=None, help="git author pattern for your commits (repeatable)")
    parser.add_argument("--skip-github", action="store_true", help="do not search GitHub for pull requests")
    parser.add_argument("--max-age-days", type=int, default=85, help="codex: skip sessions older than the detail retention")
    args = parser.parse_args()
    args.repo_root = args.repo_root or ["~/Projects"]
    if args.part == "claude" and not args.author:
        sys.exit("claude import needs --author, a git author pattern matching your commits")

    clickhouse = ClickHouse(args.clickhouse_url)
    if args.part == "claude":
        import_claude(args, clickhouse)
    else:
        import_codex(args, clickhouse)


if __name__ == "__main__":
    main()
