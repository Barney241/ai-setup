import argparse
import errno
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
import urllib.error
from unittest import mock

from tests import test_ci

ci = test_ci.ci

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
        self.stream = False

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
        if server.stream:
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                for _ in range(600):
                    self.wfile.write(b" " * 65536)
                    self.wfile.flush()
                    time.sleep(0.02)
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

    def options(self, seconds=120, **changes):
        return argparse.Namespace(**dict(dict(backfill_days=0, max_age_days=14, max_seconds=seconds, max_records=2000, host="h"), **changes))

    def run_in_process(self, server, seconds=120, **changes):
        return ci.run_auto(self.options(seconds, **changes), self.store, server.url)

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
            self.assertIn("the collector endpoint must be a plain http(s) URL", result.stderr, endpoint)
            self.assertNotIn("pass", result.stdout + result.stderr)
        missing = self.ci("export", "--auto", "--host", "h")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("export needs AI_SETUP_TELEMETRY_ENDPOINT", missing.stderr)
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
        for exemptions in ("example.invalid,other.test", "*", "127.0.0.2"):
            self.add_record(f"{len(exemptions):032x}", time.time() + 5)
            unrelated = dict(env, no_proxy=exemptions, NO_PROXY=exemptions)
            self.assertEqual(self.auto(server, env=unrelated).returncode, 0, exemptions)
            self.assertIn(f"{len(exemptions):032x}", server.run_ids(), exemptions)
            self.assertEqual((trap.requests, trap.gets), ([], []), exemptions)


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
        self.assertIn("takes the collector from AI_SETUP_TELEMETRY_ENDPOINT only", result.stderr)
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
            self.assertRegex(result.stderr, "needs AI_SETUP_TELEMETRY_ENDPOINT|must be a plain http", repr(endpoint))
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
        (self.store / ".export.state.tmp").mkdir()
        server = self.stub()
        result = self.auto(server)
        self.assertIn("storage", result.stderr)
        self.assertEqual(server.requests, [])
        self.add_record(FRESH)
        (self.store / ".export.state.tmp").rmdir()
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [FRESH])

    def test_a_stale_first_attempt_stamp_cannot_backfill_more_than_a_day(self):
        self.store.mkdir()
        stamp = self.store / "export.first"
        stamp.touch()
        os.utime(stamp, (time.time() - 5 * 86400, time.time() - 5 * 86400))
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
        self.assertEqual(sorted(path.name for path in self.store.iterdir() if not path.name.endswith((".json", ".exported"))), ["export.first", "export.lock", "export.state"])

    def test_auto_refuses_flags_that_could_widen_the_export(self):
        for flags in (("--all",), ("--dry-run",)):
            result = self.auto("http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot be combined with --endpoint, --all or --dry-run", result.stderr, flags)

    def test_limits_are_bounded_on_the_command_line(self):
        for flags in (("--max-age-days", "0"), ("--max-age-days", "400"), ("--max-records", "99999"), ("--max-seconds", "9999"), ("--max-seconds", "121"), ("--max-records", "2001"), ("--max-age-days", "15"), ("--backfill-days", "15")):
            result = self.auto("http://127.0.0.1:1", *flags)
            self.assertNotEqual(result.returncode, 0, flags)
            self.assertIn("must be between", result.stderr, flags)

    def test_the_documented_limits_themselves_are_accepted(self):
        server = self.stub()
        flags = ("--max-age-days", "14", "--max-records", "2000", "--max-seconds", "120", "--backfill-days", "14")
        result = self.auto(server, *flags)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.store / "export.state").exists())



def disk_full(*arguments, **keywords):
    raise OSError(errno.ENOSPC, "simulated disk full")


def failing_open_for(suffix, real):
    def opener(path, *arguments, **keywords):
        if str(path).endswith(suffix):
            disk_full()
        return real(path, *arguments, **keywords)

    return opener


class FirstAttemptTests(Base):
    def test_a_manual_export_cannot_set_the_first_automatic_cutoff(self):
        manual, automatic = self.stub(), self.stub()
        self.store.mkdir()
        result = self.ci("export", "--endpoint", manual.url, "--host", "h")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.store / "export.state").exists())
        self.assertTrue((self.store / "export.lock").exists())
        self.add_record(FRESH)
        time.sleep(0.05)
        result = self.auto(automatic)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(automatic.run_ids(), [])
        self.add_record("d" * 32, time.time() + 1)
        self.assertEqual(self.auto(automatic).returncode, 0)
        self.assertEqual(automatic.run_ids(), ["d" * 32])

    def test_a_pre_existing_lock_file_does_not_move_the_cutoff_back(self):
        self.store.mkdir()
        lock = self.store / "export.lock"
        lock.touch()
        os.utime(lock, (time.time() - 3600, time.time() - 3600))
        self.add_record(FRESH, time.time() - 1800)
        server = self.stub()
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), [])

    def test_the_first_automatic_attempt_is_stamped_once_and_kept(self):
        server = self.stub()
        self.assertEqual(self.auto(server).returncode, 0)
        stamp = self.store / "export.first"
        first = stamp.stat().st_mtime
        (self.store / "export.state").unlink()
        time.sleep(0.05)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(stamp.stat().st_mtime, first)


class DurableCutoffTests(Base):
    def failing_state_directory_sync(self):
        real = ci.sync_directory

        def sync(directory):
            if (pathlib.Path(directory) / "export.state").exists():
                disk_full()
            return real(directory)

        return mock.patch.object(ci, "sync_directory", sync)

    def test_no_request_is_made_while_the_cutoff_cannot_be_made_durable(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 1)
        with self.failing_state_directory_sync():
            for _ in range(3):
                with self.assertRaisesRegex(ci.ExportFailure, "^storage$"):
                    self.run_in_process(server)
                self.assertEqual(server.requests, [])
        self.assertTrue((self.store / "export.state").exists())
        outcome = self.run_in_process(server)
        self.assertEqual(outcome[0], {"sent": 1, "rejected": 0})
        self.assertEqual(server.run_ids(), [FRESH])

    def test_a_failed_rename_of_the_first_cutoff_sends_nothing_and_recovers(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 1)
        with mock.patch.object(ci.os, "replace", disk_full):
            with self.assertRaisesRegex(ci.ExportFailure, "^storage$"):
                self.run_in_process(server)
        self.assertEqual(server.requests, [])
        self.assertEqual(self.run_in_process(server)[0], {"sent": 1, "rejected": 0})

    def test_a_failed_state_file_creation_sends_nothing(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 1)
        with mock.patch.object(ci.os, "open", failing_open_for(".export.state.tmp", os.open)):
            with self.assertRaisesRegex(ci.ExportFailure, "^storage$"):
                self.run_in_process(server)
        self.assertEqual(server.requests, [])
        self.assertEqual(self.run_in_process(server)[0], {"sent": 1, "rejected": 0})

    def test_a_failed_first_attempt_stamp_sends_nothing(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 1)
        with mock.patch.object(ci.os, "open", failing_open_for("export.first", os.open)):
            with self.assertRaisesRegex(ci.ExportFailure, "^storage$"):
                self.run_in_process(server)
        self.assertEqual(server.requests, [])


class StorageErrorClassTests(Base):
    def test_a_lock_that_cannot_be_created_is_storage_and_nothing_is_sent(self):
        server = self.stub()
        self.store.mkdir()
        self.add_record(FRESH, time.time() + 1)
        with mock.patch.object(ci.os, "open", failing_open_for("export.lock", os.open)):
            with self.assertRaisesRegex(ci.ExportFailure, "^storage$"):
                self.run_in_process(server)
        self.assertEqual(server.requests, [])

    def test_a_lock_the_kernel_refuses_is_storage_with_no_traceback(self):
        server = self.stub()
        environment = {"AI_SETUP_TELEMETRY_ENDPOINT": server.url}
        with mock.patch.object(ci.fcntl, "flock", side_effect=OSError(errno.ENOLCK, "no locks")), mock.patch.dict(ci.os.environ, environment):
            with self.assertRaisesRegex(SystemExit, "export failed: storage"):
                ci.export_auto(self.options(), self.store)
        self.assertEqual(server.requests, [])

    def test_a_marker_that_cannot_be_written_is_storage_and_the_run_is_sent_again_later(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)
        real = pathlib.Path.touch

        def touch(path, *arguments, **keywords):
            if path.name.endswith(".exported"):
                disk_full()
            return real(path, *arguments, **keywords)

        with mock.patch.object(pathlib.Path, "touch", touch):
            failure = self.run_in_process(server)[3]
        self.assertEqual(failure, "storage")
        self.assertEqual(self.state()["last_error_class"], "storage")
        self.assertEqual(server.run_ids(), [FRESH])
        self.assertFalse((self.store / f"{FRESH}.exported").exists())
        self.unlock_backoff()
        self.run_in_process(server)
        self.assertEqual(server.run_ids(), [FRESH, FRESH])
        self.assertTrue((self.store / f"{FRESH}.exported").exists())


class StateDecodingTests(Base):
    def prepared(self):
        server = self.stub()
        self.auto(server)
        return server

    def exercise(self, server, label):
        status = self.ci("export-status")
        self.assertEqual(status.returncode, 0, label)
        self.assertNotIn("Traceback", status.stderr, label)
        report = json.loads(self.ci("export-status", "--json").stdout)
        self.assertFalse(report["initialised"], label)
        result = self.auto(server, "--backfill-days", "14")
        self.assertEqual(result.returncode, 0, (label, result.stderr))
        self.assertNotIn("Traceback", result.stderr, label)
        self.assertEqual(server.requests, [], label)
        self.assertGreater(self.state()["cutoff"], time.time() - 120, label)

    def test_states_with_unhashable_or_gigantic_values_are_reset_without_a_traceback(self):
        server = self.prepared()
        good = self.state()
        for change in ({"last_error_class": []}, {"last_error_class": {}}, {"last_error_class": [["x"]]}, {"cutoff": 10**1000},
                       {"failures": 10**1000}, {"next_attempt": 10**1000}, {"retry_at_boot": 10**1000}, {"last_attempt": -(10**1000)},
                       {"scan_after": []}, {"scan_after": "../../etc/passwd"}, {"scan_after": 7}, {"boot_id": []}, {"last_run": []}):
            (self.store / "export.state").write_text(json.dumps(dict(good, **change)))
            self.exercise(server, change)

    def test_a_state_that_is_not_utf8_or_not_text_is_reset(self):
        server = self.prepared()
        for raw in (b"\xff\xfe\x00{", b'{"cutoff": "\xc3("}', b"\x00" * 100, b""):
            (self.store / "export.state").write_bytes(raw)
            self.exercise(server, raw)

    def test_an_oversized_state_is_never_parsed(self):
        server = self.prepared()
        good = self.state()
        (self.store / "export.state").write_text(json.dumps(good) + " " * (1 << 17))
        self.exercise(server, "oversized")

    def test_a_symlinked_state_is_replaced_by_a_regular_file(self):
        server = self.prepared()
        target = self.tmp / "elsewhere.json"
        target.write_text(json.dumps(self.state()))
        (self.store / "export.state").unlink()
        (self.store / "export.state").symlink_to(target)
        self.exercise(server, "symlink")
        self.assertTrue(stat.S_ISREG((self.store / "export.state").lstat().st_mode))

    def test_a_state_that_is_a_named_pipe_cannot_hold_the_exporter(self):
        server = self.prepared()
        (self.store / "export.state").unlink()
        os.mkfifo(self.store / "export.state")
        began = time.monotonic()
        result = self.ci("export-status")
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(result.returncode, 0, result.stderr)
        began = time.monotonic()
        result = self.auto(server, "--max-seconds", "3")
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(stat.S_ISREG((self.store / "export.state").lstat().st_mode))

    def test_a_named_pipe_in_the_state_temp_slot_cannot_hold_the_exporter(self):
        server = self.prepared()
        os.mkfifo(self.store / ".export.state.tmp")
        self.add_record(FRESH, time.time() + 1)
        began = time.monotonic()
        result = self.auto(server, "--max-seconds", "3")
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(server.run_ids(), [FRESH])


class RunBudgetTests(Base):
    def test_a_slow_marker_scan_cannot_outlast_the_run_budget(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)
        real = ci.marked_ids

        def slow(directory):
            time.sleep(3)
            return real(directory)

        began = time.monotonic()
        with mock.patch.object(ci, "marked_ids", slow):
            tally, malformed, waiting, failure = self.run_in_process(server, 1)
        self.assertLess(time.monotonic() - began, 2.2)
        self.assertEqual((server.requests, failure, tally), ([], None, {"sent": 0, "rejected": 0}))
        self.assertEqual(self.state()["failures"], 0)
        self.assertEqual(self.state()["last_run"]["scan_incomplete"], 1)

    def test_a_slow_record_listing_cannot_outlast_the_run_budget(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)

        def slow(path):
            time.sleep(3)
            return True

        began = time.monotonic()
        with mock.patch.object(ci, "readable_record_file", slow):
            self.run_in_process(server, 1)
        self.assertLess(time.monotonic() - began, 2.2)
        self.assertEqual(server.requests, [])

    def test_the_run_budget_leaves_the_per_request_timeouts_intact(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)
        server.delay = 20
        began = time.monotonic()
        tally, malformed, waiting, failure = self.run_in_process(server, 30)
        self.assertLess(time.monotonic() - began, 15)
        self.assertEqual(failure, "timeout")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)


class EmptyEndpointTests(Base):
    def test_auto_refuses_any_endpoint_flag_even_an_empty_one(self):
        self.seed()
        configured, other = self.stub(), self.stub()
        self.auto(configured)
        self.add_record(FRESH)
        for flag in (["--endpoint="], ["--endpoint", ""], ["--endpoint", other.url], [f"--endpoint={other.url}"]):
            result = self.ci("export", "--auto", "--host", "h", *flag, env=self.endpoint_env(configured))
            self.assertNotEqual(result.returncode, 0, flag)
            self.assertIn("takes the collector from AI_SETUP_TELEMETRY_ENDPOINT only", result.stderr, flag)
        self.assertEqual((configured.run_ids(), other.requests), ([], []))
        self.assertEqual(self.auto(configured).returncode, 0)
        self.assertEqual(configured.run_ids(), [FRESH])


class StorageUnderTheDeadlineTests(Base):
    def test_a_slow_state_read_cannot_outlast_the_run_budget(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)
        real = ci.state_bytes

        def slow(directory):
            time.sleep(3)
            return real(directory)

        began = time.monotonic()
        with mock.patch.object(ci, "state_bytes", slow):
            outcome = self.run_in_process(server, 1)
        self.assertLess(time.monotonic() - began, 2.2)
        self.assertIsNone(outcome)
        self.assertEqual(server.requests, [])
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_a_slow_first_state_write_cannot_outlast_the_run_budget(self):
        server = self.stub()
        self.add_record(FRESH, time.time() + 1)
        real = ci.write_state

        def slow(directory, state):
            time.sleep(3)
            return real(directory, state)

        began = time.monotonic()
        with mock.patch.object(ci, "write_state", slow):
            outcome = self.run_in_process(server, 1)
        self.assertLess(time.monotonic() - began, 2.2)
        self.assertIsNone(outcome)
        self.assertEqual(server.requests, [])

    def test_a_slow_final_state_write_is_cut_off_shortly_after_the_budget(self):
        server = self.stub()
        self.run_in_process(server)
        self.add_record(FRESH, time.time() + 1)
        real = ci.write_state
        calls = []

        def slow(directory, state):
            calls.append(1)
            time.sleep(3)
            return real(directory, state)

        began = time.monotonic()
        with mock.patch.object(ci, "write_state", slow):
            tally = self.run_in_process(server, 1)[0]
        self.assertLess(time.monotonic() - began, 2.4)
        self.assertEqual((tally, calls), ({"sent": 1, "rejected": 0}, [1]))
        self.assertTrue((self.store / f"{FRESH}.exported").exists())


class ScanProgressTests(Base):
    def slow_reads(self):
        real = ci.readable_record_file

        def slow(path):
            time.sleep(0.4)
            return real(path)

        return mock.patch.object(ci, "readable_record_file", slow)

    def test_a_scan_that_times_out_resumes_where_it_stopped_so_the_newest_run_is_not_starved(self):
        server = self.stub()
        self.auto(server)
        ids = [str(number) * 32 for number in range(1, 7)]
        for number, run_id in enumerate(ids):
            self.add_record(run_id, time.time() + 5 + number)
        with self.slow_reads():
            self.run_in_process(server, 2)
        first = list(server.run_ids())
        self.assertTrue(0 < len(first) < 6, first)
        self.assertEqual(self.state()["last_run"]["scan_incomplete"], 1)
        self.assertIsNotNone(self.state()["scan_after"])
        with self.slow_reads():
            self.run_in_process(server, 2)
        with self.slow_reads():
            self.run_in_process(server, 2)
        self.assertEqual(sorted(set(server.run_ids())), ids)
        self.assertEqual(len(server.run_ids()), 6)
        self.run_in_process(server)
        self.assertIsNone(self.state()["scan_after"])
        self.assertEqual(self.state()["last_run"]["scan_incomplete"], 0)

    def test_status_tells_a_partial_count_from_a_complete_one(self):
        server = self.stub()
        self.auto(server)
        for number in range(1, 7):
            self.add_record(str(number) * 32, time.time() + 5)
        with self.slow_reads():
            self.run_in_process(server, 2)
        report = json.loads(self.ci("export-status", "--json").stdout)
        self.assertTrue(report["last_scan_incomplete"])
        self.run_in_process(server)
        self.run_in_process(server)
        report = json.loads(self.ci("export-status", "--json").stdout)
        self.assertFalse(report["last_scan_incomplete"])

    def test_rotation_visits_every_name_once(self):
        names = ["a", "b", "c", "d"]
        self.assertEqual(ci.rotated(names, None), names)
        self.assertEqual(ci.rotated(names, "b"), ["c", "d", "a", "b"])
        self.assertEqual(ci.rotated(names, "d"), ["a", "b", "c", "d"])
        self.assertEqual(ci.rotated(names, "bb"), ["c", "d", "a", "b"])
        self.assertEqual(ci.rotated([], "x"), [])


class ResponseStatusTests(Base):
    def prepared(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        return server

    def test_only_a_200_answer_marks_a_run_as_sent(self):
        server = self.prepared()
        for code in (201, 202, 204, 206, 226):
            server.status = code
            self.auto(server)
            self.assertFalse((self.store / f"{FRESH}.exported").exists(), code)
            self.assertEqual(self.state()["last_error_class"], "bad_response", code)
            self.unlock_backoff()
        server.status = 200
        self.auto(server)
        self.assertTrue((self.store / f"{FRESH}.exported").exists())

    def test_manual_export_does_not_mark_runs_on_a_non_200_answer(self):
        self.seed()
        server = self.stub()
        server.status = 204
        result = self.ci("export", "--endpoint", server.url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(self.store.glob("*.exported")), [])

    def test_a_status_outside_100_to_599_is_a_protocol_failure_that_keeps_the_state_valid(self):
        server = self.prepared()
        cutoff = self.state()["cutoff"]
        for code in (600, 700, 999):
            server.status = code
            result = self.auto(server)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual((self.state()["last_error_class"], self.state()["cutoff"]), ("protocol", cutoff), code)
            self.assertTrue(json.loads(self.ci("export-status", "--json").stdout)["initialised"], code)
            self.unlock_backoff()
        server.status = 200
        self.auto(server)
        self.assertTrue((self.store / f"{FRESH}.exported").exists())
        self.assertEqual(server.run_ids().count(FRESH), 4)

    def test_every_error_class_a_status_can_produce_is_a_valid_state_class(self):
        for code in (100, 199, 250, 301, 399, 400, 404, 429, 499, 500, 503, 599, 600, 999):
            error = urllib.error.HTTPError("http://h", code, "x", {}, None)
            self.addCleanup(error.close)
            self.assertIn(ci.error_class(error), ci.ERROR_CLASSES, code)


class StreamedResponseTests(Base):
    def test_a_body_without_a_length_is_read_only_up_to_the_limit(self):
        self.seed()
        server = self.stub()
        self.auto(server)
        self.add_record(FRESH)
        server.stream = True
        began = time.monotonic()
        result = self.auto(server)
        self.assertLess(time.monotonic() - began, 6)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()["last_error_class"], "bad_response")
        self.assertFalse((self.store / f"{FRESH}.exported").exists())


class RecordSizeBoundaryTests(Base):
    def padded(self, run_id, size):
        template = json.loads(test_ci.FIXTURES.read_text())[0]
        record = dict(template, run_id=run_id, job_run_id=run_id, started_at=time.time() + 5)
        text = json.dumps(record)
        (self.store / f"{run_id}.json").write_text(text + " " * (size - len(text)))
        self.assertEqual((self.store / f"{run_id}.json").stat().st_size, size)

    def test_a_record_of_exactly_one_mebibyte_is_read_and_one_byte_more_is_not(self):
        server = self.stub()
        self.auto(server)
        self.padded("a" * 32, 1 << 20)
        self.padded("b" * 32, (1 << 20) + 1)
        self.assertEqual(self.auto(server).returncode, 0)
        self.assertEqual(server.run_ids(), ["a" * 32])
        self.assertEqual(self.state()["last_run"]["unreadable"], 1)


ENDPOINT_GRAMMAR = {
    "http://100.64.0.1:4318": True,
    "https://collector.example:443/otlp": True,
    "http://localhost:8080/prefix/": True,
    "http://[::1]:4318": True,
    "http://[fd00::1]/v1": True,
    "http://h": True,
    "http://h:1": True,
    "http://h:65535": True,
    "http://my_collector:4318": True,
    "http://Collector.Example": True,
    "http://[2001:DB8::1]:8080": True,
    "http://[::1]/v1": True,
    "http://[::]": True,
    "http://[1::]": True,
    "http://[1:2:3:4:5:6:7:8]": True,
    "http://h/a/b-c_d.e~f:g": True,
    "http://127.0.0.1/a%20b": False,
    "http://[::ffff:127.0.0.1]:4318": False,
    "http://[::ffff:1.2.3.4]": False,
    "http://localhost:": False,
    "http://localhost:04318": False,
    "http://localhost:00": False,
    "http://h:0": False,
    "http://h:65536": False,
    "http://h:99999": False,
    "http://h:123456": False,
    "http://h:-1": False,
    "http://h:+80": False,
    "http://h:80:80": False,
    "http://127.0.0.1:not-a-port": False,
    "http:///missing-host": False,
    "http:///": False,
    "http://": False,
    "http://:4318": False,
    "http://[:::1]:4318": False,
    "http://[:::]": False,
    "http://[1:2]": False,
    "http://[1:2:3:4:5:6:7:8:9]": False,
    "http://[1::2::3]": False,
    "http://[12345::1]": False,
    "http://[abcd]": False,
    "http://[abcd]:4318": False,
    "http://[::g]": False,
    "http://[]": False,
    "http://[::1": False,
    "http://::1": False,
    "http://[::1]x": False,
    "http://[::1%25eth0]": False,
    "http://[fe80::1%eth0]": False,
    "http://h/?x=1": False,
    "http://h?x=1": False,
    "http://h/#f": False,
    "http://h#f": False,
    "http://h/?": False,
    "http://u:p@h": False,
    "http://u@h": False,
    "http://:p@h": False,
    "http://h@": False,
    "ftp://h": False,
    "file:///x": False,
    "HTTP://h": False,
    "Https://h": False,
    "//h": False,
    "h": False,
    "": False,
    "http://h/a b": False,
    " http://h": False,
    "http://h ": False,
    "http://h\n": False,
    "http://h/a\nb": False,
    "http://h/a\tb": False,
    "http://h/a\x01": False,
    "http://h\x7f": False,
    "http://h/$HOME": False,
    "http://h/\"x\"": False,
    "http://h/'x'": False,
    "http://h/a\\b": False,
    "http://h/a%2e": False,
    "http://h/%": False,
    "http://h.": False,
    "http://h.:4318": False,
    "http://.h": False,
    "http://h..example": False,
    "http://-h": False,
    "http://h-": False,
    "http://a b": False,
    "http://h/\u00e9": False,
    "http://\u00e9.example": False,
    "http://h/a;b": False,
    "http://h/a,b": False,
    "http://h/a=b": False,
}


class EndpointGrammarTests(Base):
    def packaged_accepts(self, endpoint):
        result = self.ci("export", "--endpoint", endpoint)
        if result.returncode == 0:
            return True
        self.assertIn("must be a plain http", result.stderr, repr(endpoint))
        self.assertNotIn("Traceback", result.stderr, repr(endpoint))
        return False

    def test_the_four_inputs_the_module_always_refused_are_refused_by_the_command_too(self):
        for endpoint in ("http://127.0.0.1/a%20b", "http://[::ffff:127.0.0.1]:4318", "http://localhost:", "http://localhost:04318"):
            self.assertIsNone(ci.configured_endpoint(endpoint), endpoint)
            self.assertFalse(self.packaged_accepts(endpoint), endpoint)

    def test_the_packaged_command_matches_the_documented_grammar_on_every_row(self):
        for endpoint, expected in ENDPOINT_GRAMMAR.items():
            if not endpoint:
                continue
            self.assertEqual(ci.configured_endpoint(endpoint) is not None, expected, repr(endpoint))
            self.assertEqual(self.packaged_accepts(endpoint), expected, repr(endpoint))

    def test_the_configured_environment_endpoint_follows_the_same_grammar(self):
        for endpoint in ("http://localhost:04318", "http://127.0.0.1/a%20b"):
            result = self.ci("export", env=dict(self.env, AI_SETUP_TELEMETRY_ENDPOINT=endpoint))
            self.assertNotEqual(result.returncode, 0, endpoint)
            self.assertIn("must be a plain http", result.stderr, endpoint)


class ModuleMatrixTests(unittest.TestCase):
    def matrix(self):
        path = os.environ.get("AI_SETUP_TEST_MODULE_MATRIX")
        if not path:
            self.skipTest("the Home Manager matrix is built by the Nix check")
        return json.loads(pathlib.Path(path).read_text())

    def test_the_matrix_holds_exactly_the_documented_grammar_rows(self):
        self.assertEqual({row["endpoint"] for row in self.matrix()["endpointMatrix"]}, set(ENDPOINT_GRAMMAR))

    def test_the_module_and_the_command_accept_exactly_the_same_endpoints(self):
        for row in self.matrix()["endpointMatrix"]:
            endpoint = row["endpoint"]
            expected = ENDPOINT_GRAMMAR[endpoint]
            self.assertEqual(ci.configured_endpoint(endpoint) is not None, expected, repr(endpoint))
            self.assertEqual(row["implicit"]["timer"], False, repr(endpoint))
            self.assertEqual(row["implicit"]["warned"], False, repr(endpoint))
            self.assertEqual(row["forced"]["assertionsOk"], expected, repr(endpoint))

    def test_the_default_interface(self):
        scenarios = self.matrix()["scenarios"]
        default = "export --auto --max-age-days 14 --max-records 2000 --backfill-days 0"
        for name in ("forced",):
            self.assertEqual((scenarios[name]["timer"], scenarios[name]["service"], scenarios[name]["arguments"], scenarios[name]["calendar"]), (True, True, default, "*:0/15"), name)
        for name in ("default", "explicitFalse", "optOut", "parentDisabled", "parentDisabledForced", "noEndpoint", "noTelemetryDefault", "invalidEndpoint", "invalidEndpointOptOut"):
            self.assertEqual((scenarios[name]["timer"], scenarios[name]["service"]), (False, False), name)
        self.assertFalse(scenarios["invalidEndpoint"]["warned"])
        self.assertTrue(scenarios["default"]["assertionsOk"])
        self.assertFalse(scenarios["noEndpointForced"]["assertionsOk"])
        self.assertFalse(scenarios["invalidEndpointForced"]["assertionsOk"])
        self.assertEqual(scenarios["custom"]["arguments"], "export --auto --max-age-days 3 --max-records 75 --backfill-days 2")
        self.assertEqual(scenarios["custom"]["calendar"], "daily")


if __name__ == "__main__":
    unittest.main()
