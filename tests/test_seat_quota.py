import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "precision-review" / "scripts" / "seat-quota"
RESET = 1798375069

CODEX = """#!{python}
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if message.get("id") == 1:
        print(json.dumps({{"id": 1, "result": {{}}}}), flush=True)
    if message.get("method") == "account/rateLimits/read":
        print(json.dumps({{"id": 2, **json.loads({reply!r})}}), flush=True)
"""
AGY = """#!{python}
import sys
assert sys.argv[1:] == ["usage", "--json"]
print({reply!r})
sys.exit({code})
"""

SILENT_WRAPPER = """#!{python}
import pathlib, subprocess, sys
worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
pathlib.Path({reply!r}.strip(chr(34))).write_text(str(worker.pid))
worker.wait()
"""


def load_script():
    loader = importlib.machinery.SourceFileLoader("seat_quota", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("seat_quota", loader))
    with mock.patch.object(sys, "dont_write_bytecode", True):
        loader.exec_module(module)
    return module


def is_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z" if stat.parent.parent.is_dir() else True
    except FileNotFoundError:
        return False


def codex_limits(used, allowed=True):
    return {"result": {
        "ordinaryUsageAllowed": allowed,
        "rateLimits": {"primary": {"usedPercent": used, "resetsAt": RESET}, "secondary": None},
        "accountId": "private-account",
    }}


def agy_limits(gemini, other=0.5):
    def group(name, remaining):
        return {"name": name, "buckets": [
            {"remaining_fraction": remaining, "reset_time": "2026-12-27T12:20:08Z"},
            {"disabled": True, "remaining_fraction": 0},
        ]}
    return {"command": {"data": {"groups": [
        group("Gemini Models", gemini), group("Claude and GPT models", other),
    ]}}}


class SeatQuotaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bin = Path(directory.name)

    def install(self, name, template, reply, code=0):
        path = self.bin / name
        path.write_text(template.format(python=sys.executable, reply=json.dumps(reply), code=code))
        path.chmod(0o755)

    def run_script(self, *providers):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *providers], capture_output=True, text=True, timeout=60,
            env={**os.environ, "PATH": str(self.bin)},
        )

    def report(self, *providers):
        done = self.run_script(*providers)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.splitlines()

    def test_available_providers(self):
        self.install("codex", CODEX, codex_limits(99))
        self.install("agy", AGY, agy_limits(0.1))
        self.assertEqual(self.report(), ["codex: available", "antigravity: available"])

    def test_exhausted_providers_name_the_reset(self):
        self.install("codex", CODEX, codex_limits(100, allowed=False))
        self.install("agy", AGY, agy_limits(0))
        self.assertEqual(self.report(), [
            "codex: exhausted until 2026-12-27 12:37 UTC",
            "antigravity: exhausted until 2026-12-27 12:20 UTC",
        ])

    def test_codex_refusing_usage_is_exhausted_without_a_full_window(self):
        self.install("codex", CODEX, codex_limits(40, allowed=False))
        self.assertEqual(self.report("codex"), ["codex: exhausted"])

    def test_codex_windows_both_count_and_the_later_reset_wins(self):
        spent = {"usedPercent": 100, "resetsAt": RESET}
        cases = (
            ({"usedPercent": 10, "resetsAt": RESET - 7200}, spent),
            ({"usedPercent": 100, "resetsAt": RESET - 7200}, spent),
        )
        for primary, secondary in cases:
            with self.subTest(primary=primary):
                reply = codex_limits(0)
                reply["result"]["rateLimits"] = {"primary": primary, "secondary": secondary}
                self.install("codex", CODEX, reply)
                self.assertEqual(self.report("codex"), ["codex: exhausted until 2026-12-27 12:37 UTC"])

    def test_a_silent_wrapper_times_out_and_leaves_no_process(self):
        script = load_script()
        for provider, command in (("codex", "codex"), ("antigravity", "agy")):
            with self.subTest(provider=provider):
                pid_file = self.bin / f"{command}.pid"
                self.install(command, SILENT_WRAPPER, str(pid_file))
                with mock.patch.object(script, "TIMEOUT_SECONDS", 5), \
                        mock.patch.dict(os.environ, {"PATH": str(self.bin)}):
                    started = time.monotonic()
                    state = script.describe(provider)
                self.assertLess(time.monotonic() - started, 60)
                self.assertTrue(state.startswith("unknown"), state)
                worker = int(pid_file.read_text())
                deadline = time.monotonic() + 10
                while is_running(worker) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(is_running(worker))

    def test_reset_times_are_shown_in_utc(self):
        reply = agy_limits(0)
        for group in reply["command"]["data"]["groups"]:
            group["buckets"][0]["reset_time"] = "2026-12-27T17:20:08+05:00"
        self.install("agy", AGY, reply)
        self.assertEqual(self.report("antigravity"), ["antigravity: exhausted until 2026-12-27 12:20 UTC"])

    def test_codex_limit_signals_beat_a_window_below_full(self):
        for signal in ({"rateLimitReachedType": "rate_limit_reached"}, {"spendControlReached": True}):
            with self.subTest(signal=signal):
                reply = codex_limits(99)
                del reply["result"]["ordinaryUsageAllowed"]
                reply["result"]["rateLimits"].update(signal)
                self.install("codex", CODEX, reply)
                self.assertEqual(self.report("codex"), ["codex: exhausted"])

    def test_codex_without_a_usage_decision_is_unknown(self):
        for primary in (None, {"usedPercent": 40, "resetsAt": RESET}):
            with self.subTest(primary=primary):
                self.install("codex", CODEX, {"result": {
                    "ordinaryUsageAllowed": None, "rateLimits": {"primary": primary, "secondary": None},
                }})
                self.assertEqual(self.report("codex"), ["codex: unknown (codex gave no usage decision)"])

    def test_an_unusable_reset_time_does_not_stop_the_other_provider(self):
        reply = codex_limits(100)
        reply["result"]["rateLimits"]["primary"]["resetsAt"] = 10 ** 30
        self.install("codex", CODEX, reply)
        self.install("agy", AGY, agy_limits(0.4))
        self.assertEqual(self.report(), ["codex: unknown (OverflowError)", "antigravity: available"])

    def test_other_antigravity_models_do_not_decide_the_gemini_seat(self):
        self.install("agy", AGY, agy_limits(0.4, other=0))
        self.assertEqual(self.report("antigravity"), ["antigravity: available"])

    def test_failures_are_unknown_not_available(self):
        self.install("codex", CODEX, {"error": {"message": "signed out"}})
        self.install("agy", AGY, {}, code=1)
        self.assertEqual(self.report(), [
            "codex: unknown (codex returned an error)",
            "antigravity: unknown (agy usage failed)",
        ])

    def test_missing_clis_and_changed_replies_are_unknown(self):
        self.install("agy", AGY, {"command": {}})
        self.assertEqual(self.report(), [
            "codex: unknown (CLI not installed)", "antigravity: unknown (KeyError)",
        ])

    def test_unsupported_provider_is_refused(self):
        self.assertEqual(self.run_script("claude").returncode, 2)


if __name__ == "__main__":
    unittest.main()
