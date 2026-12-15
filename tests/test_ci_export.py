import gzip
import http.server
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest

from tests import test_ci

FRESH = "e" * 32
SECRET_ARGUMENT = "arg-with-secret-payload-12345"


class Stub(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, handler):
        super().__init__(("127.0.0.1", 0), handler)
        self.requests = []
        self.status = 200
        self.body = b""
        self.delay = 0.0
        self.refuse = set()
        self.redirect_to = None
        self.paths = []

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}"

    def run_ids(self):
        return [run_id for body in self.requests for run_id in test_ci.sent_ids(body)]


class StubHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        server = self.server
        body = json.loads(gzip.decompress(self.rfile.read(int(self.headers["Content-Length"]))))
        server.paths.append(self.path)
        server.requests.append(body)
        if server.delay:
            time.sleep(server.delay)
        if server.redirect_to:
            self.send_response(307)
            self.send_header("Location", server.redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        answer = server.body
        bad = [run_id for run_id in test_ci.sent_ids(body) if run_id in server.refuse]
        if bad:
            answer = json.dumps({"partialSuccess": {"rejectedLogRecords": str(len(bad))}}).encode()
        try:
            self.send_response(server.status)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
        except OSError:
            pass

    def log_message(self, *arguments):
        pass


class Base(test_ci.Case):
    def stub(self):
        server = Stub(StubHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def auto(self, server, *arguments, **keywords):
        url = server if isinstance(server, str) else server.url
        return self.ci("export", "--auto", "--endpoint", url, "--host", "h", *arguments, **keywords)

    def state(self):
        return json.loads((self.store / "export.state").read_text())

    def write_state(self, **changes):
        state = dict(self.state(), **changes)
        (self.store / "export.state").write_text(json.dumps(state))

    def add_record(self, run_id, started_at=None):
        template = json.loads(test_ci.FIXTURES.read_text())[0]
        record = dict(template, run_id=run_id, job_run_id=run_id, started_at=started_at or time.time())
        (self.store / f"{run_id}.json").write_text(json.dumps(record))

    def unlock_backoff(self):
        self.write_state(next_attempt=0.0)

    def closed_port(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return f"http://127.0.0.1:{probe.getsockname()[1]}"


class ForwardOnlyTests(Base):
    def test_first_run_is_forward_only_and_the_cutoff_survives_restarts(self):
        self.seed()
        server = self.stub()
        first = self.auto(server)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(server.requests, [])
        cutoff = self.state()["cutoff"]
        self.add_record(FRESH)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH])
        self.assertEqual(self.state()["cutoff"], cutoff)
        self.assertEqual(self.auto(server, "--backfill-days", "14").returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH])
        self.assertEqual(self.state()["cutoff"], cutoff)

    def test_explicit_backfill_sends_recent_runs_only_once(self):
        self.seed()
        server = self.stub()
        self.assertEqual(self.auto(server, "--backfill-days", "14").returncode, 0)
        sent = server.run_ids()
        self.assertEqual(len(sent), 6)
        self.assertNotIn("0d0d" + "0" * 28, sent)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), sent)

    def test_age_cap_applies_even_with_an_old_cutoff(self):
        self.seed()
        server = self.stub()
        self.assertEqual(self.auto(server, "--backfill-days", "14", "--max-age-days", "1").returncode, 0)
        self.assertEqual(len(server.run_ids()), 6)
        self.add_record(FRESH, time.time() - 3 * 86400)
        self.assertEqual(self.auto(server, "--max-age-days", "1").returncode, 0)
        self.assertNotIn(FRESH, server.run_ids())

    def test_a_damaged_state_file_resets_to_forward_only(self):
        self.seed()
        server = self.stub()
        self.assertEqual(self.auto(server).returncode, 0)
        (self.store / "export.state").write_text("{")
        self.assertEqual(self.auto(server, "--backfill-days", "14").returncode, 0)
        self.assertEqual(server.requests, [])
        self.assertGreater(self.state()["cutoff"], time.time() - 60)

    def test_spool_is_never_pruned_and_state_is_not_read_as_a_record(self):
        self.seed()
        before = sorted(path.name for path in self.store.glob("*.json"))
        server = self.stub()
        self.auto(server, "--backfill-days", "14")
        self.assertEqual(sorted(path.name for path in self.store.glob("*.json")), before)


class CapTests(Base):
    def test_cap_counts_unsent_records_only_and_new_runs_go_first(self):
        self.seed()
        server = self.stub()
        self.assertEqual(self.auto(server, "--backfill-days", "14", "--max-records", "2").returncode, 0)
        first = server.run_ids()
        self.assertEqual(len(first), 2)
        self.add_record(FRESH)
        self.assertEqual(self.auto(server, "--max-records", "2").returncode, 0)
        second = server.run_ids()[2:]
        self.assertIn(FRESH, second)
        self.assertEqual(len(second), 2)
        self.assertEqual(len(set(server.run_ids())), 4)
        self.assertEqual(self.state()["last_run"]["waiting"], 3)
        for _ in range(2):
            self.assertEqual(self.auto(server, "--max-records", "2").returncode, 0)
        self.assertEqual(len(set(server.run_ids())), 7)
        self.assertEqual(len(server.run_ids()), 7)


class OutageTests(Base):
    def test_outage_backs_off_without_requests_then_recovers(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.status = 503
        result = self.auto(server)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.state()["failures"], self.state()["last_error_class"]), (1, "http_5xx"))
        count = len(server.requests)
        inside = self.auto(server)
        self.assertEqual(inside.returncode, 0)
        self.assertIn("backing off", inside.stdout)
        self.assertEqual(len(server.requests), count)
        self.unlock_backoff()
        self.auto(server)
        self.assertEqual(self.state()["failures"], 2)
        self.assertGreater(self.state()["next_attempt"] - time.time(), 100)
        self.unlock_backoff()
        server.status = 200
        self.auto(server)
        self.assertEqual((self.state()["failures"], self.state()["last_error_class"]), (0, None))
        self.assertEqual(sorted(set(server.run_ids())), [FRESH])
        self.assertEqual((self.store / f"{FRESH}.exported").exists(), True)

    def test_backoff_is_bounded(self):
        ci = test_ci.ci
        delays = [ci.backoff_seconds(n) for n in (1, 2, 3, 4, 7, 8, 50, 10**9)]
        self.assertEqual(delays, [60, 120, 240, 480, 3600, 3600, 3600, 3600])

    def test_connection_refused_is_a_class_not_a_stack_trace(self):
        self.seed()
        url = self.closed_port()
        self.auto(url)
        self.add_record(FRESH)
        result = self.auto(url)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.state()["last_error_class"], "connection")
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(url, result.stdout + result.stderr + json.dumps(self.state()))

    def test_a_hanging_collector_is_cut_off_by_the_run_budget(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 30
        began = time.monotonic()
        result = self.auto(server, "--max-seconds", "2")
        self.assertLess(time.monotonic() - began, 8)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.state()["last_error_class"], "timeout")
        self.assertFalse((self.store / f"{FRESH}.exported").exists())

    def test_gates_are_not_blocked_while_the_collector_hangs(self):
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 20
        exporter = self.spawn("export", "--auto", "--endpoint", server.url, "--host", "h", stdout=subprocess.DEVNULL)
        self.addCleanup(exporter.kill)
        test_ci.wait_for(lambda: server.requests)
        began = time.monotonic()
        gate = self.ci("run", "--project", "p", "--job", "j", "--step", "s", "--", sys.executable, "-c", "pass")
        self.assertEqual(gate.returncode, 0, gate.stderr)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(len(self.records()), 2)
        exporter.kill()
        exporter.wait()


class RedirectAndEndpointTests(Base):
    def test_redirects_are_refused_and_never_followed(self):
        self.seed()
        other = self.stub()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.redirect_to = other.url
        result = self.auto(server)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.state()["last_error_class"], "redirect")
        self.assertEqual(other.requests, [])

    def test_manual_export_refuses_redirects_too(self):
        self.seed()
        other, server = self.stub(), self.stub()
        server.redirect_to = other.url
        result = self.ci("export", "--endpoint", server.url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(other.requests, [])
        self.assertEqual(list(self.store.glob("*.exported")), [])

    def test_endpoint_must_be_configured_plain_http_without_credentials(self):
        self.seed()
        for endpoint in ("ftp://example.invalid", "http://user:pass@127.0.0.1:1", "file:///etc/passwd", "http://"):
            result = self.auto(endpoint)
            self.assertNotEqual(result.returncode, 0, endpoint)
            self.assertNotIn("pass", result.stdout + result.stderr)
        missing = self.ci("export", "--auto", "--host", "h")
        self.assertNotEqual(missing.returncode, 0)
        self.assertFalse((self.store / "export.state").exists())

    def test_only_the_logs_path_is_ever_requested(self):
        self.seed()
        server = self.stub()
        self.auto(server, "--backfill-days", "14")
        self.assertEqual(set(server.paths), {"/v1/logs"})

    def test_environment_proxies_are_not_used(self):
        self.seed()
        server = self.stub()
        trap = self.stub()
        env = dict(self.env, http_proxy=trap.url, HTTP_PROXY=trap.url, all_proxy=trap.url)
        self.auto(server, "--backfill-days", "14", env=env)
        self.assertEqual(trap.requests, [])
        self.assertEqual(len(server.run_ids()), 6)


class PartialRejectionTests(Base):
    def test_rejected_records_are_isolated_and_never_marked_exported(self):
        self.seed()
        server = self.stub()
        ids = [r["run_id"] for r in json.loads(test_ci.FIXTURES.read_text())]
        bad = next(run_id for run_id in ids if run_id.startswith("a2a2"))
        server.refuse = {bad}
        result = self.auto(server, "--backfill-days", "14")
        self.assertEqual(result.returncode, 0)
        self.assertTrue((self.store / f"{bad}.partial").exists())
        self.assertFalse((self.store / f"{bad}.exported").exists())
        self.assertEqual(len(list(self.store.glob("*.exported"))), 5)
        self.assertEqual(self.state()["last_run"]["rejected"], 1)
        self.assertEqual(self.state()["failures"], 0)
        before = len(server.requests)
        self.auto(server)
        self.assertEqual(len(server.requests), before)

    def test_a_collector_that_rejects_everything_makes_bounded_requests(self):
        self.seed()
        server = self.stub()
        server.refuse = {r["run_id"] for r in json.loads(test_ci.FIXTURES.read_text())}
        self.auto(server, "--backfill-days", "14")
        self.assertLessEqual(len(server.requests), 2 * 6 + 1)
        self.assertEqual(list(self.store.glob("*.exported")), [])
        before = len(server.requests)
        self.auto(server)
        self.assertEqual(len(server.requests), before)


class MalformedSpoolTests(Base):
    def test_unreadable_entries_are_skipped_counted_and_never_marked(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        (self.store / "junk.json").write_text("{")
        (self.store / "huge.json").write_text(" " * (2 << 20))
        os.mkfifo(self.store / "pipe.json")
        (self.store / "link.json").symlink_to("/etc/hostname")
        (self.store / ("f" * 32 + ".json")).write_text(json.dumps({"schema": 1, "run_id": "f" * 32}))
        result = self.auto(server)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(server.run_ids(), [FRESH])
        self.assertEqual(self.state()["last_run"]["unreadable"], 5)
        self.assertEqual(sorted(p.name for p in self.store.glob("*.exported")), [f"{FRESH}.exported"])


class OverlapTests(Base):
    def test_concurrent_exporters_send_every_run_once(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        for number in range(6):
            self.add_record(f"{number:x}" * 32)
        server.delay = 1.0
        racers = [self.spawn("export", "--auto", "--endpoint", server.url, "--host", "h", stdout=subprocess.PIPE, text=True) for _ in range(3)]
        outputs = [racer.communicate(timeout=30)[0] for racer in racers]
        self.assertEqual(sum("another export is running" in out for out in outputs), 2)
        self.assertEqual(sorted(server.run_ids()), sorted(set(server.run_ids())))
        self.assertEqual(len(server.run_ids()), 6)

    def test_manual_export_waits_for_the_unattended_one_and_resends_nothing(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 1.5
        automatic = self.spawn("export", "--auto", "--endpoint", server.url, "--host", "h", stdout=subprocess.DEVNULL)
        test_ci.wait_for(lambda: server.requests)
        manual = self.ci("export", "--endpoint", server.url)
        automatic.wait()
        self.assertEqual(manual.stdout, "exported 7 runs\n")
        self.assertEqual(server.run_ids().count(FRESH), 1)


class RestartTests(Base):
    def test_a_crash_between_send_and_marker_resends_the_same_run_id_only(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 2.0
        exporter = self.spawn("export", "--auto", "--endpoint", server.url, "--host", "h", stdout=subprocess.DEVNULL)
        test_ci.wait_for(lambda: server.requests)
        exporter.send_signal(signal.SIGKILL)
        exporter.wait()
        self.assertFalse((self.store / f"{FRESH}.exported").exists())
        server.delay = 0
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH, FRESH])
        self.assertTrue((self.store / f"{FRESH}.exported").exists())
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(len(server.run_ids()), 2)

    def test_markers_and_cutoff_survive_a_restart_of_everything(self):
        self.seed()
        server = self.stub()
        self.auto(server, "--backfill-days", "14")
        sent = len(server.run_ids())
        replacement = self.stub()
        self.assertEqual(self.auto(replacement).returncode, 0)
        self.assertEqual(replacement.requests, [])
        self.assertEqual(sent, 6)


class StatusTests(Base):
    def test_status_shows_the_error_class_and_waiting_runs_only(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.status = 500
        self.auto(server)
        report = json.loads(self.ci("export-status", "--json").stdout)
        self.assertEqual((report["last_error_class"], report["failures"], report["waiting"]), ("http_5xx", 1, 1))
        text = self.ci("export-status").stdout
        self.assertIn("http_5xx", text)
        self.assertNotIn(server.url, text + json.dumps(report))
        self.assertNotIn(str(self.store), text + json.dumps(report))


class PrivacyTests(Base):
    def test_exports_and_state_hold_only_documented_fields_and_no_arguments_or_paths(self):
        server = self.stub()
        self.auto(server)
        gate = self.ci("run", "--project", "p", "--job", "j", "--step", "s", "--", sys.executable, "-c", "pass", SECRET_ARGUMENT)
        self.assertEqual(gate.returncode, 0, gate.stderr)
        result = self.auto(server)
        self.assertEqual(len(server.run_ids()), 1)
        everything = json.dumps(server.requests) + result.stdout + result.stderr + (self.store / "export.state").read_text()
        for forbidden in (SECRET_ARGUMENT, str(self.store), str(self.tmp), "GH_TOKEN", "/home/"):
            self.assertNotIn(forbidden, everything)
        keys = {a["key"] for body in server.requests for r in body["resourceLogs"][0]["scopeLogs"][0]["logRecords"] for a in r["attributes"]}
        self.assertLessEqual(keys, set(test_ci.ci.FIELDS))
        resource = {a["key"] for a in server.requests[0]["resourceLogs"][0]["resource"]["attributes"]}
        self.assertEqual(resource, {"service.name", "host.name"})
        self.assertEqual(sorted(path.name for path in self.store.iterdir() if not path.name.endswith((".json", ".exported"))), ["export.lock", "export.state"])

    def test_auto_refuses_flags_that_could_widen_the_export(self):
        for flags in (("--all",), ("--dry-run",)):
            result = self.ci("export", "--auto", "--endpoint", "http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0)

    def test_limits_are_bounded_on_the_command_line(self):
        for flags in (("--max-age-days", "0"), ("--max-age-days", "400"), ("--max-records", "99999"), ("--max-seconds", "9999"), ("--backfill-days", "15")):
            result = self.ci("export", "--auto", "--endpoint", "http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0, flags)


if __name__ == "__main__":
    unittest.main()
