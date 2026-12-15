import datetime
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader

ROOT = pathlib.Path(__file__).resolve().parent.parent
TELEMETRY = ROOT / "telemetry"
PANELS = TELEMETRY / "panels"
ci = SourceFileLoader("ai_setup_ci_dashboard", str(ROOT / "bin" / "ai-setup-ci")).load_module()

NOW = time.time()
COLUMNS = "Timestamp DateTime64(9), ServiceName String, Body String, ResourceAttributes Map(String, String), LogAttributes Map(String, String)"


def run(number, age_days, job_run, **changes):
    record = {
        "schema": 1,
        "run_id": f"{number:032x}",
        "job_run_id": f"{job_run:032x}",
        "parent_run_id": None,
        "depth": 0,
        "project": "demo",
        "job": "build",
        "step": "compile",
        "phase": "build",
        "started_at": NOW - age_days * 86400,
        "queue_seconds": None,
        "elapsed_seconds": 10.0,
        "outcome": "success",
        "exit_code": 0,
        "signal": None,
        "cpu_user_seconds": None,
        "cpu_system_seconds": None,
        "tree_rss_peak_bytes": None,
        "max_process_rss_bytes": None,
        "read_bytes": None,
        "write_bytes": None,
        "unavailable": {},
    }
    return dict(record, **changes)


def fixtures():
    measured = {"queue_seconds": 2.0, "cpu_user_seconds": 4.0, "cpu_system_seconds": 1.0, "tree_rss_peak_bytes": 100, "max_process_rss_bytes": 60, "read_bytes": 10, "write_bytes": 20}
    return [
        ("h1", run(1, 1, 1, **measured)),
        ("h1", run(2, 1, 1, depth=1, parent_run_id=f"{1:032x}", elapsed_seconds=8.0, **measured)),
        ("h1", run(3, 2, 2, outcome="failure", exit_code=1, elapsed_seconds=30.0)),
        ("h1", run(4, 2, 3, outcome="cancelled", exit_code=None, signal=15, elapsed_seconds=99.0)),
        ("h2", run(5, 1, 4, project=None, job=None, step=None, phase=None, elapsed_seconds=1.0)),
        ("h1", run(6, 10, 5, elapsed_seconds=4.0)),
        ("h1", run(7, 40, 6, elapsed_seconds=500.0)),
    ]


@unittest.skipUnless(shutil.which("clickhouse"), "clickhouse is not installed")
class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.tmp = pathlib.Path(temporary.name)
        cls.setup_sql = cls.store("rows.jsonl", fixtures())

    @classmethod
    def store(cls, file_name, records):
        lines = []
        for host, record in records:
            log = ci.otlp_payload([record], host)["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
            lines.append(json.dumps({
                "Timestamp": int(log["timeUnixNano"]) / 1e9,
                "ServiceName": "ai-setup",
                "Body": log["body"]["stringValue"],
                "ResourceAttributes": {"host.name": host},
                "LogAttributes": {a["key"]: a["value"]["stringValue"] for a in log["attributes"]},
            }))
        (cls.tmp / file_name).write_text("\n".join(lines * 2) + "\n")
        view = next(s for s in (TELEMETRY / "schema.sql").read_text().split(";\n") if "VIEW ai.ci_runs" in s)
        return f"""
            CREATE DATABASE otel;
            CREATE DATABASE ai;
            CREATE TABLE otel.otel_logs ({COLUMNS}) ENGINE = Memory;
            INSERT INTO otel.otel_logs SELECT * FROM file('{file_name}', JSONEachRow, '{COLUMNS}');
            {view};
        """

    def panel(self, panel_name, days=7, timezone="UTC", records=None, **filters):
        setup_sql = self.setup_sql if records is None else self.store(f"{self.id()}.jsonl", records)
        values = {"project": "", "host": "", "job": "", "step": "", "kind": "", "name": "", "retention": 90, **filters, "days": days}
        sql = setup_sql + (PANELS / "ci_scope.sql").read_text() + (PANELS / f"{panel_name}.sql").read_text() + " FORMAT JSONEachRow;"
        command = ["clickhouse", "local", "--multiquery", "--output_format_json_quote_64bit_integers=0", f"--session_timezone={timezone}", "--query", sql]
        command += [f"--param_{key}={value}" for key, value in values.items()]
        result = subprocess.run(command, cwd=self.tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def test_summary_counts_each_top_level_run_once_and_keeps_nested_apart(self):
        current, previous = self.panel("ci_summary")
        self.assertEqual(
            {key: current[key] for key in ("runs", "nested_runs", "job_runs", "passed", "failed", "cancelled", "finished")},
            {"runs": 4, "nested_runs": 1, "job_runs": 4, "passed": 2, "failed": 1, "cancelled": 1, "finished": 3},
        )
        self.assertEqual((current["p50_seconds"], current["p95_seconds"]), (10, 30))
        self.assertEqual((current["cpu_measured"], current["cpu_total_seconds"], current["peak_tree_rss_bytes"]), (1, 5, 100))
        self.assertEqual((current["queue_measured"], current["io_measured"], current["read_total_bytes"], current["write_total_bytes"]), (1, 1, 10, 20))
        self.assertEqual((previous["period"], previous["runs"], previous["p50_seconds"]), ("previous", 1, 4))

    def test_unknown_measurements_stay_null(self):
        current = self.panel("ci_summary", project="(none)")[0]
        for field in ("p50_queue_seconds", "cpu_total_seconds", "peak_tree_rss_bytes", "peak_process_rss_bytes", "read_total_bytes", "write_total_bytes"):
            self.assertIsNone(current[field], field)
        self.assertEqual((current["runs"], current["cpu_measured"]), (1, 0))

    def test_project_host_and_job_filters_narrow_every_total(self):
        self.assertEqual(self.panel("ci_summary", host="h2")[0]["runs"], 1)
        self.assertEqual(self.panel("ci_summary", job="build")[0]["runs"], 3)
        self.assertEqual(self.panel("ci_summary", project="demo", host="h2"), [])

    def test_groups_separate_nested_rows_and_carry_the_prior_window(self):
        rows = {(row["step"], row["nested"]): row for row in self.panel("ci_groups")}
        top = rows[("compile", 0)]
        self.assertEqual((top["runs"], top["passed"], top["failed"], top["cancelled"], top["total_seconds"]), (3, 1, 1, 1, 139))
        self.assertEqual((top["passed_p50_seconds"], top["previous_passed"], top["previous_passed_p50_seconds"]), (10, 1, 4))
        self.assertEqual(rows[("compile", 1)]["runs"], 1)
        self.assertEqual(rows[("(none)", 0)]["previous_passed"], 0)

    def test_daily_and_breakdown_totals_agree_with_the_summary(self):
        daily = self.panel("ci_daily")
        self.assertEqual(sum(row["runs"] for row in daily), 4)
        breakdown = self.panel("ci_breakdown")
        for dimension in ("project", "job", "host"):
            self.assertEqual(sum(row["runs"] for row in breakdown if row["dimension"] == dimension), 4, dimension)

    def test_days_and_times_are_utc_whatever_the_server_timezone_is(self):
        def utc(age_days, form):
            return datetime.datetime.fromtimestamp(NOW - age_days * 86400, datetime.timezone.utc).strftime(form)

        for timezone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
            days = [row["day"] for row in self.panel("ci_daily", timezone=timezone)]
            self.assertEqual(days, [utc(2, "%Y-%m-%d"), utc(1, "%Y-%m-%d")], timezone)
            latest = self.panel("ci_runs", timezone=timezone)[0]["at"]
            self.assertEqual(latest[:13], utc(1, "%Y-%m-%d %H"), timezone)

    def test_rows_past_retention_are_ignored_before_the_store_deletes_them(self):
        self.assertEqual(self.panel("ci_summary", days=365)[0]["runs"], 6)
        self.assertEqual([row["runs"] for row in self.panel("ci_summary", days=365, retention=30)], [5])
        self.assertEqual(sum(row["runs"] for row in self.panel("ci_daily", days=365, retention=30)), 5)
        self.assertEqual(self.panel("ci_job_run", retention=30, name=f"{6:032x}"), [])

    def test_commands_of_one_job_run_count_once_and_drilldown_keeps_step_and_phase(self):
        records = fixtures() + [("h1", run(90, 1, 1, phase="test")), ("h1", run(91, 1, 1, step="lint"))]
        current = self.panel("ci_summary", records=records)[0]
        self.assertEqual((current["runs"], current["job_runs"]), (6, 4))
        self.assertEqual(len(self.panel("ci_runs", records=records, step="compile", kind="build", name="top")), 3)

    def test_runs_dated_ahead_of_now_are_ignored(self):
        records = fixtures() + [("h1", run(92, -2, 92)), ("h1", run(93, -0.02, 93))]
        self.assertEqual(self.panel("ci_summary", records=records)[0]["runs"], 4)

    def test_job_run_keeps_a_parent_older_than_the_compared_windows(self):
        records = [("h1", run(1, 20, 1)), ("h1", run(2, 1, 1, depth=1, parent_run_id=f"{1:032x}"))]
        rows = self.panel("ci_job_run", records=records, name=f"{1:032x}")
        self.assertEqual([row["depth"] for row in rows], [0, 1])

    def test_a_slower_step_is_marked_and_ranked_first_among_regressions(self):
        records = [("h1", run(number, 1, number, step="big", elapsed_seconds=500.0)) for number in range(1, 6)]
        records += [("h1", run(number, 1, number, step="slow", elapsed_seconds=3.0)) for number in range(11, 16)]
        records += [("h1", run(number, 9, number, step="slow", elapsed_seconds=1.0)) for number in range(21, 26)]
        rows = self.panel("ci_groups", records=records)
        self.assertEqual([(row["step"], row["regressed"], row["slower_rank"]) for row in rows], [("big", 0, 2), ("slow", 1, 1)])
        self.assertEqual([row["regressed"] for row in self.panel("ci_groups", records=records, retention=10)], [0, 0])

    def test_slower_steps_do_not_push_the_biggest_totals_out_of_the_job_table(self):
        records = [("h1", run(5000, 1, 5000, step="big", elapsed_seconds=900.0))]
        records += [("h1", run(10000 + step * 20 + index, age, 10000 + step * 20 + index, step=f"s{step:03d}", elapsed_seconds=seconds))
                    for step in range(501) for index, (age, seconds) in enumerate([(1, 3.0)] * 5 + [(9, 1.0)] * 5)]
        rows = self.panel("ci_groups", records=records)
        self.assertEqual((rows[0]["step"], rows[0]["regressed"]), ("big", 0))
        self.assertEqual(sum(row["regressed"] for row in rows), 500)

    def test_written_bytes_are_counted_apart_from_read_bytes(self):
        records = [("h1", run(1, 1, 1, write_bytes=123))]
        for panel_name in ("ci_summary", "ci_daily", "ci_groups", "ci_breakdown"):
            row = self.panel(panel_name, records=records)[0]
            self.assertEqual((row["io_measured"], row["write_measured"], row["write_total_bytes"]), (0, 1, 123), panel_name)

    def test_filter_options_are_bounded_and_skip_labels_too_long_to_select(self):
        records = [("h1", run(number, 1, number, project=f"p{number:03d}")) for number in range(1, 306)]
        records += [("h1", run(400, 1, 400, job="j" * 301))]
        options = self.panel("ci_filters", records=records)
        self.assertEqual(sum(row["dimension"] == "project" for row in options), 300)
        self.assertEqual([row["value"] for row in options if row["dimension"] == "job"], ["build"])
        self.assertEqual([row["value"] for row in options if row["dimension"] == "retention"], ["90"])

    def test_filter_options_name_unlabelled_values_and_the_retention(self):
        options = {(row["dimension"], row["value"]) for row in self.panel("ci_filters")}
        self.assertLessEqual({("project", "demo"), ("project", "(none)"), ("job", "(none)"), ("host", "h2"), ("retention", "90")}, options)

    def test_drilldown_runs_follow_the_row_that_was_clicked(self):
        top = self.panel("ci_runs", step="compile", kind="build", name="top")
        nested = self.panel("ci_runs", step="compile", kind="build", name="nested")
        self.assertEqual((len(top), top[0]["total"], len(nested), nested[0]["depth"]), (3, 3, 1, 1))
        self.assertNotIn("unavailable", top[0])

    def test_job_run_shows_parent_and_child_whatever_the_page_filters_are(self):
        rows = self.panel("ci_job_run", name=f"{1:032x}", project="(none)", host="h2")
        self.assertEqual([(row["depth"], row["run_id"]) for row in rows], [(0, f"{1:032x}"), (1, f"{2:032x}")])


class FakeClickHouse(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        self.server.requests.append((dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query, keep_blank_values=True)), body))
        status, code, payload, promised = self.server.reply
        self.send_response(status)
        if code:
            self.send_header("X-ClickHouse-Exception-Code", code)
        self.send_header("Content-Length", str(promised or len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.clickhouse = ThreadingHTTPServer(("127.0.0.1", 0), FakeClickHouse)
        self.clickhouse.requests = []
        self.reply()
        threading.Thread(target=self.clickhouse.serve_forever, daemon=True).start()
        self.addCleanup(self.clickhouse.server_close)
        self.addCleanup(self.clickhouse.shutdown)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = dict(
            os.environ,
            DASHBOARD_ADDRESSES="127.0.0.1",
            DASHBOARD_PORT=str(port),
            DASHBOARD_CLICKHOUSE_URL=f"http://127.0.0.1:{self.clickhouse.server_port}",
            DASHBOARD_RETENTION_DAYS="45",
        )
        server = subprocess.Popen([sys.executable, str(TELEMETRY / "dashboard.py")], env=env)
        self.addCleanup(server.wait)
        self.addCleanup(server.terminate)
        self.base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 20
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return
            except OSError:
                self.assertLess(time.monotonic(), deadline, "dashboard did not start")
                time.sleep(0.05)

    def reply(self, status=200, code=None, payload=b'{"data": []}', promised=None):
        self.clickhouse.reply = (status, code, payload, promised)

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=20) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def test_ci_panels_get_the_job_filter_and_configured_retention(self):
        self.assertEqual(self.get("/api/ci_runs?days=7&job=build&step=compile&fresh=1")[0], 200)
        params, sql = self.clickhouse.requests[-1]
        self.assertEqual((params["param_job"], params["param_step"], params["param_retention"]), ("build", "compile", "45"))
        self.assertEqual(sql, (PANELS / "ci_scope.sql").read_text() + (PANELS / "ci_runs.sql").read_text())

    def test_other_panels_keep_their_own_scope(self):
        self.assertEqual(self.get("/api/summary?days=7&fresh=1")[0], 200)
        self.assertEqual(self.clickhouse.requests[-1][1], (TELEMETRY / "scope.sql").read_text() + (PANELS / "summary.sql").read_text())

    def test_the_shared_scope_is_not_a_panel_and_bad_filters_are_refused(self):
        for path in ("/api/ci_scope?days=7", "/api/ci_runs?days=8", f"/api/ci_runs?days=7&job={'x' * 301}"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.assertEqual(self.clickhouse.requests, [])

    def test_a_missing_ci_view_is_told_apart_from_other_failures(self):
        for code in ("60", "81"):
            self.reply(404, code)
            self.assertEqual(self.get("/api/ci_summary?days=7&fresh=1"), (503, b"ci_view_missing"), code)
            self.assertEqual(self.get("/api/summary?days=7&fresh=1")[0], 502, code)
        self.reply(500, "241")
        self.assertEqual(self.get("/api/ci_summary?days=7&fresh=1")[0], 502)

    def test_a_broken_answer_is_an_error_and_is_not_cached(self):
        for payload, promised in ((b'{"data": [', None), (b"{}", None), (b"[]", None), (b'{"data": null}', None), (b'{"data": [1]}', None), (b'{"data": [', 500)):
            self.reply(payload=payload, promised=promised)
            self.assertEqual(self.get("/api/ci_summary?days=7")[0], 502, payload)
        self.reply()
        self.assertEqual(self.get("/api/ci_summary?days=7"), (200, b"[]"))


if __name__ == "__main__":
    unittest.main()
