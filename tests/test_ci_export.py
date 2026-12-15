import gzip
import http.client
import http.server
import json
import os
import pathlib
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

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
        self.redirect_code = 307
        self.paths = []
        self.gets = []
        self.truncate = False
        self.drip = 0
        self.huge = 0

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}"

    def run_ids(self):
        return [run_id for body in self.requests for run_id in test_ci.sent_ids(body)]


class StubHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.gets.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        server = self.server
        body = json.loads(gzip.decompress(self.rfile.read(int(self.headers["Content-Length"]))))
        server.paths.append(self.path)
        server.requests.append(body)
        if server.delay:
            time.sleep(server.delay)
        if server.truncate:
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"x" * 10)
            self.close_connection = True
            return
        if server.drip:
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            try:
                for _ in range(server.drip):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.4)
            except OSError:
                pass
            return
        if server.huge:
            self.send_response(200)
            self.send_header("Content-Length", str(server.huge))
            self.end_headers()
            try:
                self.wfile.write(b" " * server.huge)
            except OSError:
                pass
            return
        if server.redirect_to:
            self.send_response(server.redirect_code)
            self.send_header("Location", server.redirect_to + "/elsewhere")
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

    def endpoint_env(self, server, base=None):
        url = server if isinstance(server, str) else server.url
        return dict(base or self.env, AI_SETUP_TELEMETRY_ENDPOINT=url)

    def auto(self, server, *arguments, **keywords):
        keywords["env"] = self.endpoint_env(server, keywords.pop("env", None))
        return self.ci("export", "--auto", "--host", "h", *arguments, **keywords)

    def spawn_auto(self, server, **keywords):
        return self.spawn("export", "--auto", "--host", "h", env=self.endpoint_env(server), **keywords)

    def state(self):
        return json.loads((self.store / "export.state").read_text())

    def write_state(self, **changes):
        state = dict(self.state(), **changes)
        (self.store / "export.state").write_text(json.dumps(state))

    def add_record(self, run_id, started_at=None):
        template = json.loads(test_ci.FIXTURES.read_text())[0]
        record = dict(template, run_id=run_id, job_run_id=run_id, started_at=started_at or time.time())
        self.store.mkdir(parents=True, exist_ok=True)
        (self.store / f"{run_id}.json").write_text(json.dumps(record))

    def unlock_backoff(self):
        self.write_state(next_attempt=time.time() - 5, retry_at_boot=time.clock_gettime(time.CLOCK_BOOTTIME) - 5)

    def add_many(self, count, prefix="0"):
        for number in range(count):
            self.add_record(f"{prefix}{number:031x}", time.time() + 5)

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
        result = self.auto(server, "--backfill-days", "14")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(server.run_ids()), 6)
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


class CapBoundaryTests(Base):
    def test_exactly_two_thousand_go_out_and_the_next_one_waits(self):
        server = self.stub()
        self.auto(server)
        self.add_many(2001)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(len(server.run_ids()), 2000)
        self.assertEqual(len(server.requests), 4)
        self.assertEqual(self.state()["last_run"]["waiting"], 1)
        self.auto(server)
        self.assertEqual(len(set(server.run_ids())), 2001)
        self.assertEqual(len(server.run_ids()), 2001)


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
        self.assertEqual((self.state()["next_attempt"], self.state()["retry_at_boot"]), (0.0, None))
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
        self.assertEqual((self.state()["last_error_class"], self.state()["failures"]), (None, 0))
        self.assertFalse((self.store / f"{FRESH}.exported").exists())

    def test_gates_are_not_blocked_while_the_collector_hangs(self):
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 20
        exporter = self.spawn_auto(server, stdout=subprocess.DEVNULL)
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

    def test_no_redirect_status_is_followed_even_as_a_get(self):
        self.seed()
        other, server = self.stub(), self.stub()
        self.auto(server)
        for code in (301, 302, 303, 307, 308):
            self.add_record(f"{code:032x}")
            server.redirect_to, server.redirect_code = other.url, code
            self.auto(server)
            self.unlock_backoff()
            self.assertEqual((other.requests, other.gets), ([], []), code)
            self.assertEqual(self.state()["last_error_class"], "redirect", code)

    def test_manual_export_refuses_redirects_too(self):
        self.seed()
        other, server = self.stub(), self.stub()
        server.redirect_to, server.redirect_code = other.url, 302
        result = self.ci("export", "--endpoint", server.url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((other.requests, other.gets), ([], []))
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
        env = dict(self.env, http_proxy=trap.url, HTTP_PROXY=trap.url, all_proxy=trap.url, ALL_PROXY=trap.url, no_proxy="", NO_PROXY="")
        self.auto(server, "--backfill-days", "14", env=env)
        self.assertEqual((trap.requests, trap.gets), ([], []))
        self.assertEqual(len(server.run_ids()), 6)
        spared = dict(env, no_proxy="127.0.0.1,localhost", NO_PROXY="127.0.0.1,localhost")
        self.assertEqual(self.auto(server, env=spared).returncode, 0)
        self.assertEqual(trap.requests, [])


class PartialRejectionTests(Base):
    def test_a_batch_with_some_rejections_is_kept_for_explicit_recovery_without_resending(self):
        self.seed()
        server = self.stub()
        ids = [r["run_id"] for r in json.loads(test_ci.FIXTURES.read_text())]
        server.refuse = {ids[1]}
        result = self.auto(server, "--backfill-days", "14")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(len(list(self.store.glob("*.partial"))), 6)
        self.assertEqual(list(self.store.glob("*.exported")), [])
        self.assertEqual(self.state()["last_run"]["rejected"], 6)
        self.assertEqual(self.state()["failures"], 0)
        self.auto(server)
        self.assertEqual(len(server.requests), 1)

    def test_a_batch_the_collector_rejects_entirely_costs_one_request_and_backs_off(self):
        self.seed()
        server = self.stub()
        server.refuse = {r["run_id"] for r in json.loads(test_ci.FIXTURES.read_text())}
        self.auto(server, "--backfill-days", "14")
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(list(self.store.glob("*.exported")), [])
        self.assertEqual(list(self.store.glob("*.partial")), [])
        self.assertEqual((self.state()["failures"], self.state()["last_error_class"]), (1, "rejected"))
        self.auto(server)
        self.assertEqual(len(server.requests), 1)

    def test_a_hundred_rejected_runs_do_not_cause_a_request_storm(self):
        server = self.stub()
        self.auto(server)
        for number in range(100):
            self.add_record(f"{number:032x}")
        server.refuse = {f"{number:032x}" for number in range(100)}
        self.auto(server)
        self.assertEqual(len(server.requests), 1)


class EndpointSourceTests(Base):
    def test_auto_takes_the_endpoint_only_from_the_environment(self):
        self.seed()
        configured, other = self.stub(), self.stub()
        self.auto(configured)
        self.add_record(FRESH)
        result = self.ci("export", "--auto", "--host", "h", "--endpoint", other.url, env=self.endpoint_env(configured))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((other.requests, configured.requests), ([], []))
        self.assertEqual(self.auto(configured).returncode, 0)
        self.assertEqual(configured.run_ids(), [FRESH])
        self.assertEqual(other.requests, [])

    def test_endpoint_with_a_path_prefix_keeps_logs_in_the_path(self):
        self.seed()
        server = self.stub()
        self.auto(server.url + "/prefix")
        self.add_record(FRESH)
        self.auto(server.url + "/prefix")
        self.assertEqual(server.paths, ["/prefix/v1/logs"])

    def test_unusable_endpoints_are_refused_before_any_request(self):
        self.seed()
        server = self.stub()
        unusable = ["", "http://", "http:///x", "https://h:99999", "http://h/a b", "http://h/a\nb", "http://h/a\x01", server.url + "?x=1",
                    server.url + "#fragment", server.url + "/?", server.url + "/#", " " + server.url, server.url + "\n", "http://u@h", "http://:p@h"]
        for endpoint in unusable:
            result = self.auto(endpoint)
            self.assertNotEqual(result.returncode, 0, repr(endpoint))
            self.assertNotIn("Traceback", result.stderr, repr(endpoint))
        self.assertEqual(server.requests, [])
        self.assertFalse((self.store / "export.state").exists())


class CutoffDurabilityTests(Base):
    def test_the_first_cutoff_is_on_disk_before_anything_is_scanned_or_sent(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 0.5)
        server.delay = 3.0
        exporter = self.spawn_auto(server, stdout=subprocess.DEVNULL)
        self.addCleanup(exporter.kill)
        test_ci.wait_for(lambda: server.requests)
        exporter.send_signal(signal.SIGKILL)
        exporter.wait()
        self.assertTrue((self.store / "export.state").exists())
        server.delay = 0
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH, FRESH])
        self.assertTrue((self.store / f"{FRESH}.exported").exists())


class ProtocolFailureTests(Base):
    def prepare(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        return server

    def test_a_truncated_response_is_a_class_with_backoff_and_no_traceback(self):
        server = self.prepare()
        server.truncate = True
        result = self.auto(server)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual((self.state()["failures"], self.state()["last_error_class"]), (1, "bad_response"))
        self.assertFalse((self.store / f"{FRESH}.exported").exists())

    def test_a_response_body_is_bounded(self):
        server = self.prepare()
        server.huge = 64 << 20
        began = time.monotonic()
        result = self.auto(server)
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.state()["last_error_class"], "bad_response")

    def test_a_dripping_collector_is_cut_off_at_the_request_timeout_and_backs_off(self):
        server = self.prepare()
        server.drip = 1000
        began = time.monotonic()
        result = self.auto(server)
        self.assertLess(time.monotonic() - began, 16)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.state()["last_error_class"], self.state()["failures"]), ("timeout", 1))
        self.assertFalse((self.store / f"{FRESH}.exported").exists())

    def test_a_dripping_collector_cannot_outlive_a_short_run_budget_and_is_not_blamed(self):
        server = self.prepare()
        server.drip = 1000
        began = time.monotonic()
        result = self.auto(server, "--max-seconds", "2")
        self.assertLess(time.monotonic() - began, 7)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.state()["last_error_class"], self.state()["failures"]), (None, 0))
        self.assertFalse((self.store / f"{FRESH}.exported").exists())

    def test_backoff_counts_from_the_failure_not_from_the_start(self):
        server = self.prepare()
        server.delay = 2.0
        server.status = 503
        started = time.time()
        self.auto(server)
        state = self.state()
        self.assertGreaterEqual(state["last_attempt"], started + 1.5)
        self.assertAlmostEqual(state["next_attempt"] - state["last_attempt"], 60, delta=2)

    def test_backoff_follows_the_boot_clock_not_the_wall_clock(self):
        server = self.prepare()
        server.status = 503
        self.auto(server)
        count = len(server.requests)
        server.status = 200
        self.write_state(next_attempt=0.0)
        self.assertIn("backing off", self.auto(server).stdout)
        self.assertEqual(len(server.requests), count)
        self.write_state(next_attempt=time.time() + 10**7, retry_at_boot=time.clock_gettime(time.CLOCK_BOOTTIME) - 1)
        self.auto(server)
        self.assertEqual(server.run_ids().count(FRESH), 2)

    def test_after_a_reboot_the_wall_clock_deadline_is_clamped(self):
        server = self.prepare()
        server.status = 503
        self.auto(server)
        server.status = 200
        self.write_state(next_attempt=time.time() + 10**7, boot_id="00000000-0000-0000-0000-000000000000")
        self.auto(server)
        self.assertEqual(server.run_ids().count(FRESH), 2)

    def test_a_future_cutoff_after_a_clock_correction_is_pulled_back_to_now(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.write_state(cutoff=time.time() + 10**6)
        self.auto(server)
        self.assertLess(self.state()["cutoff"], time.time() + 5)
        self.add_record(FRESH, time.time() + 1)
        self.auto(server)
        self.assertEqual(server.run_ids(), [FRESH])

    def test_a_deadline_between_batches_stops_cleanly_without_a_failure(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_many(1100)
        server.delay = 0.3
        result = self.auto(server, "--max-seconds", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = self.state()
        self.assertEqual((state["failures"], state["last_error_class"]), (0, None))
        self.assertGreater(len(server.run_ids()), 0)
        self.assertLess(len(server.run_ids()), 1100)
        self.assertEqual(state["last_run"]["waiting"], 1100 - state["last_run"]["sent"])

    def test_the_request_timeout_is_ten_seconds_not_thirty(self):
        server = self.prepare()
        server.delay = 20
        began = time.monotonic()
        self.auto(server)
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(self.state()["last_error_class"], "timeout")


class RequestCountTests(Base):
    def full_spool(self):
        server = self.stub()
        self.auto(server)
        self.add_many(2000)
        return server

    def test_an_invalid_answer_costs_one_request_not_four(self):
        server = self.full_spool()
        server.body = b'{"partialSuccess":{"rejectedLogRecords":-1}}'
        self.auto(server)
        self.assertEqual(len(server.requests), 1)

    def test_partial_rejections_cost_at_most_one_request_per_batch(self):
        server = self.full_spool()
        server.refuse = {f"{number:032x}" for number in range(0, 2000, 7)}
        self.auto(server)
        self.assertEqual(len(server.requests), 4)
        self.assertEqual(len(list(self.store.glob("*.partial"))), 2000)
        self.auto(server)
        self.assertEqual(len(server.requests), 4)

    def test_a_collector_that_rejects_everything_costs_one_request_per_tick_and_backs_off(self):
        server = self.full_spool()
        server.refuse = {f"{number:032x}" for number in range(2000)}
        self.auto(server)
        self.assertEqual(len(server.requests), 1)
        self.auto(server)
        self.assertEqual(len(server.requests), 1)
        self.unlock_backoff()
        server.refuse = set()
        self.auto(server)
        self.assertEqual(len(set(server.run_ids())), 2000)


class ResponseValidationTests(Base):
    def test_a_rejected_count_outside_the_batch_is_a_bad_response_and_marks_nothing(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        for body in (b'{"partialSuccess":{"rejectedLogRecords":-1}}', b'{"partialSuccess":{"rejectedLogRecords":99}}',
                     b'{"partialSuccess":{"rejectedLogRecords":0.9}}', b'{"partialSuccess":{"rejectedLogRecords":true}}',
                     b'{"partialSuccess":{"rejectedLogRecords":"x"}}', b'{"partialSuccess":{"rejectedLogRecords":[]}}',
                     b'{"partialSuccess":[]}', b"[]", b"not json", b'{"partialSuccess":{"rejectedLogRecords":"2"}}'):
            self.add_record(FRESH)
            server.body = body
            self.unlock_backoff() if (self.store / "export.state").exists() else None
            result = self.auto(server)
            self.assertEqual(result.returncode, 0, body)
            self.assertNotIn("Traceback", result.stderr, body)
            expected = "rejected" if body.endswith(b'"2"}}') else "bad_response"
            self.assertFalse((self.store / f"{FRESH}.exported").exists(), body)
            if expected == "bad_response":
                self.assertEqual(self.state()["last_error_class"], "bad_response", body)
                self.assertEqual(list(self.store.glob("*.partial")), [], body)
            self.unlock_backoff()
            for marker in self.store.glob(f"{FRESH}.*"):
                if marker.suffix != ".json":
                    marker.unlink()

    def test_manual_export_also_refuses_an_impossible_rejected_count(self):
        self.seed()
        server = self.stub()
        server.body = b'{"partialSuccess":{"rejectedLogRecords":99}}'
        result = self.ci("export", "--endpoint", server.url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.store.glob("*.partial")) + list(self.store.glob("*.exported")), [])
        self.assertNotIn("Traceback", result.stderr)


@unittest.skipIf(os.geteuid() == 0, "file permissions do not bind root")
class StorageFailureTests(Base):
    def lock_directory(self, mode):
        os.chmod(self.store, mode)
        self.addCleanup(os.chmod, self.store, 0o700)

    def test_an_unwritable_spool_is_a_classified_error_and_sends_nothing(self):
        self.store.mkdir()
        self.lock_directory(0o500)
        server = self.stub()
        result = self.auto(server)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn(str(self.store), result.stderr)
        self.assertEqual(server.requests, [])

    def test_a_record_written_between_a_failed_first_init_and_recovery_is_not_skipped(self):
        self.store.mkdir()
        (self.store / "export.lock").touch()
        self.lock_directory(0o500)
        server = self.stub()
        result = self.auto(server)
        self.assertIn("storage", result.stderr)
        self.assertEqual(server.requests, [])
        self.lock_directory(0o700)
        self.add_record(FRESH)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH])

    def test_a_stale_lock_file_cannot_backfill_more_than_a_day(self):
        self.store.mkdir()
        lock = self.store / "export.lock"
        lock.touch()
        os.utime(lock, (time.time() - 5 * 86400, time.time() - 5 * 86400))
        self.add_record(FRESH, time.time() - 3 * 86400)
        self.add_record("d" * 32, time.time() - 3600)
        server = self.stub()
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), ["d" * 32])

    def test_marker_write_failure_after_a_send_is_storage_and_the_run_is_sent_again_after_recovery(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.delay = 1.0
        runner = self.spawn_auto(server, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        test_ci.wait_for(lambda: server.requests)
        self.lock_directory(0o500)
        out, err = runner.communicate(timeout=30)
        self.assertNotEqual(runner.returncode, 0)
        self.assertIn("storage", err + out)
        self.assertNotIn("Traceback", err)
        self.assertFalse((self.store / f"{FRESH}.exported").exists())
        self.lock_directory(0o700)
        server.delay = 0
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH, FRESH])
        self.assertTrue((self.store / f"{FRESH}.exported").exists())

    def test_nothing_is_sent_when_the_first_cutoff_cannot_be_saved(self):
        self.store.mkdir()
        (self.store / ".export.state.tmp").mkdir()
        self.add_record(FRESH, time.time() + 5)
        server = self.stub()
        result = self.auto(server)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage", result.stderr)
        self.assertEqual(server.requests, [])
        (self.store / ".export.state.tmp").rmdir()
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH])

    def test_state_write_failure_is_storage_not_connection(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        (self.store / ".export.state.tmp").mkdir()
        result = self.auto(server)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage", result.stderr)
        self.assertNotIn("connection", result.stderr)


class DurabilityTests(Base):
    def test_marker_writes_end_with_a_directory_fsync(self):
        self.store.mkdir()
        modes = []
        real = os.fsync

        def spy(descriptor):
            modes.append(stat.S_ISDIR(os.fstat(descriptor).st_mode))
            return real(descriptor)

        with mock.patch("os.fsync", spy):
            test_ci.ci.mark_sent(self.store, [{"run_id": FRESH}], "exported")
        self.assertEqual(modes, [True])
        modes.clear()
        with mock.patch("os.fsync", spy):
            test_ci.ci.write_state(self.store, test_ci.ci.fresh_state(1.0))
        self.assertEqual(modes, [False, True])


class StateSchemaTests(Base):
    BAD = [
        {"cutoff": "x"}, {"cutoff": float("inf")}, {"cutoff": float("nan")}, {"cutoff": -5}, {"cutoff": 1e300}, {"cutoff": True},
        {"failures": "3"}, {"failures": -1}, {"failures": 10**12}, {"failures": 1.5}, {"failures": True},
        {"next_attempt": float("inf")}, {"next_attempt": float("nan")}, {"next_attempt": "later"}, {"next_attempt": -1},
        {"last_attempt": "/home/x"}, {"last_success": float("inf")},
        {"last_error_class": "/home/barney/.ssh/id_rsa --password=hunter2"}, {"last_error_class": 7},
        {"last_run": "/etc/passwd"}, {"last_run": {"sent": "/etc/passwd", "rejected": 0, "unreadable": 0, "waiting": 0}},
        {"last_run": {"sent": 1, "rejected": 0, "unreadable": 0}}, {"last_run": {"sent": 1, "rejected": 0, "unreadable": 0, "waiting": 0, "path": "/x"}},
        {"extra": "/home/barney"}, {"schema": 2}, {"schema": True}, {"boot_id": "../../etc/passwd"}, {"retry_at_boot": float("inf")},
        {"last_run": {"sent": 1, "rejected": 0, "unreadable": 0, "waiting": -1}}, {"last_run": {"sent": 1.5, "rejected": 0, "unreadable": 0, "waiting": 0}},
    ]

    def test_a_state_missing_a_field_is_reset(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        for key in list(self.state()):
            state = self.state()
            del state[key]
            (self.store / "export.state").write_text(json.dumps(state))
            self.assertEqual(self.auto(server).returncode, 0, key)
            self.assertGreater(self.state()["cutoff"], time.time() - 120, key)

    def test_every_malformed_state_resets_to_forward_only_and_never_crashes_or_leaks(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        good = self.state()
        for change in self.BAD:
            (self.store / "export.state").write_text(json.dumps(dict(good, **change)))
            status = self.ci("export-status")
            self.assertEqual(status.returncode, 0, change)
            self.assertFalse(json.loads(self.ci("export-status", "--json").stdout)["initialised"], change)
            self.assertNotIn("Traceback", status.stderr, change)
            for leaked in ("/home/", "hunter2", "/etc/passwd", "id_rsa", "later"):
                self.assertNotIn(leaked, status.stdout + status.stderr, change)
            result = self.auto(server, "--backfill-days", "14")
            self.assertEqual(result.returncode, 0, (change, result.stderr))
            self.assertNotIn("Traceback", result.stderr, change)
            self.assertGreater(self.state()["cutoff"], time.time() - 120, change)
            self.assertEqual(server.requests, [], change)

    def test_non_json_state_is_also_reset(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        for text in ("[]", "null", "NaN", "\x00\x01", '{"cutoff": Infinity}'):
            (self.store / "export.state").write_text(text)
            self.assertEqual(self.ci("export-status").returncode, 0, text)
            self.assertEqual(self.auto(server).returncode, 0, text)
        self.assertEqual(server.requests, [])


class MalformedSpoolTests(Base):
    def test_unreadable_entries_are_skipped_counted_and_never_marked(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        (self.store / "junk.json").write_text("{")
        record = json.loads((self.store / f"{FRESH}.json").read_text())
        (self.store / "huge.json").write_text(json.dumps(dict(record, run_id="1" * 32)) + " " * (2 << 20))
        os.mkfifo(self.store / "pipe.json")
        outside = self.tmp / "outside.json"
        outside.write_text(json.dumps(dict(record, run_id="2" * 32)))
        (self.store / "link.json").symlink_to(outside)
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
        racers = [self.spawn_auto(server, stdout=subprocess.PIPE, text=True) for _ in range(3)]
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
        automatic = self.spawn_auto(server, stdout=subprocess.DEVNULL)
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
        exporter = self.spawn_auto(server, stdout=subprocess.DEVNULL)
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
            result = self.auto("http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0)

    def test_limits_are_bounded_on_the_command_line(self):
        for flags in (("--max-age-days", "0"), ("--max-age-days", "400"), ("--max-records", "99999"), ("--max-seconds", "9999"), ("--max-seconds", "121"), ("--max-records", "2001"), ("--max-age-days", "15"), ("--backfill-days", "15")):
            result = self.auto("http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0, flags)


if __name__ == "__main__":
    unittest.main()
