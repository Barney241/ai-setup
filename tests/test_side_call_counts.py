import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_pr_activity_report import OTEL_TABLES, clickhouse_local

ROOT = Path(__file__).resolve().parent.parent
TELEMETRY = Path(os.environ.get("AI_SETUP_TELEMETRY_DIR", ROOT / "telemetry"))
DAYS = 7
PREDICTION = "Predict the next message the user will send in this conversation. Reply with only that message."
APPROVAL = "The following is the Codex agent history whose request action you are assessing."
MILLION = 1_000_000
HELPER_TOKENS = 9 * MILLION

PRICING = """
INSERT INTO ai.model_pricing (model, input_per_m, cached_per_m, cache_write_per_m, output_per_m, source)
VALUES ('fixture-model', 1, 0, 0, 0, 'test'), ('codex-auto-review', 1, 0, 0, 0, 'test');
"""
ROLLUPS = """
INSERT INTO ai.session_rollup SELECT * FROM ai.session_rollup_source(window_minutes = 20000000);
INSERT INTO ai.request_daily SELECT * FROM ai.request_daily_source(window_minutes = 20000000);
INSERT INTO ai.session_daily SELECT * FROM ai.session_daily_source(window_minutes = 20000000);
"""


class Codex:
    def __init__(self, base):
        self.base = base
        self.rows = []

    def stamp(self, minutes):
        return (self.base + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S.%f") + "000"

    def emit(self, service, minutes, attributes, body=""):
        self.rows.append({
            "Timestamp": self.stamp(minutes),
            "ServiceName": service,
            "Body": body,
            "ResourceAttributes": {"host.name": "fixture"},
            "LogAttributes": attributes,
        })

    def context(self, session, project):
        self.emit("ai-setup", 0, {"session.id": session, "project": project}, body="session_context")

    def prompt(self, session, minutes, text):
        self.emit("codex_exec", minutes, {
            "event.name": "codex.user_prompt",
            "conversation.id": session,
            "prompt": text,
            "prompt_length": str(len(text)),
        })

    def tool(self, session, minutes):
        self.emit("codex_exec", minutes, {
            "event.name": "codex.tool_result",
            "conversation.id": session,
            "tool_name": "exec_command",
            "arguments": '{"cmd": "ls"}',
            "output": "ok",
            "duration_ms": "1000",
            "success": "true",
        })

    def request(self, session, minutes, model="fixture-model", tokens=MILLION):
        self.emit("codex_exec", minutes, {
            "event.name": "codex.sse_event",
            "event.kind": "response.completed",
            "conversation.id": session,
            "originator": "T3_Code",
            "model": model,
            "input_token_count": str(tokens),
            "cached_token_count": "0",
            "output_token_count": "0",
        })


def build(codex):
    codex.context("real-a", "ember")
    codex.prompt("real-a", 1, "build the feature")
    codex.request("real-a", 2)
    codex.tool("real-a", 3)
    codex.prompt("real-a", 4, "now ship it")
    codex.request("real-a", 5)

    codex.context("real-b", "ember")
    codex.prompt("real-b", 1, "fix the typo")
    codex.request("real-b", 2)
    codex.tool("real-b", 3)

    codex.context("prediction-in-project", "ember")
    codex.prompt("prediction-in-project", 6, PREDICTION)
    codex.request("prediction-in-project", 6, tokens=HELPER_TOKENS)
    for session in ("prediction-loose-a", "prediction-loose-b"):
        codex.prompt(session, 7, PREDICTION)
        codex.request(session, 7, tokens=HELPER_TOKENS)

    codex.prompt("approval-review", 8, APPROVAL)
    codex.request("approval-review", 8, model="codex-auto-review", tokens=HELPER_TOKENS)


@unittest.skipUnless(clickhouse_local(), "clickhouse-local is not installed; the report SQL was not executed")
class SideCallCountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workdir = tempfile.mkdtemp(prefix="side-call-")
        cls.environment = {**os.environ, "TZ": "UTC"}
        cls.clickhouse(stdin=OTEL_TABLES + (TELEMETRY / "schema.sql").read_text(), multiquery=True)
        base = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0, tzinfo=None) - timedelta(days=1)
        codex = Codex(base)
        build(codex)
        cls.clickhouse("INSERT INTO otel.otel_logs FORMAT JSONEachRow", stdin="\n".join(json.dumps(row) for row in codex.rows))
        cls.clickhouse(stdin=PRICING + ROLLUPS, multiquery=True)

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
    def rows(cls, sql):
        output = cls.clickhouse(sql + "\nFORMAT TSVWithNames", params={"days": DAYS, "project": "", "host": "", "agent": ""})
        header, *lines = output.rstrip("\n").split("\n")
        columns = header.split("\t")
        return [dict(zip(columns, line.split("\t"))) for line in lines if line]

    @classmethod
    def report(cls, name):
        return cls.rows((TELEMETRY / "reports" / f"{name}.sql").read_text())

    @classmethod
    def panel(cls, name):
        return cls.rows((TELEMETRY / "scope.sql").read_text() + (TELEMETRY / "panels" / f"{name}.sql").read_text())

    def test_fixture_has_the_expected_session_kinds(self):
        tasks = {row["session_id"]: row["project"] for row in self.rows("SELECT session_id, project FROM ai.tasks")}
        self.assertEqual(tasks["real-a"], "ember")
        self.assertEqual(tasks["real-b"], "ember")
        for session in ("prediction-in-project", "prediction-loose-a", "prediction-loose-b", "approval-review"):
            self.assertEqual(tasks[session], "side-call", session)

    def test_overview_counts_only_real_sessions_but_keeps_all_spend(self):
        by_model = {row["model"]: row for row in self.report("overview")}
        work = by_model["fixture-model"]
        self.assertEqual((work["sessions"], work["side_call_sessions"], work["requests"]), ("2", "3", "6"))
        review = by_model["codex-auto-review"]
        self.assertEqual((review["sessions"], review["side_call_sessions"], review["requests"]), ("0", "1", "1"))
        self.assertEqual(work["api_equivalent_usd"], "30")

    def test_daily_report_counts_real_sessions_and_keeps_tokens(self):
        (row,) = self.report("daily")
        self.assertEqual((row["sessions"], row["side_call_sessions"]), ("2", "4"))
        self.assertEqual(row["total_tokens"], str(39 * MILLION))

    def test_hosts_report_counts_real_sessions(self):
        (row,) = self.report("hosts")
        self.assertEqual((row["sessions"], row["total_tokens"]), ("2", str(39 * MILLION)))

    def test_kpis_report_counts_real_sessions(self):
        current = next(row for row in self.report("kpis") if row["period"] == "current")
        self.assertEqual((current["sessions"], current["total_tokens"]), ("2", str(39 * MILLION)))

    def test_initial_context_report_leaves_out_side_calls(self):
        rows = {row["project"]: row for row in self.report("initial-context")}
        self.assertEqual(rows["ember"]["sessions"], "2")
        self.assertNotIn("unattributed", rows)

    def test_daily_panel_counts_tasks_but_keeps_tokens(self):
        (row,) = self.panel("daily")
        self.assertEqual((row["tasks"], row["tokens"]), ("2", str(39 * MILLION)))

    def test_summary_panel_counts_tasks_and_human_prompts(self):
        current = next(row for row in self.panel("summary") if row["period"] == "current")
        self.assertEqual(current["tasks"], "2")
        self.assertEqual(current["tokens"], str(39 * MILLION))
        self.assertEqual((current["prompts"], current["prompted_tasks"], current["one_prompt_tasks"]), ("3", "2", "1"))

    def test_trends_panel_counts_sessions_and_keeps_tokens(self):
        (row,) = self.panel("trends")
        self.assertEqual((row["sessions"], row["live_sessions"], row["prompted_sessions"], row["one_prompt_sessions"], row["prompts"]),
                         ("2", "2", "2", "1", "3"))
        self.assertEqual(row["tokens"], str(39 * MILLION))
        self.assertEqual(row["init_ctx_p50"], str(MILLION))

    def test_cost_spread_panel_ignores_side_calls(self):
        rows = self.panel("cost_spread")
        self.assertEqual(sum(int(row["sessions"]) for row in rows), 2)
        self.assertEqual({row["total_sessions"] for row in rows}, {"2"})
        self.assertEqual(sum(float(row["api_usd"]) for row in rows), 3.0)

    def test_phases_report_counts_real_sessions_and_keeps_spend(self):
        (row,) = self.report("phases")
        self.assertEqual((row["sessions"], row["requests"], row["api_usd"]), ("2", "7", "39"))

    def test_cost_phases_panel_counts_real_sessions_and_keeps_spend(self):
        (row,) = self.panel("cost_phases")
        self.assertEqual((row["sessions"], row["requests"], float(row["api_usd"])), ("2", "7", 39.0))

    def test_initial_context_panel_ignores_side_calls(self):
        (row,) = self.panel("initial_context")
        self.assertEqual((row["sessions"], row["p50_tokens"]), ("2", str(MILLION)))


if __name__ == "__main__":
    unittest.main()
