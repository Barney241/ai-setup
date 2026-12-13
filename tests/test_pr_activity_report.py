import json
import os
import shutil
import subprocess
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "telemetry" / "reports"
SCHEMA = ROOT / "telemetry" / "schema.sql"
DAYS = 7

OTEL_TABLES = """
CREATE DATABASE otel;
CREATE TABLE otel.otel_logs (Timestamp DateTime64(9), ServiceName LowCardinality(String), Body String,
    ResourceAttributes Map(LowCardinality(String), String), LogAttributes Map(LowCardinality(String), String))
    ENGINE = MergeTree ORDER BY Timestamp;
CREATE TABLE otel.otel_traces (Timestamp DateTime64(9), ServiceName LowCardinality(String), SpanName LowCardinality(String),
    ResourceAttributes Map(LowCardinality(String), String), SpanAttributes Map(LowCardinality(String), String), Duration UInt64)
    ENGINE = MergeTree ORDER BY Timestamp;
CREATE TABLE otel.otel_metrics_sum (TimeUnix DateTime64(9), ServiceName LowCardinality(String), MetricName String,
    ResourceAttributes Map(LowCardinality(String), String), Attributes Map(LowCardinality(String), String), Value Float64)
    ENGINE = MergeTree ORDER BY TimeUnix;
"""


def clickhouse_local():
    if shutil.which("clickhouse-local"):
        return ["clickhouse-local"]
    if shutil.which("clickhouse"):
        return ["clickhouse", "local"]
    return None


class Telemetry:
    def __init__(self, base):
        self.base = base
        self.rows = []

    def stamp(self, minutes, extra_microseconds=0):
        moment = self.base + timedelta(minutes=minutes, microseconds=extra_microseconds)
        return moment.strftime("%Y-%m-%d %H:%M:%S.%f") + "000"

    def emit(self, service, at, attributes, body=""):
        self.rows.append({
            "Timestamp": at,
            "ServiceName": service,
            "Body": body,
            "ResourceAttributes": {"host.name": "fixture"},
            "LogAttributes": attributes,
        })

    def context(self, session, project):
        self.emit("ai-setup", self.stamp(-1), {"session.id": session, "project": project}, body="session_context")

    def tool(self, session, minutes, name, arguments, *, codex=False, tool_use_id=None, output="",
             duration_ms=0, success=True, origin="live", extra_microseconds=0):
        text = arguments if isinstance(arguments, str) else json.dumps(arguments)
        at = self.stamp(minutes, extra_microseconds)
        if codex:
            self.emit("codex_exec", at, {
                "event.name": "codex.tool_result",
                "conversation.id": session,
                "tool_name": name,
                "arguments": text,
                "output": output,
                "duration_ms": str(duration_ms),
                "success": "true" if success else "false",
            })
            return
        self.emit("claude-code", at, {
            "event.name": "claude_code.tool_result",
            "session.id": session,
            "tool_name": name,
            "tool_input": text,
            "tool_use_id": tool_use_id or f"toolu_{uuid.uuid4().hex}",
            "duration_ms": str(duration_ms),
            "success": "true" if success else "false",
            "origin": origin,
        })

    def request(self, session, minutes, cost, *, source="sdk", tokens=100):
        self.emit("claude-code", self.stamp(minutes), {
            "event.name": "claude_code.api_request",
            "session.id": session,
            "model": "fixture-model",
            "query_source": source,
            "cost_usd": str(cost),
            "input_tokens": str(tokens),
        })

    def response(self, session, minutes, text):
        self.emit("claude-code", self.stamp(minutes), {
            "event.name": "claude_code.assistant_response",
            "session.id": session,
            "response": text,
        })


def build_flow(t):
    s = "flow-session"
    t.context(s, "flow")
    t.request(s, 0.0, "1.00")
    t.tool(s, 1.0, "Edit", {"file_path": "a.go"})
    t.request(s, 1.1, "1.00")
    t.tool(s, 2.0, "Bash", {"command": "go test ./..."}, duration_ms=60000)
    t.request(s, 2.1, "0.50")
    t.tool(s, 4.0, "Read", {"file_path": "a.go"}, duration_ms=60000)
    t.tool(s, 5.0, "Bash", {"command": "go vet ./..."}, duration_ms=60000)
    t.request(s, 5.1, "0.25", source="agent:custom")
    t.tool(s, 13.0, "Agent", {"description": "Sol review of the diff", "prompt": "Find defects."}, duration_ms=600000)
    t.request(s, 13.1, "0.25")
    t.tool(s, 14.0, "Edit", {"file_path": "a.go"})
    t.request(s, 14.1, "2.00")
    t.tool(s, 15.0, "Bash", {"command": "git push -u origin feat/x"})
    t.tool(s, 16.0, "mcp__t3-code__pull_request_create", {"title": "feat: x", "head": "feat/x", "base": "main", "body": "Why."})
    t.request(s, 16.1, "0.10")
    t.tool(s, 17.0, "mcp__t3-code__watch_pull_request", {"url": "https://github.com/o/r/pull/41", "until": "checks"})
    t.request(s, 17.1, "0.10")
    t.tool(s, 18.0, "mcp__t3-code__ci_logs", {"number": 41, "check": "test"})
    t.request(s, 18.1, "0.40")
    t.tool(s, 19.0, "Edit", {"file_path": "b.go"})
    t.request(s, 19.1, "0.60")
    t.tool(s, 20.0, "Bash", {"command": "go test ./..."})
    t.tool(s, 21.0, "Bash", {"command": "git push"})
    t.tool(s, 22.0, "mcp__t3-code__pull_request_read", {"number": 41, "include": ["threads"]})
    t.tool(s, 23.0, "Edit", {"file_path": "c.go"})
    t.request(s, 23.1, "0.70")
    t.tool(s, 24.0, "Bash", {"command": "git push"})
    t.response(s, 24.5, "Pushed https://github.com/o/r/pull/41 head abcdef1234.")
    t.tool(s, 25.0, "mcp__t3-code__pull_request_respond",
           {"number": 41, "reviewThreadId": "T1", "body": "Fixed in abcdef1234. The guard now checks nil."})
    t.request(s, 25.1, "0.30")
    t.tool(s, 26.0, "mcp__t3-code__pull_request_respond",
           {"number": 41, "reviewThreadId": "T2", "body": "Declined: the retry is by design."})
    t.tool(s, 27.0, "mcp__t3-code__pull_request_respond",
           {"number": 41, "reviewThreadId": "T3", "body": "Thanks, looking into it."})
    t.tool(s, 28.0, "mcp__t3-code__pull_request_respond",
           {"number": 41, "reviewThreadId": "T1", "body": "Fixed in abcdef1234, docs updated too."})
    t.request(s, 29.0, "0.20", source="compact")


def build_replay(t):
    codex = "replay-codex"
    t.context(codex, "replay")
    test_run = {"cmd": "go test ./..."}
    t.tool(codex, 1.0, "exec_command", test_run, codex=True, output="ok")
    t.tool(codex, 1.0, "exec_command", test_run, codex=True, output="ok", extra_microseconds=300000)
    for _ in range(2):
        t.tool(codex, 3.0, "exec_command", {"cmd": "go test ./pkg"}, codex=True, output="ok", duration_ms=900)
    t.tool(codex, 5.0, "exec_command", {"cmd": "go test ./cmd"}, codex=True, output="ok", success=True)
    t.tool(codex, 5.0, "exec_command", {"cmd": "go test ./cmd"}, codex=True, output="ok", success=False)

    claude = "replay-claude"
    t.context(claude, "replay")
    t.tool(claude, 1.0, "Edit", {"file_path": "a.go"}, tool_use_id="toolu_dup")
    t.tool(claude, 1.5, "Edit", {"file_path": "a.go"}, tool_use_id="toolu_dup", origin="backfill")
    t.tool(claude, 2.0, "Edit", {"file_path": "b.go"})


def build_nested(t):
    s = "nested-session"
    t.context(s, "nested")
    t.tool(s, 2.0, "Grep", {"pattern": "parse"}, duration_ms=60000)
    t.tool(s, 3.0, "Read", {"file_path": "parser.go"}, duration_ms=120000)
    t.tool(s, 11.0, "Agent", {"description": "Explore the parser", "prompt": "Map it."}, duration_ms=600000)
    t.tool(s, 20.0, "Agent", {"description": "Quick lookup", "prompt": "Answer."}, duration_ms=30000)
    t.tool(s, 31.0, "Bash", {"command": "git status"}, duration_ms=60000)
    t.tool(s, 40.0, "Agent", {"description": "Neon review", "prompt": "Review the diff."}, duration_ms=600000)


def build_switch(t):
    s = "switch-session"
    t.context(s, "switch")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_respond",
           {"number": 7, "reviewThreadId": "S1", "body": "Fixed in 1111111aaa."})
    t.response(s, 1.5, "PR https://github.com/o/r/pull/7 head 1111111aaa is current.")
    t.tool(s, 2.0, "mcp__t3-code__pull_request_read", {"number": 8, "include": ["threads"]})
    t.tool(s, 3.0, "Edit", {"file_path": "x.go"})
    t.request(s, 3.1, "1.00")
    t.tool(s, 4.0, "mcp__t3-code__pull_request_read", {"number": 7})
    t.tool(s, 5.0, "Edit", {"file_path": "y.go"})
    t.request(s, 5.1, "2.00")
    t.tool(s, 6.0, "Bash", {"command": "git log --oneline -3"})
    t.tool(s, 7.0, "Bash", {"command": "git status"})
    t.tool(s, 8.0, "Bash", {"command": "git -C ../other commit -m wip"})
    t.tool(s, 9.0, "Bash", {"command": "git rev-parse HEAD"})
    t.request(s, 9.1, "3.00")
    t.response(s, 10.0, "Child finished. PR https://github.com/o/r/pull/9, head 2222222bbb, checks green.")
    t.tool(s, 11.0, "Bash", {"command": "git push"})
    t.tool(s, 12.0, "Edit", {"file_path": "z.go"})
    t.request(s, 12.1, "4.00")
    t.tool(s, 13.0, "mcp__t3-code__pull_request_read", {"number": 9})
    t.request(s, 13.1, "5.00")

    linked = "switch-linked"
    t.context(linked, "switch")
    t.tool(linked, 1.0, "mcp__t3-code__pull_request_read", {"number": 12})
    t.response(linked, 2.0, "Done. PR https://github.com/o/r/pull/12, head 3333333ccc.")
    t.request(linked, 2.1, "1.00")


def build_evidence(t):
    s = "evidence-session"
    t.context(s, "evidence")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_read", {"number": 21})
    t.tool(s, 2.0, "exec_command", {"cmd": "gh pr view 21 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "6" * 40 + '"}')
    t.tool(s, 3.0, "mcp__t3-code__pull_request_respond",
           {"number": 21, "reviewThreadId": "E1", "body": "Fixed in 5555555 back in the first round."})
    t.request(s, 3.1, "1.00")
    t.tool(s, 4.0, "Bash", {"command": "git push"}, success=False)
    t.tool(s, 4.05, "Edit", {"file_path": "a.go"})
    t.request(s, 4.1, "2.00")
    t.tool(s, 5.0, "exec_command", {"cmd": "gh pr view 21 --json headRefOid; gh pr view 22 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "7" * 40 + '"}\n{"headRefOid":"' + "8" * 40 + '"}')
    t.request(s, 5.1, "4.00")

    green = "green-ci-session"
    t.context(green, "evidence")
    t.tool(green, 1.0, "mcp__t3-code__pull_request_read", {"number": 31})
    t.tool(green, 2.0, "mcp__t3-code__ci_logs", {"number": 31, "check": "test"}, codex=True,
           output="conclusion: success\nAll 42 tests passed")
    t.request(green, 2.02, "0.40")
    t.tool(green, 2.05, "Read", {"file_path": "a.go"})
    t.request(green, 2.1, "0.10")
    t.tool(green, 3.0, "mcp__t3-code__ci_logs", {"number": 31, "check": "lint"}, codex=True,
           output="conclusion: failure\nlint failed")
    t.request(green, 3.1, "0.80")
    t.tool(green, 4.0, "mcp__t3-code__ci_logs", {"number": 31, "check": "lint"}, codex=True,
           output="conclusion: success\nlint passed")
    t.tool(green, 4.05, "Read", {"file_path": "b.go"})
    t.request(green, 4.1, "0.15")

    replies = "failed-reply-session"
    t.context(replies, "replies")
    t.tool(replies, 0.5, "mcp__t3-code__pull_request_create", {"title": "x", "head": "x", "base": "main"}, success=False)
    t.tool(replies, 0.55, "Read", {"file_path": "a.go"})
    t.request(replies, 0.6, "0.25")
    t.tool(replies, 1.0, "mcp__t3-code__pull_request_respond",
           {"number": 51, "reviewThreadId": "F1", "body": "Declined: this is by design."})
    t.tool(replies, 2.0, "mcp__t3-code__pull_request_respond",
           {"number": 51, "reviewThreadId": "F1", "body": "Fixed in 9999999."}, success=False)


def build_flags(t):
    s = "flags-session"
    t.context(s, "flags")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_read", {"number": 7})
    t.tool(s, 2.0, "exec_command",
           {"cmd": "gh pr view --repo o/r 7 --json headRefOid; gh pr view --repo o/r 8 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "a" * 40 + '"}\n{"headRefOid":"' + "b" * 40 + '"}')
    t.request(s, 2.1, "1.00")
    t.tool(s, 3.0, "mcp__t3-code__pull_request_read", {"number": 9})
    t.tool(s, 4.0, "exec_command",
           {"cmd": "gh pr view --json headRefOid --jq .headRefOid; gh pr view 9 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "c" * 40 + '"}\n{"headRefOid":"' + "d" * 40 + '"}')
    t.request(s, 4.1, "2.00")
    t.tool(s, 5.0, "exec_command", {"cmd": "gh pr view --repo o/r 9 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "e" * 40 + '"}')
    t.request(s, 5.1, "4.00")
    t.tool(s, 6.0, "exec_command", {"cmd": "gh pr view --json headRefOid; gh pr checks 10"}, codex=True,
           output='{"headRefOid":"' + "9" * 40 + '"}\nall checks passing')
    t.request(s, 6.1, "8.00")
    t.tool(s, 7.0, "exec_command", {"cmd": "gh pr view https://github.com/o/r/pull/10 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "1" * 40 + '"}')
    t.request(s, 7.1, "16.00")


def build_cited(t):
    s = "cited-session"
    t.context(s, "cited")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_read", {"number": 61})
    t.tool(s, 2.0, "exec_command", {"cmd": "gh pr view 61 --json headRefOid"}, codex=True,
           output='{"headRefOid":"' + "f" * 40 + '"}')
    t.tool(s, 3.0, "mcp__t3-code__pull_request_respond",
           {"number": 61, "reviewThreadId": "C1", "body": "Round one was https://github.com/o/r/pull/61 head 5151515, now gone."})
    t.tool(s, 3.05, "Edit", {"file_path": "a.go"})
    t.request(s, 3.1, "1.00")


def build_mixed_ci(t):
    s = "mixed-ci-session"
    t.context(s, "mixedci")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_read", {"number": 71})
    t.tool(s, 2.0, "mcp__t3-code__ci_logs", {"number": 71, "check": "test"}, codex=True,
           output="conclusion: failure\ntests failed")
    t.request(s, 2.1, "1.00")
    t.tool(s, 3.0, "mcp__t3-code__ci_logs", {"number": 71, "check": "failure-tests"}, codex=True,
           output="job failure-tests\nconclusion: success")
    t.tool(s, 3.05, "Read", {"file_path": "a.go"})
    t.request(s, 3.1, "2.00")


def build_code_mode(t):
    s = "code-mode-session"
    t.context(s, "codemode")
    t.tool(s, 2.5, "exec_command", {"cmd": "cat a.go"}, codex=True, output="package a", duration_ms=60000)
    t.tool(s, 3.0, "exec", "await exec_command({cmd: 'cat a.go'})", codex=True, output="package a", duration_ms=120000)
    t.tool(s, 10.0, "exec", "await view_image({path: 'shot.png'})", codex=True, output="ok", duration_ms=60000)

    tie = "tie-session"
    t.context(tie, "tie")
    t.tool(tie, 10.0, "Bash", {"command": "ls"}, duration_ms=60000)
    t.tool(tie, 10.0, "Agent", {"description": "Explore the layout", "prompt": "Map it."}, duration_ms=120000)
    t.tool(tie, 20.0, "Read", {"file_path": "a.go"}, duration_ms=60000)
    t.tool(tie, 20.0, "Agent", {"description": "Sol review", "prompt": "Review the diff."}, duration_ms=120000)

    overlap = "overlap-session"
    t.context(overlap, "overlap")
    t.tool(overlap, 3.0, "Read", {"file_path": "big.log"}, duration_ms=120000)
    t.tool(overlap, 3.5, "Agent", {"description": "Quick lookup", "prompt": "Answer."}, duration_ms=60000)

    outer = "outer-only-session"
    t.context(outer, "outeronly")
    t.tool(outer, 5.0, "Agent", {"description": "Quick lookup", "prompt": "Answer."}, duration_ms=60000)
    t.tool(outer, 6.0, "Agent", {"description": "Plan the change", "prompt": "Delegate a lookup."}, duration_ms=180000)


def build_deep_nesting(t):
    s = "deep-session"
    t.context(s, "deep")
    t.tool(s, 2.0, "Read", {"file_path": "a.go"}, duration_ms=60000)
    t.tool(s, 5.0, "Grep", {"pattern": "x"}, duration_ms=60000)
    t.tool(s, 6.0, "Agent", {"description": "Explore callers", "prompt": "Map it."}, duration_ms=300000)
    t.tool(s, 8.0, "Bash", {"command": "go test ./..."}, duration_ms=60000)
    t.tool(s, 10.0, "Agent", {"description": "Sol review", "prompt": "Review the diff."}, duration_ms=540000)
    t.request(s, 10.1, "1.00")
    t.tool(s, 11.0, "Read", {"file_path": "b.go"}, duration_ms=30000)
    t.request(s, 11.1, "2.00")


def build_defect(t):
    s = "defect-session"
    t.context(s, "defect")
    t.tool(s, 1.0, "mcp__t3-code__pull_request_read", {"number": 5, "include": ["threads"]})
    t.tool(s, 2.0, "Edit", {"file_path": "a.go"})
    t.tool(s, 3.0, "Bash", {"command": "git commit -am 'fix: address review finding, fixed in 4444444'"})
    t.tool(s, 4.0, "Bash", {"command": "git push"})
    t.tool(s, 5.0, "mcp__t3-code__pull_request_respond",
           {"number": 5, "reviewThreadId": "D1", "body": "Not a bug, but fixed the wording anyway."})
    t.tool(s, 6.0, "mcp__t3-code__pull_request_respond",
           {"number": 5, "reviewThreadId": "D2", "body": "Pushed a change."})
    t.tool(s, 7.0, "mcp__t3-code__pull_request_respond",
           {"number": 5, "reviewThreadId": "D3", "body": "Agreed, but not fixed yet."})
    t.tool(s, 8.0, "mcp__t3-code__pull_request_respond",
           {"number": 5, "reviewThreadId": "D4", "body": "This hasn't been addressed yet."})
    t.tool(s, 9.0, "mcp__t3-code__pull_request_respond",
           {"number": 5, "reviewThreadId": "D5", "body": "Good catch, this should be fixed tomorrow."})


def build_window(t):
    s = "window-session"
    t.context(s, "window")
    t.tool(s, -10 * 24 * 60, "mcp__t3-code__pull_request_read", {"number": 77, "include": ["threads"]})
    t.request(s, -8 * 24 * 60, "9.99")
    t.request(s, 60.0, "1.00")

    bare = "bare-session"
    t.context(bare, "bare")
    t.request(bare, 1.0, "0.50")


@unittest.skipUnless(clickhouse_local(), "clickhouse-local is not installed; the report SQL was not executed")
class PrActivityReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workdir = tempfile.mkdtemp(prefix="pr-activity-")
        cls.environment = {**os.environ, "TZ": "UTC"}
        cls.clickhouse(stdin=OTEL_TABLES + SCHEMA.read_text(), multiquery=True)
        base = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None) - timedelta(hours=3)
        telemetry = Telemetry(base)
        for build in (build_flow, build_replay, build_nested, build_switch, build_evidence, build_flags, build_cited,
                      build_mixed_ci, build_code_mode, build_deep_nesting, build_defect, build_window):
            build(telemetry)
        payload = "\n".join(json.dumps(row) for row in telemetry.rows)
        cls.clickhouse("INSERT INTO otel.otel_logs FORMAT JSONEachRow", stdin=payload)
        cls.rows = cls.report("pr-activity")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.workdir, ignore_errors=True)

    @classmethod
    def clickhouse(cls, query=None, *, stdin=None, multiquery=False, params=None):
        command = [*clickhouse_local(), "--path", cls.workdir]
        if multiquery:
            command.append("--multiquery")
        if query is not None:
            command += ["--query", query]
        for name, value in (params or {}).items():
            command.append(f"--param_{name}={value}")
        result = subprocess.run(command, input=stdin, capture_output=True, text=True, env=cls.environment, cwd=cls.workdir)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout

    @classmethod
    def report(cls, name):
        sql = (REPORTS / f"{name}.sql").read_text()
        output = cls.clickhouse(sql + "\nFORMAT TSVWithNames", params={"days": DAYS})
        header, *lines = output.rstrip("\n").split("\n")
        columns = header.split("\t")
        return [dict(zip(columns, line.split("\t"))) for line in lines if line]

    def rows_for(self, project, **match):
        return [row for row in self.rows if row["project"] == project
                and all(row[key] == value for key, value in match.items())]

    def one(self, project, **match):
        found = self.rows_for(project, **match)
        self.assertEqual(len(found), 1, f"{project} {match}: {found}")
        return found[0]

    def spend(self, project, **match):
        return sum(Decimal(row["api_usd"]) for row in self.rows_for(project, **match) if row["api_usd"] != "\\N")

    def total(self, project, column, **match):
        return sum(int(row[column]) for row in self.rows_for(project, **match))

    def test_requests_follow_the_activity_that_preceded_them(self):
        self.assertEqual(self.spend("flow", pr="none", activity="new_work"), Decimal("2.10"))
        self.assertEqual(self.spend("flow", pr="none", activity="verification", gate="checks"), Decimal("0.50"))
        self.assertEqual(self.spend("flow", pr="none", activity="verification", gate="review"), Decimal("0.50"))
        self.assertEqual(self.spend("flow", pr="none", activity="reviewer_followup"), Decimal("2.00"))
        self.assertEqual(self.spend("flow", pr="41", head="unknown", activity="wait"), Decimal("0.10"))
        self.assertEqual(self.spend("flow", pr="41", head="unknown", activity="ci_repair", gate="ci"), Decimal("1.00"))
        self.assertEqual(self.spend("flow", pr="41", head="unknown", activity="reviewer_followup"), Decimal("0.70"))
        self.assertEqual(self.spend("flow", pr="41", head="abcdef1", activity="reviewer_followup"), Decimal("0.30"))
        self.assertEqual(self.spend("flow", pr="41", head="abcdef1", activity="context_recovery"), Decimal("0.20"))
        self.assertEqual(self.spend("flow"), Decimal("7.40"))

    def test_spend_reconciles_with_requests_and_the_phases_report(self):
        expected = Decimal(self.clickhouse(
            f"SELECT round(sum(cost_usd), 2) FROM ai.requests WHERE ts >= now() - toIntervalDay({DAYS}) AND session_id != ''"
        ).strip())
        reported = sum(Decimal(row["api_usd"]) for row in self.rows if row["api_usd"] != "\\N")
        phases = sum(Decimal(row["api_usd"]) for row in self.report("phases"))
        self.assertEqual(reported, expected)
        self.assertEqual(phases, expected)
        request_count = int(self.clickhouse(
            f"SELECT count() FROM ai.requests WHERE ts >= now() - toIntervalDay({DAYS}) AND session_id != ''"
        ).strip())
        self.assertEqual(sum(int(row["requests"]) for row in self.rows), request_count)

    def test_reply_text_decides_findings_and_each_thread_counts_once(self):
        self.assertEqual(self.total("flow", "confirmed"), 1)
        self.assertEqual(self.total("flow", "rejected"), 1)
        self.assertEqual(self.total("flow", "unresolved"), 1)

    def test_a_fix_commit_or_mixed_reply_does_not_confirm_a_defect(self):
        self.assertEqual(self.total("defect", "confirmed"), 0)
        self.assertEqual(self.total("defect", "rejected"), 0)
        self.assertEqual(self.total("defect", "unresolved"), 5)
        self.assertEqual(self.rows_for("defect", head="4444444"), [])

    def test_unkeyed_repeats_stay_separate_and_only_exact_replays_collapse(self):
        codex = self.one("replay", activity="verification", gate="checks")
        self.assertEqual(int(codex["tool_calls"]), 5)
        self.assertEqual(int(codex["ambiguous_calls"]), 5)

    def test_replayed_tool_ids_count_once(self):
        self.assertEqual(int(self.one("replay", activity="new_work")["tool_calls"]), 2)

    def test_wrapper_time_is_not_added_to_its_children(self):
        explore = self.one("nested", activity="new_work")
        self.assertEqual(int(explore["tool_calls"]), 4)
        self.assertEqual(explore["tool_minutes"], "3.5")
        review = self.one("nested", activity="verification", gate="review")
        self.assertEqual(int(review["tool_calls"]), 2)
        self.assertEqual(review["tool_minutes"], "1")

    def test_switching_pull_requests_does_not_carry_the_old_head(self):
        self.assertEqual(self.spend("switch", pr="8", head="unknown", activity="reviewer_followup"), Decimal("1.00"))
        self.assertEqual(self.spend("switch", pr="7", head="1111111", activity="reviewer_followup"), Decimal("5.00"))

    def test_a_push_makes_the_head_unknown_and_unrelated_git_does_not(self):
        self.assertEqual(self.spend("switch", pr="7", head="unknown", activity="unknown"), Decimal("4.00"))
        self.assertEqual(self.total("switch", "tool_calls", pr="7", head="1111111"), 7)

    def test_a_head_attaches_only_to_the_pull_request_it_names(self):
        self.assertEqual(self.spend("switch", pr="9", head="unknown"), Decimal("5.00"))
        self.assertEqual(self.rows_for("switch", head="2222222"), [])
        self.assertEqual(self.spend("switch", pr="12", head="3333333"), Decimal("1.00"))

    def test_a_cited_commit_never_replaces_the_head(self):
        self.assertEqual(self.spend("evidence", pr="21", head="6666666", activity="reviewer_followup"), Decimal("3.00"))
        self.assertEqual(self.rows_for("evidence", head="5555555"), [])

    def test_a_failed_push_keeps_the_head(self):
        self.assertEqual(self.spend("evidence", pr="21", head="unknown"), Decimal("0"))
        self.assertEqual(self.total("evidence", "tool_calls", pr="21", head="6666666"), 4)

    def test_a_command_naming_several_prs_attaches_no_head(self):
        self.assertEqual(self.spend("evidence", pr="unknown", head="unknown"), Decimal("4.00"))
        self.assertEqual(self.rows_for("evidence", head="7777777"), [])
        self.assertEqual(self.rows_for("evidence", head="8888888"), [])

    def test_green_ci_logs_are_verification_and_red_ones_are_repair(self):
        self.assertEqual(self.spend("evidence", pr="31", activity="verification", gate="checks"), Decimal("0.40"))
        self.assertEqual(self.spend("evidence", pr="31", activity="ci_repair", gate="ci"), Decimal("0.80"))
        self.assertEqual(self.spend("evidence", pr="31", activity="unknown"), Decimal("0.25"))

    def test_flags_before_the_number_still_name_the_pull_request(self):
        self.assertEqual(self.spend("flags", pr="unknown", head="unknown"), Decimal("1.00"))
        self.assertEqual(self.rows_for("flags", head="aaaaaaa"), [])
        self.assertEqual(self.rows_for("flags", head="bbbbbbb"), [])
        self.assertEqual(self.spend("flags", pr="9", head="eeeeeee"), Decimal("4.00"))

    def test_a_combined_view_never_guesses_which_head_is_whose(self):
        self.assertEqual(self.spend("flags", pr="9", head="unknown"), Decimal("2.00"))
        self.assertEqual(self.rows_for("flags", head="ccccccc"), [])
        self.assertEqual(self.rows_for("flags", head="ddddddd"), [])

    def test_a_view_of_the_current_branch_never_sets_another_prs_head(self):
        self.assertEqual(self.spend("flags", pr="10", head="unknown"), Decimal("8.00"))
        self.assertEqual(self.rows_for("flags", head="9999999"), [])
        self.assertEqual(self.spend("flags", pr="10", head="1111111"), Decimal("16.00"))

    def test_ci_logs_with_passing_and_failing_words_are_neither(self):
        self.assertEqual(self.spend("mixedci", pr="71", activity="ci_repair"), Decimal("1.00"))
        self.assertEqual(self.spend("mixedci", pr="71", activity="unknown"), Decimal("2.00"))

    def test_a_call_started_before_a_wrapper_is_not_its_child(self):
        row = self.one("overlap")
        self.assertEqual(int(row["tool_calls"]), 2)
        self.assertEqual(row["tool_minutes"], "3")

    def test_a_wrapper_whose_only_child_is_a_wrapper_counts_no_minutes(self):
        row = self.one("outeronly")
        self.assertEqual(int(row["tool_calls"]), 2)
        self.assertEqual(row["tool_minutes"], "1")

    def test_a_reply_citing_an_old_head_keeps_the_current_one(self):
        self.assertEqual(self.spend("cited", pr="61", head="fffffff"), Decimal("1.00"))
        self.assertEqual(self.rows_for("cited", head="5151515"), [])

    def test_codex_code_mode_counts_only_child_minutes(self):
        row = self.one("codemode")
        self.assertEqual(int(row["tool_calls"]), 3)
        self.assertEqual(row["tool_minutes"], "2")

    def test_a_child_ending_with_its_wrapper_is_still_its_child(self):
        explore = self.one("tie", activity="new_work")
        self.assertEqual(int(explore["tool_calls"]), 2)
        self.assertEqual(explore["tool_minutes"], "1")
        review = self.one("tie", activity="verification", gate="review")
        self.assertEqual(int(review["tool_calls"]), 2)
        self.assertEqual(review["tool_minutes"], "1")

    def test_a_failed_reply_neither_counts_nor_replaces_the_last_one(self):
        self.assertEqual(self.total("replies", "rejected"), 1)
        self.assertEqual(self.total("replies", "confirmed"), 0)
        self.assertEqual(self.total("replies", "unresolved"), 0)

    def test_a_failed_create_opens_no_pull_request(self):
        self.assertEqual(self.spend("replies", pr="none", activity="new_work"), Decimal("0.25"))

    def test_nested_wrappers_pass_review_down_and_count_only_leaf_minutes(self):
        review = self.one("deep", activity="verification", gate="review")
        self.assertEqual(int(review["tool_calls"]), 5)
        self.assertEqual(review["tool_minutes"], "3")
        self.assertEqual(review["api_usd"], "1")
        after = self.one("deep", activity="reviewer_followup")
        self.assertEqual(int(after["tool_calls"]), 1)
        self.assertEqual(after["api_usd"], "2")

    def test_lookback_carries_state_but_only_the_window_is_counted(self):
        self.assertEqual(self.spend("window", pr="77", head="unknown", activity="reviewer_followup"), Decimal("1.00"))
        self.assertEqual(self.total("window", "tool_calls"), 0)
        self.assertEqual(self.spend("window"), Decimal("1.00"))
        self.assertEqual(self.spend("bare", pr="none", activity="new_work"), Decimal("0.50"))


class PrActivityCommandTest(unittest.TestCase):
    def run_cli(self, *arguments):
        with tempfile.TemporaryDirectory() as home:
            environment = {**os.environ, "AI_SETUP_DIR": str(ROOT), "HOME": home, "AI_SETUP_TELEMETRY_QUERY_URL": ""}
            return subprocess.run(["bash", str(ROOT / "bin" / "ai-setup"), "report", *arguments],
                                  capture_output=True, text=True, env=environment)

    def test_report_is_listed(self):
        self.assertIn("pr-activity", self.run_cli().stdout.split())

    def test_non_numeric_days_are_refused_before_any_query(self):
        result = self.run_cli("pr-activity", "7;DROP")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("days must be a number", result.stderr)


if __name__ == "__main__":
    unittest.main()
