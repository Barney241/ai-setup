import contextlib
import errno
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = pathlib.Path(os.environ.get("AI_SETUP_TEST_CI", ROOT / "bin" / "ai-setup-ci"))
GB = 1024**3


def scope(name, cpu=None, memory=None):
    return {"id": name, "cpu": cpu, "memory": memory}


def scoped(*scopes):
    return json.dumps(list(scopes))

loader = importlib.machinery.SourceFileLoader("ai_setup_ci_admission", str(SCRIPT))
ci = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(ci)

SHIM = """
import importlib.machinery, importlib.util, json, os, pathlib, sys
loader = importlib.machinery.SourceFileLoader("ai_setup_ci", {script!r})
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
module.SENSOR_ROOT = pathlib.Path(os.environ["TEST_SENSORS"])
module.cgroup_limits = lambda: {{"cpu": ("limited", float(os.environ["TEST_CPU_QUOTA"])) if os.environ.get("TEST_CPU_QUOTA") else ("unlimited", None), "memory": ("unlimited", None)}}
real_scopes = module.cgroup_scopes
module.cgroup_scopes = lambda: json.loads(os.environ.get("TEST_SCOPES", "[]"))
if os.environ.get("TEST_AGED"):
    module.AGED_SECONDS = float(os.environ["TEST_AGED"])
headroom = os.environ.get("TEST_HEADROOM")
if os.environ.get("TEST_ROOMS"):
    rooms = json.loads(os.environ["TEST_ROOMS"])
elif headroom:
    rooms = {{scope["id"]: int(headroom) for scope in json.loads(os.environ.get("TEST_SCOPES", "[]")) if scope["memory"] is not None}} or {{"unscoped": int(headroom)}}
else:
    rooms = {{}}
module.cgroup_rooms = lambda: rooms
module.cgroup_headroom = lambda: min(rooms.values(), default=None)
if os.environ.get("TEST_CGROUP_ROOT"):
    import functools
    module.cgroup_scopes = functools.partial(real_scopes, os.environ["TEST_CGROUP_ROOT"], os.environ["TEST_CGROUP_MEMBERSHIP"], os.environ["TEST_CGROUP_MOUNTS"])
def unsupervisable(self):
    raise OSError(24, "Too many open files")
if os.environ.get("TEST_NO_SUPERVISION"):
    module.Supervisor.prepare = unsupervisable
def refused_group(pid, group):
    raise PermissionError(1, "Operation not permitted")
if os.environ.get("TEST_NO_KEEPER"):
    module.os.setpgid = refused_group
os.sched_getaffinity = lambda pid: set(range(8))
module.main()
"""

HOLD = """
import pathlib, sys, time
folder, name = pathlib.Path(sys.argv[1]), sys.argv[2]
def note(word):
    with open(folder / "events", "a") as handle:
        handle.write(f"{word} {name} {time.monotonic()}\\n")
note("start")
deadline = time.monotonic() + 60
while not (folder / f"release-{name}").exists() and time.monotonic() < deadline:
    time.sleep(0.02)
note("end")
"""

SURVIVOR = """
import os, pathlib, signal, subprocess, sys, time
folder = pathlib.Path(sys.argv[1])
if sys.argv[2] == "child":
    subprocess.Popen([sys.executable, __file__, str(folder), "grandchild"], start_new_session=True)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
(folder / f"{sys.argv[2]}.pid").write_text(str(os.getpid()))
time.sleep(60)
"""


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def wait_for(predicate, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = pathlib.Path(temporary.name)
        self.queue = self.tmp / "queue"
        self.sensors = self.tmp / "sensors"
        (self.sensors / "pressure").mkdir(parents=True)
        self.host()
        for name, source in (("shim.py", SHIM.format(script=str(SCRIPT))), ("hold.py", HOLD), ("survivor.py", SURVIVOR)):
            (self.tmp / name).write_text(source)
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("AI_SETUP_", "GITHUB_", "RUNNER_"))}
        self.env = dict(clean, AI_SETUP_CI_DIR=str(self.tmp / "store"), AI_SETUP_CI_QUEUE_DIR=str(self.queue), TEST_SENSORS=str(self.sensors), AI_SETUP_CI_CPU_BUDGET="2")
        self.processes = []
        self.addCleanup(self.stop)

    def stop(self):
        for release in self.processes:
            (self.tmp / f"release-{release[0]}").touch()
        for _, process in self.processes:
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for path in self.tmp.glob("*.pid"):
            try:
                os.kill(int(path.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass

    def host(self, available=32 * GB, cpu=0.0, stall=0.0):
        (self.sensors / "meminfo").write_text(f"MemTotal: {64 * GB // 1024} kB\nMemAvailable: {available // 1024} kB\n")
        (self.sensors / "pressure" / "cpu").write_text(f"some avg10={cpu:.2f} avg60=0.00 avg300=0.00 total=0\n")
        (self.sensors / "pressure" / "memory").write_text(f"some avg10=0.00 total=0\nfull avg10={stall:.2f} total=0\n")

    def argv(self, *args):
        return [sys.executable, "-I", str(self.tmp / "shim.py"), *args]

    def ci(self, *args, **env):
        return subprocess.run(self.argv(*args), env=dict(self.env, **env), capture_output=True, text=True, timeout=60)

    def hold(self, name, *options, **env):
        command = self.argv("run", *options, "--", sys.executable, str(self.tmp / "hold.py"), str(self.tmp), name)
        process = subprocess.Popen(command, env=dict(self.env, **env), stderr=subprocess.DEVNULL)
        self.processes.append((name, process))
        return process

    def release(self, *names):
        for name in names:
            (self.tmp / f"release-{name}").touch()

    def events(self):
        path = self.tmp / "events"
        return [line.split() for line in path.read_text().splitlines()] if path.exists() else []

    def started(self):
        return [name for word, name, _ in self.events() if word == "start"]

    def jobs(self):
        return json.loads(self.ci("status", "--json").stdout)["jobs"]

    def states(self):
        return sorted(job["state"] for job in self.jobs())

    def records(self):
        return [json.loads(path.read_text()) for path in sorted((self.tmp / "store").glob("*.json"))]

    def marker(self):
        return ["--", sys.executable, "-c", f"open({str(self.tmp / 'ran')!r}, 'w')"]

    def refused(self, status, *options, **env):
        result = self.ci("run", *options, *self.marker(), **env)
        self.assertEqual(result.returncode, status, (options, result.stderr))
        self.assertFalse((self.tmp / "ran").exists(), options)
        return result.stderr


class OptInTests(Case):
    def test_a_run_without_reservation_flags_never_touches_the_queue(self):
        probe = "import os; print(sorted(k for k in os.environ if k.startswith('AI_SETUP_CI_')))"
        self.host(available=0, cpu=100)
        result = self.ci("run", "--", sys.executable, "-c", probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("AI_SETUP_CI_SLOT", result.stdout)
        self.assertFalse(self.queue.exists())
        self.assertEqual(self.records()[0]["unavailable"]["queue_seconds"], "not_supplied")

    def test_impossible_or_unclear_reservations_are_refused_before_queueing(self):
        for options in (("--cpus", "3"), ("--cpus", "0"), ("--memory", "63G"), ("--memory", "lots"), ("--exclusive", "--cpus", "1"), ("--max-wait", "1"), ("--cpus", "1", "--max-wait", "-1"), ("--cpus", "1", "--max-wait", "inf")):
            self.refused(2, *options)
        self.refused(2, "--cpus", "1", AI_SETUP_CI_CPU_BUDGET="9")
        self.refused(2, "--cpus", "1", AI_SETUP_CI_MEMORY_BUDGET="64G")
        self.assertEqual(list(self.queue.glob("*.ticket")), [])

    def test_waiting_is_recorded_and_status_shows_labels_only(self):
        self.hold("first", "--cpus", "2", "--project", "alpha", "--job", "unit", "--step", "one")
        wait_for(lambda: self.started() == ["first"])
        secret = "ghp_" + "a1" * 20
        second = self.hold("second", "--cpus", "1", "--project", secret, "--job", "unit")
        wait_for(lambda: self.states() == ["running", "waiting"])
        status = self.ci("status", "--json").stdout
        stored = "".join(path.read_text() for path in self.queue.glob("*.ticket"))
        for hidden in (secret, "hold.py", str(self.tmp)):
            self.assertNotIn(hidden, status + stored)
        waiting = next(job for job in json.loads(status)["jobs"] if job["state"] == "waiting")
        self.assertEqual((waiting["project"], waiting["job"], waiting["waiting_for"]), (None, "unit", "cpus"))
        self.assertIn("alpha", self.ci("status").stdout)
        time.sleep(0.5)
        self.release("first", "second")
        self.assertEqual(second.wait(timeout=30), 0)
        waited = {record["job"] + "/" + str(record.get("step")): record["queue_seconds"] for record in self.records()}
        self.assertGreater(waited["unit/None"], 0.4)
        self.assertLess(waited["unit/one"], waited["unit/None"])


class AdmissionTests(Case):
    def test_concurrent_jobs_from_several_projects_stay_within_the_budget(self):
        names = [f"{project}{index}" for project in "abc" for index in range(2)]
        processes = [self.hold(name, "--cpus", "1", "--project", name[0]) for name in names]
        wait_for(lambda: len(self.started()) == 2)
        time.sleep(0.6)
        self.assertEqual(len(self.started()), 2)
        for name in names:
            self.release(name)
        self.assertEqual([process.wait(timeout=30) for process in processes], [0] * 6)
        running = peak = 0
        for word, _, _ in sorted(self.events(), key=lambda event: float(event[2])):
            running += 1 if word == "start" else -1
            peak = max(peak, running)
        self.assertEqual((peak, len(self.started()), self.jobs()), (2, 6, []))

    def test_the_project_holding_fewer_cpus_goes_first(self):
        self.hold("a1", "--cpus", "1", "--project", "a")
        self.hold("c1", "--cpus", "1", "--project", "c")
        wait_for(lambda: len(self.started()) == 2)
        self.hold("a2", "--cpus", "1", "--project", "a")
        wait_for(lambda: len(self.jobs()) == 3)
        self.hold("b1", "--cpus", "1", "--project", "b")
        wait_for(lambda: len(self.jobs()) == 4)
        self.release("c1")
        wait_for(lambda: len(self.started()) == 3)
        self.assertEqual(self.started()[2], "b1")

    def test_a_large_job_is_not_overtaken_by_a_later_small_one(self):
        self.hold("one", "--cpus", "1")
        wait_for(lambda: self.started() == ["one"])
        self.hold("large", "--exclusive")
        wait_for(lambda: len(self.jobs()) == 2)
        self.hold("small", "--cpus", "1")
        wait_for(lambda: len(self.jobs()) == 3)
        time.sleep(0.8)
        self.assertEqual(self.started(), ["one"])
        self.release("one")
        wait_for(lambda: self.started() == ["one", "large"])
        time.sleep(0.6)
        self.assertEqual(self.started(), ["one", "large"])
        self.release("large")
        wait_for(lambda: self.started() == ["one", "large", "small"])

    def test_outside_pressure_blocks_extremes_and_lets_one_job_progress_when_moderate(self):
        self.host(cpu=95)
        self.assertIn("cpu pressure", self.refused(75, "--cpus", "1", "--max-wait", "0.5"))
        self.host(stall=40)
        self.assertIn("memory pressure", self.refused(75, "--cpus", "1", "--max-wait", "0"))
        self.host(cpu=65)
        self.hold("one", "--cpus", "1")
        wait_for(lambda: self.started() == ["one"])
        self.assertIn("cpu pressure", self.refused(75, "--cpus", "1", "--max-wait", "0.5"))
        self.assertEqual(self.states(), ["running"])

    def test_memory_is_never_overcommitted(self):
        self.host(available=10 * GB)
        self.assertIn("available memory", self.refused(75, "--memory", "8G", "--max-wait", "0.3"))
        self.hold("one", "--memory", "6G")
        wait_for(lambda: self.started() == ["one"])
        self.assertIn("available memory", self.refused(75, "--memory", "2G", "--max-wait", "0.3"))
        self.host()
        self.assertIn("reserved memory", self.refused(75, "--memory", "3G", "--max-wait", "0.3", AI_SETUP_CI_MEMORY_BUDGET="8G"))

    def test_a_capped_cgroup_limits_the_memory_that_counts_as_free(self):
        self.assertIn("available memory", self.refused(75, "--memory", "3G", "--max-wait", "0", TEST_HEADROOM=str(4 * GB)))
        self.assertEqual(self.ci("run", "--memory", "1G", *self.marker(), TEST_HEADROOM=str(6 * GB)).returncode, 0)

    def test_a_waiter_confined_by_its_own_cgroup_does_not_hold_back_others(self):
        capped = subprocess.Popen(self.argv("run", "--memory", "3G", "--", "true"), env=dict(self.env, TEST_HEADROOM=str(4 * GB)), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: self.states() == ["waiting"])
            time.sleep(0.6)
            self.assertEqual(self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker()).returncode, 0)
            self.assertEqual(self.states(), ["waiting"])
        finally:
            capped.kill()
            capped.wait(timeout=30)

    def test_a_waiter_blocked_only_by_other_reservations_in_its_cgroup_does_not_hold_back_others(self):
        inside = scoped(scope("box", memory=8 * GB))
        self.hold("one", "--memory", "2G", TEST_SCOPES=inside)
        wait_for(lambda: self.started() == ["one"])
        capped = subprocess.Popen(self.argv("run", "--project", "boxed", "--memory", "2G", "--", "true"), env=dict(self.env, TEST_HEADROOM=str(6 * GB), TEST_SCOPES=inside), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: "boxed" in [job["project"] for job in self.jobs()])
            time.sleep(0.6)
            self.assertEqual(self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker()).returncode, 0)
            self.assertEqual([job["project"] for job in self.jobs() if job["state"] == "waiting"], ["boxed"])
        finally:
            capped.kill()
            capped.wait(timeout=30)

    def test_a_waiter_limited_by_its_own_cpu_quota_does_not_hold_back_others(self):
        box = dict(TEST_SCOPES=scoped(scope("box", cpu=1.0)), TEST_CPU_QUOTA="1", AI_SETUP_CI_CPU_BUDGET="1")
        self.hold("one", "--cpus", "1", **box)
        wait_for(lambda: self.started() == ["one"])
        capped = subprocess.Popen(self.argv("run", "--project", "boxed", "--cpus", "1", "--", "true"), env=dict(self.env, **box), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: "boxed" in [job["project"] for job in self.jobs()])
            time.sleep(0.6)
            self.assertEqual(self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker()).returncode, 0)
            self.assertEqual([job["project"] for job in self.jobs() if job["state"] == "waiting"], ["boxed"])
        finally:
            capped.kill()
            capped.wait(timeout=30)

    def test_an_aged_waiter_holds_back_only_contenders_sharing_the_scope_that_blocks_it(self):
        limits = {"cpus": 8, "memory": 64 * GB, "floor": 2 * GB, "cores": 16, "host": {"cpus": 16, "memory": 64 * GB, "floor": 2 * GB}}
        host = {"available": 64 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}

        def ticket(scopes, state="waiting", cpus=1, memory=0, since=1000.0, confined=None, exclusive=False):
            return {"state": state, "project": None, "cpus": cpus, "memory": memory, "exclusive": exclusive, "since": since, "seen": 1000.0, "confined": confined, "scopes": scopes}

        inner, outer, sibling = scope("inner", cpu=4.0), scope("outer", cpu=6.0), scope("sibling", cpu=4.0)
        budget = ci.budgets(4, 1 << 62)[0]
        self.assertEqual(budget, 2)
        for young, age in ((True, 1000.0), (False, 800.0)):
            held = ticket([inner], "running", cpus=1)
            wide = ticket([inner], cpus=2, since=age)
            same = ticket([inner], cpus=1)
            unrelated = ticket([sibling], cpus=1)
            shared_ancestor = ticket([outer], cpus=1)
            for name, contender, passes in (("same scope", same, young), ("unrelated scope", unrelated, True), ("only a shared ancestor that has room", shared_ancestor, True), ("no limited scope at all", ticket([]), True)):
                queue = {"0": held, "1": wide, "2": contender}
                self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "2" if passes else None, (name, young))
        outer_wait = ticket([outer], cpus=5, since=800.0)
        crowd = ticket([inner, outer], "running", cpus=2)
        queue = {"0": crowd, "1": outer_wait, "2": ticket([inner, outer], cpus=1), "3": ticket([sibling], cpus=1), "4": ticket([scope("other-outer", cpu=6.0)], cpus=1)}
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "3")
        del queue["3"]
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "4")

    def test_an_aged_waiter_held_by_scoped_memory_holds_back_only_that_scope(self):
        limits = {"cpus": 8, "memory": 64 * GB, "floor": 2 * GB, "cores": 16, "host": {"cpus": 16, "memory": 64 * GB, "floor": 2 * GB}}
        host = {"available": 64 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}

        def ticket(scopes, state="waiting", memory=0, since=1000.0):
            return {"state": state, "project": None, "cpus": 1, "memory": memory, "exclusive": False, "since": since, "seen": 1000.0, "confined": None, "scopes": scopes}

        box = scope("box", memory=8 * GB)
        queue = {"0": ticket([box], "running", memory=4 * GB), "1": ticket([box], memory=4 * GB, since=800.0), "2": ticket([box], memory=1 * GB), "3": ticket([scope("elsewhere", memory=8 * GB)], memory=4 * GB)}
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "3")
        del queue["3"]
        self.assertIsNone(ci.chosen(queue, limits, host, 1000.0))
        queue["1"]["since"] = 1000.0
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "2")

    def test_global_exhaustion_and_an_exclusive_job_hold_back_everyone_whatever_the_scope(self):
        limits = {"cpus": 4, "memory": 64 * GB, "floor": 2 * GB, "cores": 4, "host": {"cpus": 4, "memory": 64 * GB, "floor": 2 * GB}}
        host = {"available": 64 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}

        def ticket(scopes, state="waiting", cpus=1, since=1000.0, exclusive=False):
            return {"state": state, "project": None, "cpus": cpus, "memory": 0, "exclusive": exclusive, "since": since, "seen": 1000.0, "confined": None, "scopes": scopes}

        busy = {"0": ticket([scope("a")], "running", cpus=3), "1": ticket([scope("b")], cpus=2, since=800.0), "2": ticket([scope("c")], cpus=1)}
        self.assertIsNone(ci.chosen(busy, limits, host, 1000.0))
        busy["0"]["cpus"] = 2
        self.assertEqual(ci.chosen(busy, limits, host, 1000.0), "1")
        waiting = {"0": ticket([], "running"), "1": ticket([], exclusive=True, since=800.0), "2": ticket([scope("x")])}
        self.assertIsNone(ci.chosen(waiting, limits, host, 1000.0))

    def test_a_running_ticket_without_scope_information_counts_against_every_scope(self):
        limits = {"cpus": 8, "memory": 64 * GB, "floor": 2 * GB, "cores": 8, "host": {"cpus": 8, "memory": 64 * GB, "floor": 2 * GB}}
        host = {"available": 64 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}

        def ticket(scopes, state="waiting", cpus=1):
            return {"state": state, "project": None, "cpus": cpus, "memory": 0, "exclusive": False, "since": 1000.0, "seen": 1000.0, "confined": None, "scopes": scopes}

        box = scope("box", cpu=2.0)
        self.assertEqual(ci.budgets(2, 1 << 62)[0], 1)
        legacy_running = {"0": ticket(None, "running"), "1": ticket([box])}
        self.assertIsNone(ci.chosen(legacy_running, limits, host, 1000.0))
        self.assertEqual(ci.blocker(legacy_running["1"], [legacy_running["0"]], limits, host), "cpus")
        unknown_waiter = {"0": ticket([], "running", cpus=3), "1": ticket(None, cpus=6)}
        self.assertEqual(ci.blocker(unknown_waiter["1"], [unknown_waiter["0"]], limits, host), "cpus")
        self.assertIsNone(ci.chosen(unknown_waiter, limits, host, 1000.0))

    def test_tickets_with_unreadable_scope_information_are_refused_and_older_ones_still_read(self):
        directory = self.tmp / "scopes-queue"
        queue = ci.Queue(directory)
        base = {"state": "waiting", "project": None, "job": None, "step": None, "cpus": 1, "memory": 0, "exclusive": False, "since": 1.0, "seen": 1.0, "waiting_for": "turn", "confined": None}
        for index, extra in enumerate(({}, {"scopes": None}, {"scopes": []}, {"scopes": [scope("a", cpu=1.5, memory=1)]})):
            with open(directory / f"{index + 1:012d}-{'0' * 32}.ticket", "w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                handle.write(json.dumps(dict(base, **extra)))
                handle.flush()
                found = queue.tickets()
                self.assertEqual(found[handle.name.split("/")[-1][:-7]]["scopes"], extra.get("scopes"))
        for index, bad in enumerate(("x", [1], [{"id": "a"}], [{"id": 1, "cpu": None, "memory": None}], [{"id": "a", "cpu": -1, "memory": None}], [{"id": "a", "cpu": True, "memory": None}])):
            path = directory / f"{20 + index:012d}-{'0' * 32}.ticket"
            with open(path, "w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                handle.write(json.dumps(dict(base, scopes=bad)))
                handle.flush()
                with self.assertRaises(ci.Refused) as refused:
                    queue.tickets()
                self.assertEqual(refused.exception.status, 70)
            path.unlink()

    def test_the_scope_identity_depends_on_the_cgroup_only_and_never_shows_a_path_or_a_limit(self):
        root = self.tmp / "cg"
        (root / "outer" / "inner").mkdir(parents=True)
        (root / "outer" / "cpu.max").write_text("200000 100000")
        (root / "outer" / "inner" / "memory.max").write_text("1000")
        (root / "outer" / "inner" / "cpu.max").write_text("max 100000")
        membership = self.tmp / "membership"
        membership.write_text("0::/outer/inner\n")
        mounts = self.tmp / "mounts"
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        first = ci.cgroup_scopes(str(root), str(membership), str(mounts))
        self.assertEqual([(entry["cpu"], entry["memory"]) for entry in first], [(None, 1000), (2.0, None)])
        (root / "outer" / "cpu.max").write_text("400000 100000")
        (root / "outer" / "inner" / "memory.max").write_text("2000")
        second = ci.cgroup_scopes(str(root), str(membership), str(mounts))
        self.assertEqual([entry["id"] for entry in first], [entry["id"] for entry in second])
        self.assertEqual(len({entry["id"] for entry in first}), 2)
        for entry in first:
            self.assertRegex(entry["id"], "^[0-9a-f]{16}$")
            self.assertNotIn("outer", json.dumps(entry))
        (root / "outer" / "inner" / "memory.max").write_text("nonsense")
        with self.assertRaises(ci.Refused):
            ci.cgroup_scopes(str(root), str(membership), str(mounts))
        membership.write_text("")
        with self.assertRaises(ci.Refused) as unknown:
            ci.cgroup_scopes(str(root), str(membership), str(mounts))
        self.assertEqual(unknown.exception.status, 70)
        shutil.rmtree(root)
        root.mkdir()
        membership.write_text("0::/\n")
        self.assertEqual(ci.cgroup_scopes(str(root), str(membership), str(mounts)), [])

    def test_an_aged_waiter_holds_back_only_contenders_sharing_a_scope_that_actually_binds_it(self):
        limits = {"cpus": 8, "memory": 64 * GB, "floor": 2 * GB, "cores": 16, "host": {"cpus": 16, "memory": 64 * GB, "floor": 2 * GB}}
        host = {"available": 64 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}
        leaf, other, parent = scope("leaf", memory=8 * GB), scope("other", memory=8 * GB), scope("parent", memory=24 * GB)

        def ticket(scopes, state="waiting", memory=1 * GB, since=1000.0, confined=None, binding=None):
            return {"state": state, "project": None, "cpus": 1, "memory": memory, "exclusive": False, "since": since, "seen": 1000.0, "confined": confined, "scopes": scopes, "binding": binding}

        def outcome(binding, contender_scopes, since=800.0, **fields):
            queue = {"0": ticket([leaf, parent], "running"), "1": ticket([leaf, parent], since=since, confined="reservations", binding=binding), "2": ticket(contender_scopes, **fields)}
            return ci.chosen(queue, limits, host, 1000.0) == "2"

        self.assertFalse(outcome(["leaf"], [leaf, parent]), "same scope keeps its priority")
        self.assertTrue(outcome(["leaf"], [other, parent]), "a sibling sharing only a parent that does not bind passes")
        self.assertTrue(outcome(["leaf"], []), "no limited scope passes")
        self.assertFalse(outcome(["parent"], [other, parent]), "a binding parent protects the waiter from everyone under it")
        self.assertTrue(outcome(["parent"], [other]), "an unrelated scope passes")
        self.assertFalse(outcome(["leaf", "parent"], [other, parent]), "simultaneous limits all bind")
        self.assertFalse(outcome(["leaf", "parent"], [leaf]), "simultaneous limits all bind")
        self.assertTrue(outcome(["leaf", "parent"], [other]), "an unrelated scope passes")
        self.assertTrue(outcome(["leaf"], [leaf, parent], since=1000.0), "a young waiter holds nobody")
        legacy = {"0": ticket([leaf, parent], "running"), "1": ticket([leaf, parent], since=800.0, confined="reservations"), "2": ticket([other, parent])}
        del legacy["1"]["binding"]
        self.assertIsNone(ci.chosen(legacy, limits, host, 1000.0), "a ticket without binding data holds every scope it limits on")

    def test_the_waiting_owner_records_which_scopes_bind_it_and_a_nonbinding_parent_does_not_stall_a_sibling(self):
        parent = scope("parent", memory=24 * GB)
        leaf, other = scope("leaf", memory=8 * GB), scope("other", memory=8 * GB)
        self.hold("one", "--memory", "2G", TEST_SCOPES=scoped(leaf, parent))
        wait_for(lambda: self.started() == ["one"])
        rooms = json.dumps({"leaf": 6 * GB, "parent": 40 * GB})
        capped = subprocess.Popen(self.argv("run", "--project", "boxed", "--memory", "2G", "--", "true"), env=dict(self.env, TEST_SCOPES=scoped(leaf, parent), TEST_ROOMS=rooms, TEST_AGED="0.5"), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: "boxed" in [job["project"] for job in self.jobs()])
            time.sleep(1.5)
            tickets = ci.Queue(self.queue).tickets()
            waiting = [ticket for ticket in tickets.values() if ticket["state"] == "waiting"]
            self.assertEqual([(ticket["confined"], ticket["binding"]) for ticket in waiting], [("reservations", ["leaf"])])
            sibling = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker(), TEST_SCOPES=scoped(other, parent), TEST_ROOMS=json.dumps({"other": 6 * GB, "parent": 40 * GB}), TEST_AGED="0.5")
            self.assertEqual(sibling.returncode, 0, sibling.stderr)
            same = self.ci("run", "--cpus", "1", "--max-wait", "1", *self.marker(), TEST_SCOPES=scoped(leaf, parent), TEST_ROOMS=rooms, TEST_AGED="0.5")
            self.assertEqual(same.returncode, 75, same.stderr)
        finally:
            capped.kill()
            capped.wait(timeout=30)
        control = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker(), TEST_SCOPES=scoped(leaf, parent), TEST_ROOMS=rooms, TEST_AGED="0.5")
        self.assertEqual(control.returncode, 0, "the same job passes once the aged waiter is gone: " + control.stderr)

    def test_a_binding_parent_protects_an_aged_waiter_from_siblings_under_it(self):
        parent = scope("parent", memory=24 * GB)
        leaf, other = scope("leaf", memory=8 * GB), scope("other", memory=8 * GB)
        self.hold("one", "--memory", "2G", TEST_SCOPES=scoped(leaf, parent))
        wait_for(lambda: self.started() == ["one"])
        rooms = json.dumps({"leaf": 40 * GB, "parent": 6 * GB})
        capped = subprocess.Popen(self.argv("run", "--project", "boxed", "--memory", "2G", "--", "true"), env=dict(self.env, TEST_SCOPES=scoped(leaf, parent), TEST_ROOMS=rooms, TEST_AGED="0.5"), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: "boxed" in [job["project"] for job in self.jobs()])
            time.sleep(1.5)
            self.assertEqual([ticket["binding"] for ticket in ci.Queue(self.queue).tickets().values() if ticket["state"] == "waiting"], [["parent"]])
            under = self.ci("run", "--cpus", "1", "--max-wait", "1", *self.marker(), TEST_SCOPES=scoped(other, parent), TEST_ROOMS=json.dumps({"other": 40 * GB, "parent": 6 * GB}), TEST_AGED="0.5")
            self.assertEqual(under.returncode, 75, under.stderr)
            elsewhere = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker(), TEST_SCOPES=scoped(scope("far", memory=8 * GB)), TEST_AGED="0.5")
            self.assertEqual(elsewhere.returncode, 0, elsewhere.stderr)
        finally:
            capped.kill()
            capped.wait(timeout=30)

    def cgroup_tree(self, membership=None, mounted=True):
        root = self.tmp / "cgroup"
        root.mkdir(exist_ok=True)
        mounts = self.tmp / "mountinfo"
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n" if mounted else "1 1 0:1 / /sys rw - sysfs sysfs rw\n")
        path = self.tmp / "membership"
        if membership is not None:
            path.write_text(membership)
        return dict(TEST_CGROUP_ROOT=str(root), TEST_CGROUP_MEMBERSHIP=str(path), TEST_CGROUP_MOUNTS=str(mounts))

    def test_an_unknown_cgroup_membership_fails_closed_while_a_host_without_cgroup_v2_and_the_root_run(self):
        mounts = self.tmp / "m"
        root = self.tmp / "cg"
        root.mkdir()
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        for text in (None, "", "1:name=systemd:/x\n"):
            membership = self.tmp / "ms"
            membership.unlink(missing_ok=True)
            if text is not None:
                membership.write_text(text)
            with self.assertRaises(ci.Refused) as refused:
                ci.cgroup_scopes(str(root), str(membership), str(mounts))
            self.assertEqual(refused.exception.status, 70, text)
        membership.write_text("0::/elsewhere\n")
        mounts.write_text(f"1 1 0:1 /inside {root} rw - cgroup2 cgroup2 rw\n")
        with self.assertRaises(ci.Refused):
            ci.cgroup_scopes(str(root), str(membership), str(mounts))
        mounts.write_text("1 1 0:1 / /sys rw - sysfs sysfs rw\n")
        membership.unlink()
        self.assertIsNone(ci.cgroup_scopes(str(root), str(membership), str(mounts)))
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        membership.write_text("0::/\n")
        self.assertEqual(ci.cgroup_scopes(str(root), str(membership), str(mounts)), [])
        for variant, mounted in (("missing file", True), ("no cgroup v2 here", False)):
            env = self.cgroup_tree(None, mounted)
            result = self.ci("run", "--cpus", "1", *self.marker(), **env)
            self.assertEqual(result.returncode, 70 if mounted else 0, (variant, result.stderr))
            self.assertEqual((self.tmp / "ran").exists(), not mounted, variant)
            (self.tmp / "ran").unlink(missing_ok=True)
        env = self.cgroup_tree("0::/\n")
        self.assertEqual(self.ci("run", "--cpus", "1", *self.marker(), **env).returncode, 0)

    def test_a_membership_that_does_not_name_one_existing_absolute_cgroup_fails_closed_on_a_cgroup_v2_host(self):
        root = self.tmp / "cg"
        (root / "real").mkdir(parents=True)
        (root / "strict ").mkdir()
        mounts = self.tmp / "m"
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        membership = self.tmp / "ms"
        for text in ("0::relative\n", "0::\n", "0::/nothere\n", "0::/real\n0::/real\n", "0::/real\n0::/\n", "0::/../..\n", "0::/../real\n", "0::/real/../real\n", "0::/real\r\n"):
            membership.write_text(text)
            with self.assertRaises(ci.Refused, msg=text) as refused:
                ci.cgroup_scopes(str(root), str(membership), str(mounts))
            self.assertEqual(refused.exception.status, 70, text)
        membership.write_text("0::/real\n")
        self.assertEqual(ci.cgroup_scopes(str(root), str(membership), str(mounts)), [])
        (root / "strict " / "memory.max").write_text("1000\n")
        membership.write_text("0::/strict \n")
        self.assertEqual([found["memory"] for found in ci.cgroup_scopes(str(root), str(membership), str(mounts))], [1000])
        mounts.write_text("1 1 0:1 / /sys rw - sysfs sysfs rw\n")
        membership.write_text("0::relative\n")
        self.assertIsNone(ci.cgroup_scopes(str(root), str(membership), str(mounts)))
        mounts.unlink()
        (root / "cgroup.controllers").write_text("memory cpu\n")
        for text in ("0::relative\n", "0::/real\n"):
            membership.write_text(text)
            with self.assertRaises(ci.Refused, msg=text):
                ci.cgroup_scopes(str(root), str(membership), str(mounts))

    def test_a_live_ticket_with_values_that_cannot_be_used_leaves_stale_tickets_in_place(self):
        directory = self.queue
        directory.mkdir(parents=True, exist_ok=True)
        good = {"state": "running", "project": None, "job": None, "step": None, "cpus": 1, "memory": 0, "exclusive": False, "since": 1.0, "seen": 1.0, "waiting_for": None, "confined": None}
        for field, value in (("memory", "invalid"), ("cpus", -10), ("cpus", True), ("cpus", 0), ("memory", -1), ("state", "other"), ("exclusive", "yes"), ("since", "now"), ("seen", float("inf")), ("project", 3), ("confined", "maybe"), ("state", []), ("confined", {}), ("seen", 10**400), ("since", 10**400), ("job", 3), ("step", []), ("waiting_for", 3), ("scopes", [{"id": "a", "cpu": float("inf"), "memory": None}]), ("scopes", [{"id": "a", "cpu": None, "memory": 1.5}]), ("scopes", [{"id": "a", "cpu": float("nan"), "memory": None}])):
            stale = directory / f"{1:012d}-{'0' * 32}.ticket"
            stale.write_text("not a live ticket")
            with open(directory / f"{2:012d}-{'1' * 32}.ticket", "w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                handle.write(json.dumps(dict(good, **{field: value})))
                handle.flush()
                with self.assertRaises(ci.Refused, msg=(field, value)):
                    ci.Queue(directory).tickets()
                self.assertTrue(stale.exists(), (field, value))
            (directory / f"{2:012d}-{'1' * 32}.ticket").unlink()
            stale.unlink()
        with open(directory / f"{2:012d}-{'1' * 32}.ticket", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.write(json.dumps(good))
            handle.flush()
            stale.write_text("x")
            self.assertEqual(list(ci.Queue(directory).tickets()), [f"{2:012d}-{'1' * 32}"])
            self.assertFalse(stale.exists())

    def test_many_stale_tickets_are_cleaned_with_a_small_descriptor_limit(self):
        directory = self.queue
        directory.mkdir(parents=True, exist_ok=True)
        for number in range(1, 41):
            (directory / f"{number:012d}-{'0' * 32}.ticket").write_text("stale")
        probe = (
            "import importlib.machinery, importlib.util, pathlib, resource, sys\n"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))\n"
            f"loader = importlib.machinery.SourceFileLoader('m', {str(SCRIPT)!r})\n"
            "module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))\n"
            "loader.exec_module(module)\n"
            f"print(len(module.Queue(pathlib.Path({str(directory)!r})).tickets()))\n"
        )
        result = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=60)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "0"), result.stderr)
        self.assertEqual(list(directory.glob("*.ticket")), [])

    def test_a_stale_ticket_replaced_or_revived_between_the_scan_and_the_cleanup_is_kept(self):
        directory = self.queue
        directory.mkdir(parents=True, exist_ok=True)
        queue = ci.Queue(directory)
        for outcome in ("replaced", "revived", "untouched"):
            path = directory / f"{1:012d}-{'0' * 32}.ticket"
            path.write_text("stale")
            info = path.stat()
            identity = (path, info.st_dev, info.st_ino, info.st_ctime_ns)
            time.sleep(0.05)
            holder = None
            if outcome == "replaced":
                path.unlink()
                path.write_text("replacement")
            elif outcome == "revived":
                holder = open(path)
                fcntl.flock(holder, fcntl.LOCK_EX)
            queue.discard(*identity)
            self.assertEqual(path.exists(), outcome != "untouched", outcome)
            if holder:
                holder.close()
            path.unlink(missing_ok=True)
        path.write_text("stale")
        info = path.stat()
        os.utime(path, (info.st_atime, info.st_mtime + 5))
        queue.discard(path, info.st_dev, info.st_ino, info.st_ctime_ns)
        self.assertTrue(path.exists(), "a ticket changed after the scan is kept")

    def test_an_explicit_budget_is_the_budget_inside_a_limited_cgroup_too(self):
        with mock.patch.object(ci, "cgroup_limits", return_value={"cpu": ("limited", 2.0), "memory": ("limited", 16 * GB)}), mock.patch.object(ci, "meminfo", return_value=64 * GB):
            limits = ci.capacity({"AI_SETUP_CI_CPU_BUDGET": "2", "AI_SETUP_CI_MEMORY_BUDGET": "14G"})
        self.assertEqual(ci.scope_blocks({"scopes": [scope("box", cpu=2.0, memory=16 * GB)]}, [], limits), {"box": (2, 14 * GB)})
        self.assertEqual(ci.scope_blocks({"scopes": [scope("box", cpu=1.0, memory=16 * GB)]}, [], limits)["box"][0], 1)
        with mock.patch.object(ci, "cgroup_limits", return_value={"cpu": ("limited", 2.0), "memory": ("limited", 16 * GB)}), mock.patch.object(ci, "meminfo", return_value=64 * GB):
            limits = ci.capacity({})
        self.assertLess(ci.scope_blocks({"scopes": [scope("box", cpu=2.0, memory=16 * GB)]}, [], limits)["box"][1], 14 * GB)

    def test_capacity_records_which_budgets_were_chosen_explicitly(self):
        limits = ci.capacity({"AI_SETUP_CI_CPU_BUDGET": "1"})
        self.assertEqual(limits["overrides"], {"cpus": 1, "memory": None})
        limits = {"cpus": 4, "memory": 14 * GB, "floor": 2 * GB, "cores": 4, "overrides": {"cpus": 4, "memory": 14 * GB}}
        ticket = {"scopes": [scope("box", cpu=4.0, memory=16 * GB)]}
        self.assertEqual(ci.scope_blocks(ticket, [], limits), {"box": (4, 14 * GB)})
        limits = dict(limits, overrides={"cpus": None, "memory": None})
        cpu, memory = ci.scope_blocks(ticket, [], limits)["box"]
        self.assertLess(cpu, 4)
        self.assertLess(memory, 14 * GB)
        limits = dict(limits, overrides={"cpus": 4, "memory": 15 * GB})
        self.assertEqual(ci.scope_blocks(ticket, [], limits)["box"][1], 16 * GB - ci.budgets(1, 16 * GB)[2])

    def test_the_real_readers_find_the_parent_binding_when_the_leaf_has_more_room_than_the_reservations_need(self):
        root = self.tmp / "cgroup"
        for level, limit, used in (("outer", 10 * GB, 4 * GB), ("outer/leaf", 8 * GB, 3 * GB), ("outer/sibling", 8 * GB, 0)):
            (root / level).mkdir(parents=True, exist_ok=True)
            (root / level / "memory.max").write_text(str(limit))
            (root / level / "memory.current").write_text(str(used))
            (root / level / "memory.stat").write_text("anon 1\ninactive_file 0\n")
        mounts = self.tmp / "mounts"
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        membership = self.tmp / "membership"
        membership.write_text("0::/outer/leaf\n")
        rooms = ci.cgroup_rooms(str(root), str(membership), str(mounts))
        found = {entry["id"]: entry for entry in ci.cgroup_scopes(str(root), str(membership), str(mounts))}
        leaf = next(identifier for identifier, entry in found.items() if entry["memory"] == 8 * GB)
        outer = next(identifier for identifier, entry in found.items() if entry["memory"] == 10 * GB)
        self.assertEqual(rooms, {leaf: 5 * GB, outer: 6 * GB})
        self.assertEqual(ci.cgroup_headroom(str(root), str(membership), str(mounts)), 5 * GB)
        sibling = {"scopes": [{"id": outer, "cpu": None, "memory": 10 * GB}], "memory": 3 * GB}
        waiter = {"memory": 3 * GB, "scopes": [{"id": leaf, "cpu": None, "memory": 8 * GB}, {"id": outer, "cpu": None, "memory": 10 * GB}]}
        self.assertEqual(ci.confinement(waiter, [sibling], rooms, 1 * GB), ("reservations", [outer]))
        self.assertEqual(ci.confinement(waiter, [], rooms, 1 * GB), (None, None))

    def test_a_refused_queue_entry_leaves_every_other_entry_untouched(self):
        directory = self.queue
        directory.mkdir(parents=True, exist_ok=True)
        stale = directory / f"{1:012d}-{'0' * 32}.ticket"
        stale.write_text("not a live ticket")
        bad = directory / f"{2:012d}-{'1' * 32}.ticket"
        with open(bad, "w") as handle:
            handle.write("x" * 100000)
        refused = self.ci("run", "--cpus", "1", *self.marker())
        self.assertEqual(refused.returncode, 70, refused.stderr)
        self.assertIn(str(bad), refused.stderr)
        self.assertTrue(stale.exists() and bad.exists())
        self.assertFalse((self.tmp / "ran").exists())
        self.assertEqual(refused.stderr.count("delete that file"), 1)
        bad.unlink()
        self.assertEqual(self.ci("run", "--cpus", "1", *self.marker()).returncode, 0)
        self.assertFalse(stale.exists())

    def test_a_live_ticket_this_version_cannot_read_leaves_stale_tickets_in_place(self):
        directory = self.queue
        directory.mkdir(parents=True, exist_ok=True)
        stale = directory / f"{1:012d}-{'0' * 32}.ticket"
        stale.write_text("not a live ticket")
        with open(directory / f"{2:012d}-{'1' * 32}.ticket", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.write(json.dumps({"state": "waiting"}))
            handle.flush()
            with self.assertRaises(ci.Refused):
                ci.Queue(directory).tickets()
            self.assertTrue(stale.exists())

    def test_an_aged_cpu_quota_waiter_does_not_stall_outside_jobs_and_goes_first_when_its_scope_frees(self):
        box = dict(TEST_SCOPES=scoped(scope("box", cpu=1.0)), TEST_CPU_QUOTA="1", AI_SETUP_CI_CPU_BUDGET="1", TEST_AGED="0.5")
        self.hold("one", "--cpus", "1", **box)
        wait_for(lambda: self.started() == ["one"])
        order = self.tmp / "order"
        capped = subprocess.Popen(self.argv("run", "--project", "boxed", "--cpus", "1", "--", sys.executable, "-c", f"open({str(order)!r}, 'a').write('capped')"), env=dict(self.env, **box), stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: "boxed" in [job["project"] for job in self.jobs()])
            time.sleep(1.5)
            for _ in range(3):
                self.assertEqual(self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker(), TEST_AGED="0.5").returncode, 0)
            self.assertEqual([job["project"] for job in self.jobs() if job["state"] == "waiting"], ["boxed"])
            same = self.ci("run", "--cpus", "1", "--max-wait", "1", *self.marker(), **box)
            self.assertEqual(same.returncode, 75, same.stderr)
            late = subprocess.Popen(self.argv("run", "--project", "late", "--cpus", "1", "--", sys.executable, "-c", f"open({str(order)!r}, 'a').write('late')"), env=dict(self.env, **box), stderr=subprocess.DEVNULL)
            wait_for(lambda: "late" in [job["project"] for job in self.jobs()])
            self.release("one")
            capped.wait(timeout=30)
            late.wait(timeout=30)
            self.assertEqual(order.read_text(), "cappedlate")
        finally:
            capped.kill()
            capped.wait(timeout=30)

    def test_an_entry_that_is_not_a_ticket_file_cannot_hold_the_queue(self):
        self.queue.mkdir()
        os.mkfifo(self.queue / f"{1:012d}-{'0' * 32}.ticket", 0o600)
        began = time.monotonic()
        refusal = self.refused(70, "--cpus", "1", "--max-wait", "0.3")
        self.assertLess(time.monotonic() - began, 10)
        self.assertIn("cannot read", refusal)
        os.mkfifo(self.tmp / "other-lock")
        shutil.rmtree(self.queue)
        self.queue.mkdir()
        os.mkfifo(self.queue / "lock")
        self.refused(70, "--cpus", "1", "--max-wait", "0.3")
        (self.queue / "lock").unlink()
        with open(self.queue / f"{2:012d}-{'0' * 32}.ticket", "wb") as oversized:
            fcntl.flock(oversized, fcntl.LOCK_EX)
            oversized.write(b"x" * 100000)
            oversized.flush()
            self.refused(70, "--cpus", "1", "--max-wait", "0.3")

    def test_an_oversized_queue_file_is_refused_before_any_decision_and_never_deleted(self):
        limit = ci.MAX_TICKET_BYTES
        name = f"{1:012d}-{'0' * 32}.ticket"
        self.queue.mkdir()
        (self.queue / "lock").write_bytes(b"x" * 100000)
        began = time.monotonic()
        refusal = self.refused(70, "--cpus", "1", "--max-wait", "0.3")
        self.assertLess(time.monotonic() - began, 10)
        self.assertIn(str(self.queue / "lock"), refusal)
        self.assertEqual((self.queue / "lock").stat().st_size, 100000)
        (self.queue / "lock").write_bytes(b"")
        (self.queue / name).write_bytes(b"x" * 100000)
        refusal = self.refused(70, "--cpus", "1", "--max-wait", "0.3")
        self.assertIn(name, refusal)
        self.assertTrue((self.queue / name).exists())
        (self.queue / name).write_bytes(b"x" * (limit + 1))
        self.refused(70, "--cpus", "1", "--max-wait", "0.3")
        (self.queue / name).write_bytes(b"x" * limit)
        result = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.queue / name).exists())
        (self.queue / name).write_bytes(b"{")
        result = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker())
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.queue / name).write_bytes(b"x" * 100000)
        (self.queue / name).unlink()
        result = self.ci("run", "--cpus", "1", "--max-wait", "5", *self.marker())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_headroom_is_the_tightest_level_without_reclaimable_cache(self):
        root = self.tmp / "cgroup"
        (root / "outer" / "inner").mkdir(parents=True)
        for level, limit, used, cache in (("outer", "1000", "700", 100), ("outer/inner", "max", "600", 0)):
            (root / level / "memory.max").write_text(limit)
            (root / level / "memory.current").write_text(used)
            (root / level / "memory.stat").write_text(f"anon 1\ninactive_file {cache}\n")
        membership = self.tmp / "membership"
        membership.write_text("0::/outer/inner\n")
        mounts = self.tmp / "mounts"
        mounts.write_text(f"1 1 0:1 / {root} rw - cgroup2 cgroup2 rw\n")
        self.assertEqual(ci.cgroup_headroom(str(root), str(membership), str(mounts)), 400)
        (root / "outer" / "memory.max").write_text("max")
        self.assertIsNone(ci.cgroup_headroom(str(root), str(membership), str(mounts)))

    def test_a_head_that_cannot_fit_an_idle_host_does_not_block_others_and_old_waiters_lead(self):
        limits = {"cpus": 4, "memory": 32 * GB, "floor": 2 * GB, "cores": 8}
        host = {"available": 8 * GB, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}

        def ticket(state="waiting", project=None, cpus=1, memory=0, since=1000.0):
            return {"state": state, "project": project, "cpus": cpus, "memory": memory, "exclusive": False, "since": since, "seen": 1000.0, "confined": None}

        queue = {"1": ticket(memory=16 * GB), "2": ticket()}
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "2")
        queue["0"] = ticket("running")
        self.assertIsNone(ci.chosen(queue, limits, host, 1000.0))
        queue = {"0": ticket("running", "a"), "1": ticket(project="a", since=800.0), "2": ticket(project="b")}
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "1")
        queue["1"]["since"] = 999.0
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "2")
        queue["2"]["seen"] = 980.0
        self.assertEqual(ci.chosen(queue, limits, host, 1000.0), "1")

    def test_load_stands_in_where_pressure_is_not_reported(self):
        (self.sensors / "pressure" / "cpu").unlink()
        (self.sensors / "loadavg").write_text("40.0 1.0 1.0 1/1 1\n")
        self.assertIn("cpu pressure", self.refused(75, "--cpus", "1", "--max-wait", "0"))
        (self.sensors / "loadavg").write_text("4.0 1.0 1.0 1/1 1\n")
        self.assertEqual(self.ci("run", "--cpus", "1", *self.marker()).returncode, 0)

    def test_pressure_switched_off_in_the_kernel_is_not_a_scheduler_failure(self):
        for number, expected in ((errno.EOPNOTSUPP, None), (errno.ENOENT, None), (errno.EIO, OSError)):
            with mock.patch.object(pathlib.Path, "read_text", side_effect=OSError(number, "no")):
                if expected:
                    self.assertRaises(expected, ci.pressure, "cpu", "some")
                else:
                    self.assertIsNone(ci.pressure("cpu", "some"))

    def test_a_broken_scheduler_starts_nothing(self):
        blocked = self.tmp / "file"
        blocked.write_text("")
        self.assertIn("scheduler failed", self.refused(70, "--cpus", "1", AI_SETUP_CI_QUEUE_DIR=str(blocked)))
        (self.sensors / "meminfo").write_text("nothing\n")
        self.refused(70, "--cpus", "1")
        self.host()
        self.hold("one", "--cpus", "1")
        wait_for(lambda: self.started() == ["one"])
        next(self.queue.glob("*.ticket")).write_text("{}")
        self.refused(70, "--cpus", "1")


class LifecycleTests(Case):
    def test_max_wait_exits_75_without_starting_and_leaves_no_ticket(self):
        self.hold("one", "--cpus", "2")
        wait_for(lambda: self.started() == ["one"])
        began = time.monotonic()
        self.refused(75, "--cpus", "1", "--max-wait", "1")
        self.assertGreaterEqual(time.monotonic() - began, 1)
        self.assertEqual(len(list(self.queue.glob("*.ticket"))), 1)

    def test_a_stuck_queue_lock_does_not_outlast_max_wait(self):
        self.hold("one", "--cpus", "2")
        wait_for(lambda: self.started() == ["one"])
        waiting = subprocess.Popen(self.argv("run", "--cpus", "1", "--max-wait", "1.5", *self.marker()), env=self.env, stderr=subprocess.DEVNULL)
        wait_for(lambda: self.states() == ["running", "waiting"])
        with open(self.queue / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(waiting.wait(timeout=5), 75)
        self.assertFalse((self.tmp / "ran").exists())
        self.assertEqual(self.states(), ["running"])

    def test_a_lock_that_opens_after_max_wait_starts_nothing(self):
        self.queue.mkdir()
        with open(self.queue / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            waiting = subprocess.Popen(self.argv("run", "--cpus", "1", "--max-wait", "0.3", *self.marker()), env=self.env, stderr=subprocess.DEVNULL)
            time.sleep(1.2)
        self.assertEqual(waiting.wait(timeout=20), 75)
        self.assertFalse((self.tmp / "ran").exists())

    def test_work_that_clears_its_environment_keeps_the_reservation(self):
        inner = f"echo $$ >{self.tmp / 'stripped.pid'}; trap '' TERM; exec sleep 60"
        outer = f"import os, subprocess; subprocess.Popen(['/bin/sh', '-c', {inner!r}], env={{'PATH': os.environ['PATH']}}, start_new_session=True).wait()"
        wrapper = subprocess.Popen(self.argv("run", "--exclusive", "--", sys.executable, "-c", outer), env=self.env)
        marker = self.tmp / "stripped.pid"
        wait_for(lambda: marker.exists() and marker.read_text().strip())
        wrapper.kill()
        wrapper.wait(timeout=30)
        wait_for(lambda: self.states() == ["orphaned"])
        time.sleep(1.5)
        self.refused(75, "--cpus", "1", "--max-wait", "0.5")
        os.kill(int(marker.read_text()), signal.SIGKILL)
        wait_for(lambda: self.jobs() == [])

    def test_nothing_starts_when_the_work_cannot_be_supervised(self):
        refusal = self.refused(70, "--exclusive", TEST_NO_SUPERVISION="1")
        self.assertIn("the scheduler failed", refusal)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.ci("run", *self.marker(), TEST_NO_SUPERVISION="1").returncode, 0)

    def test_nothing_starts_when_the_reservation_holder_cannot_be_set_up(self):
        refusal = self.refused(70, "--exclusive", TEST_NO_KEEPER="1")
        self.assertIn("the scheduler failed", refusal)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.ci("run", *self.marker(), TEST_NO_KEEPER="1").returncode, 0)

    def test_a_stale_enclosing_reservation_does_not_restart_the_max_wait_clock(self):
        self.hold("one", "--exclusive")
        wait_for(lambda: self.started() == ["one"])

        def opened(process):
            for entry in pathlib.Path(f"/proc/{process.pid}/fd").iterdir():
                with contextlib.suppress(OSError):
                    if os.readlink(entry) == str(self.queue / "lock"):
                        return True
            return False

        stale = dict(self.env, AI_SETUP_CI_SLOT=f"{9:012d}-{'0' * 32}")
        with open(self.queue / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            waiting = subprocess.Popen(self.argv("run", "--cpus", "1", "--max-wait", "2", *self.marker()), env=stale, stderr=subprocess.DEVNULL)
            wait_for(lambda: opened(waiting))
            began = time.monotonic()
            time.sleep(1.4)
        time.sleep(max(0.0, began + 2.7 - time.monotonic()))
        self.release("one")
        self.assertEqual(waiting.wait(timeout=20), 75)
        self.assertFalse((self.tmp / "ran").exists())

    def test_a_run_that_had_to_wait_is_not_started_past_max_wait(self):
        queue = ci.Queue(self.queue)
        clock = [100.0]
        with open(self.queue / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)

            def later(seconds):
                clock[0] += 0.25
                fcntl.flock(lock, fcntl.LOCK_UN)

            limits = {"cpus": 4, "memory": 8 * GB, "floor": GB, "cores": 8}
            idle = {"available": 32 * GB, "headroom": None, "rooms": {}, "cpu_pressure": 0.0, "load": None, "memory_stall": 0.0}
            wanted = {"cpus": 1, "memory": 0, "exclusive": False}
            labels = {"project": None, "job": None, "step": None}
            with mock.patch.object(ci.time, "monotonic", lambda: clock[0]), mock.patch.object(ci.time, "sleep", later), mock.patch.object(ci, "host_state", lambda cores: idle):
                with self.assertRaises(ci.Refused) as refused:
                    ci.wait_for_slot(queue, wanted, limits, labels, ci.Deadline(0.2), [])
        self.assertEqual(refused.exception.status, 75)
        self.assertEqual(list(self.queue.glob("*.ticket")), [])
        os.close(queue.mutex)

    def test_a_scheduled_command_keeps_its_figures_and_signal_delivery(self):
        work = "import time; data = bytearray(80 * 1024 * 1024); end = time.process_time() + 0.5\nwhile time.process_time() < end: pass"
        self.assertEqual(self.ci("run", "--cpus", "1", "--job", "busy", "--", sys.executable, "-c", work).returncode, 0)
        record = self.records()[0]
        self.assertGreater(record["cpu_user_seconds"] + record["cpu_system_seconds"], 0.4)
        self.assertGreater(record["max_process_rss_bytes"], 80 * 1024 * 1024)
        self.assertLess(record["tree_rss_peak_bytes"], record["max_process_rss_bytes"] + 8 * 1024 * 1024)
        self.assertEqual(record["processes_left_running"], 0)
        seen = self.tmp / "seen"
        ready = self.tmp / "ready"
        trap = f"trap 'echo x >>{seen}; exit 3' INT TERM; : >{ready}; while :; do sleep 0.05; done"
        for signum, group in ((signal.SIGTERM, False), (signal.SIGINT, True)):
            seen.unlink(missing_ok=True)
            ready.unlink(missing_ok=True)
            process = subprocess.Popen(self.argv("run", "--cpus", "1", "--", "sh", "-c", trap), env=self.env, start_new_session=True)
            wait_for(ready.exists)
            if group:
                os.killpg(process.pid, signum)
            else:
                process.send_signal(signum)
            self.assertEqual(process.wait(timeout=30), 3)
            self.assertEqual(seen.read_text().split(), ["x"])

    def test_cancelling_a_waiting_job_starts_nothing(self):
        self.hold("one", "--cpus", "2")
        wait_for(lambda: self.started() == ["one"])
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            waiting = self.hold(f"cancelled{signum}", "--cpus", "1")
            wait_for(lambda: self.states() == ["running", "waiting"])
            waiting.send_signal(signum)
            self.assertEqual(waiting.wait(timeout=30), -signum)
            self.assertEqual((self.states(), self.started()), (["running"], ["one"]))

    def test_cancelling_or_killing_a_job_frees_its_reservation(self):
        for number, signum in enumerate((signal.SIGINT, signal.SIGTERM, signal.SIGKILL)):
            holder = self.hold(f"held{number}", "--cpus", "2")
            wait_for(lambda: f"held{number}" in self.started())
            queued = self.hold(f"next{number}", "--cpus", "2")
            wait_for(lambda: len(self.jobs()) == 2)
            holder.send_signal(signum)
            wait_for(lambda: f"next{number}" in self.started())
            self.release(f"next{number}")
            self.assertEqual(queued.wait(timeout=30), 0)
        waiting = self.hold("last", "--cpus", "2")
        wait_for(lambda: "last" in self.started())
        killed = self.hold("dead", "--cpus", "2")
        wait_for(lambda: len(self.jobs()) == 2)
        killed.send_signal(signal.SIGKILL)
        killed.wait(timeout=30)
        self.assertEqual(self.states(), ["running"])
        self.release("last")
        self.assertEqual(waiting.wait(timeout=30), 0)

    def test_the_reservation_outlives_a_killed_wrapper_while_its_work_runs(self):
        command = self.argv("run", "--cpus", "2", "--", sys.executable, str(self.tmp / "survivor.py"), str(self.tmp), "child")
        wrapper = subprocess.Popen(command, env=self.env)
        pids = [self.tmp / "child.pid", self.tmp / "grandchild.pid"]
        wait_for(lambda: all(path.exists() and path.read_text() for path in pids))
        child, grandchild = (int(path.read_text()) for path in pids)
        wrapper.kill()
        wrapper.wait(timeout=30)
        wait_for(lambda: self.states() == ["orphaned"])
        self.refused(75, "--cpus", "1", "--max-wait", "1.5")
        os.kill(child, signal.SIGKILL)
        time.sleep(1.5)
        self.assertTrue(alive(grandchild))
        self.assertEqual(self.states(), ["orphaned"])
        os.kill(grandchild, signal.SIGKILL)
        wait_for(lambda: self.jobs() == [])

    def test_background_processes_left_by_a_finished_command_do_not_keep_the_reservation(self):
        leave = f"import subprocess, sys; p = subprocess.Popen(['sleep', '30'], stdin=-3, stdout=-3, stderr=-3); open({str(self.tmp / 'daemon.pid')!r}, 'w').write(str(p.pid))"
        self.assertEqual(self.ci("run", "--cpus", "2", "--", sys.executable, "-c", leave).returncode, 0)
        self.assertTrue(alive(int((self.tmp / "daemon.pid").read_text())))
        self.assertEqual(self.jobs(), [])

    def test_nested_runs_use_the_enclosing_reservation(self):
        inner = self.argv("run", "--cpus", "2", "--max-wait", "0", "--job", "inner", "--", "true")
        result = self.ci("run", "--cpus", "2", "--job", "outer", "--", *inner)
        self.assertEqual(result.returncode, 0, result.stderr)
        larger = self.argv("run", "--memory", "1G", *self.marker())
        result = self.ci("run", "--cpus", "2", "--", *larger)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("larger than the enclosing one", result.stderr)
        self.assertFalse((self.tmp / "ran").exists())
        stale = self.ci("run", "--cpus", "1", "--", "true", AI_SETUP_CI_SLOT=f"{1:012d}-{'0' * 32}")
        self.assertEqual((stale.returncode, self.jobs()), (0, []))

    def test_status_streams_directory_and_environment_are_the_commands(self):
        probe = "import json,os,sys; print(json.dumps([os.getcwd(), sys.stdin.read(), dict(os.environ)])); sys.exit(7)"
        outputs = []
        for options in ((), ("--cpus", "1")):
            result = subprocess.run(self.argv("run", *options, "--", sys.executable, "-c", probe), env=self.env, cwd=self.tmp, input="typed", capture_output=True, text=True, timeout=60)
            self.assertEqual((result.returncode, result.stderr), (7, ""))
            directory, text, environment = json.loads(result.stdout)
            outputs.append((directory, text, {k: v for k, v in environment.items() if not k.startswith("AI_SETUP_CI_")}))
        self.assertEqual(outputs[0], outputs[1])
        killed = self.ci("run", "--cpus", "1", "--", "sh", "-c", "kill -TERM $$")
        self.assertEqual(killed.returncode, -signal.SIGTERM)
        missing = self.ci("run", "--cpus", "1", "--", str(self.tmp / "absent"))
        self.assertEqual((missing.returncode, self.jobs()), (127, []))


if __name__ == "__main__":
    unittest.main()
