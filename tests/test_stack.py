import fcntl
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "ai-setup-stack.py"


def load_module(environment):
    saved = {key: os.environ.get(key) for key in environment}
    os.environ.update(environment)
    try:
        spec = importlib.util.spec_from_file_location(f"ai_setup_stack_{uuid.uuid4().hex}", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def systemd_user_available():
    if not shutil.which("systemd-run"):
        return False
    return subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True).returncode == 0


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def port_open(port):
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class Sandbox:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai-setup-stack-test-"))
        self.prefix = f"ai-setup-stack-test-{uuid.uuid4().hex[:8]}-"
        self.environment = {
            **os.environ,
            "XDG_STATE_HOME": str(self.root / "state"),
            "AI_SETUP_PROJECTS_DIR": str(self.root / "projects"),
            "AI_SETUP_STACK_UNIT_PREFIX": self.prefix,
        }
        for variable in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "T3CODE_THREAD_ID", "CLAUDE_PID"):
            self.environment.pop(variable, None)
        (self.root / "projects" / "projects").mkdir(parents=True)
        (self.root / "projects" / "services").mkdir(parents=True)
        self.holders = []

    def manifest(self, kind, name, port, uses=(), idle_stop="0", extra=""):
        uses_list = ", ".join(f'"{item}"' for item in uses)
        body = textwrap.dedent(
            f"""\
            name = "{name}"
            path = "{self.root}"

            [stack]
            up = "{sys.executable} -m http.server {port} --bind 127.0.0.1"
            ready = "http://127.0.0.1:{port}/"
            ports = [{port}]
            uses = [{uses_list}]
            idle_stop = "{idle_stop}"
            ready_timeout = 20
            """
        )
        folder = "projects" if kind == "project" else "services"
        (self.root / "projects" / folder / f"{name}.toml").write_text(body + extra)

    def run(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if check and result.returncode != 0:
            raise AssertionError(f"stack {' '.join(args)} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
        return result

    def live_holder(self):
        process = subprocess.Popen(["sleep", "600"])
        self.holders.append(process)
        return process

    def active(self, name):
        unit = f"{self.prefix}{name}.service"
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0

    def state(self):
        return json.loads((self.root / "state" / "ai-setup" / "stacks" / "state.json").read_text())

    def leases(self, name):
        return set(self.state()["stacks"].get(name, {}).get("leases", {}))

    def cleanup(self):
        for process in self.holders:
            process.kill()
            process.wait()
        units = subprocess.run(
            ["systemctl", "--user", "list-units", "--all", "--plain", "--no-legend", f"{self.prefix}*"],
            capture_output=True,
            text=True,
        ).stdout.split()
        for unit in units:
            if unit.startswith(self.prefix):
                subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True)
                subprocess.run(["systemctl", "--user", "reset-failed", unit], capture_output=True)
        shutil.rmtree(self.root, ignore_errors=True)


class PureLogicTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ai-setup-stack-unit-"))
        (self.root / "projects" / "projects").mkdir(parents=True)
        (self.root / "projects" / "services").mkdir(parents=True)
        self.module = load_module({
            "XDG_STATE_HOME": str(self.root / "state"),
            "AI_SETUP_PROJECTS_DIR": str(self.root / "projects"),
        })

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, folder, name, body):
        (self.root / "projects" / folder / f"{name}.toml").write_text(textwrap.dedent(body))

    def test_durations(self):
        parse = self.module.parse_duration
        self.assertEqual(parse("90s"), 90)
        self.assertEqual(parse("30m"), 1800)
        self.assertEqual(parse("2h"), 7200)
        self.assertEqual(parse("0"), 0)
        self.assertIsNone(parse("never"))
        with self.assertRaises(self.module.StackError):
            parse("soon")

    def test_service_keys_at_top_level_and_project_without_stack_is_skipped(self):
        self.write("services", "db", 'name = "db"\nup = "true"\nports = [1]\n')
        self.write("projects", "plain", 'name = "plain"\npath = "/nonexistent"\n')
        stacks = self.module.load_stacks()
        self.assertEqual(set(stacks), {"db"})
        self.assertEqual(stacks["db"].ports, [1])
        self.assertEqual(stacks["db"].idle_stop, 7200)

    def test_dependency_order_and_cycle(self):
        self.write("projects", "app", 'name = "app"\n[stack]\nup = "true"\nuses = ["cache", "db"]\n')
        self.write("services", "cache", 'name = "cache"\nup = "true"\nuses = ["db"]\n')
        self.write("services", "db", 'name = "db"\nup = "true"\n')
        stacks = self.module.load_stacks()
        self.assertEqual(self.module.dependency_order(stacks, "app"), ["db", "cache", "app"])
        self.write("services", "db", 'name = "db"\nup = "true"\nuses = ["app"]\n')
        with self.assertRaises(self.module.StackError):
            self.module.dependency_order(self.module.load_stacks(), "app")

    def test_name_in_both_folders_is_rejected(self):
        self.write("projects", "dup", 'name = "dup"\n[stack]\nup = "true"\n')
        self.write("services", "dup", 'name = "dup"\nup = "true"\n')
        with self.assertRaises(self.module.StackError):
            self.module.load_stacks()

    def test_transitive_lease_survives_releasing_the_direct_one(self):
        state = {"stacks": {}}
        module = self.module
        module.add_lease(state, "db", "s1", "direct", None)
        module.add_lease(state, "db", "s1", "via:app", None)
        module.drop_reason(state, "db", "s1", "via:app")
        self.assertIn("s1", state["stacks"]["db"]["leases"])
        module.drop_reason(state, "db", "s1", "direct")
        self.assertNotIn("s1", state["stacks"]["db"]["leases"])

    def test_lease_liveness(self):
        alive = self.module.holder_alive
        self.assertTrue(alive({"pid": os.getpid(), "pid_start": self.module.process_start_time(os.getpid())}))
        self.assertFalse(alive({"pid": os.getpid(), "pid_start": -1}))
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.assertFalse(alive({"pid": dead.pid, "pid_start": None}))
        self.assertTrue(alive({"pid": None, "heartbeat": time.time()}))
        self.assertFalse(alive({"pid": None, "heartbeat": time.time() - 16 * 60}))

    def test_holder_without_agent_process_gets_a_heartbeat_lease(self):
        module = self.module
        module.AGENT_PROCESS_NAMES = set()
        saved = os.environ.pop("CLAUDE_PID", None)
        try:
            self.assertIsNone(module.holder_pid())
            os.environ["CLAUDE_PID"] = str(os.getpid())
            self.assertEqual(module.holder_pid(), os.getpid())
        finally:
            os.environ.pop("CLAUDE_PID", None)
            if saved is not None:
                os.environ["CLAUDE_PID"] = saved

    def test_reaper_pins_the_start_time_of_a_live_holder_recorded_without_it(self):
        module = self.module
        if not module.in_host_pid_namespace():
            self.skipTest("needs the host pid namespace")
        state = {"stacks": {}}
        module.add_lease(state, "db", "s1", "direct", None)
        lease = state["stacks"]["db"]["leases"]["s1"]
        lease["pid"] = os.getpid()
        lease["pid_start"] = None
        self.assertEqual(module.reap_leases(state), [])
        self.assertEqual(lease["pid_start"], module.process_start_time(os.getpid()))

    def test_concurrent_state_writes_lose_nothing(self):
        module = self.module

        def add(index):
            with module.state_transaction() as state:
                module.add_lease(state, "db", f"holder-{index}", "direct", None)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(add, range(40)))
        self.assertEqual(len(module.read_state()["stacks"]["db"]["leases"]), 40)


@unittest.skipUnless(systemd_user_available(), "needs a systemd --user manager (run outside the sandbox)")
class SystemdStackTest(unittest.TestCase):
    def setUp(self):
        self.sandbox = Sandbox()
        self.addCleanup(self.sandbox.cleanup)

    def test_stack_survives_the_starting_process_and_its_dead_lease_is_reaped(self):
        box = self.sandbox
        port = free_port()
        box.manifest("project", "app", port, idle_stop="1h")
        starter = subprocess.run(
            ["sh", "-c", f'exec {sys.executable} {SCRIPT} use app --holder starter --pid $$'],
            env=box.environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(starter.returncode, 0, starter.stderr)
        time.sleep(1)
        self.assertTrue(box.active("app"))
        self.assertTrue(port_open(port))
        self.assertIn("app", box.run("ls").stdout)
        self.assertEqual(box.leases("app"), {"starter"})
        box.run("reap")
        self.assertEqual(box.leases("app"), set())
        self.assertTrue(box.active("app"), "idle_stop 1h must keep it running")

    def test_two_holders_then_both_done_then_reaper_stops(self):
        box = self.sandbox
        port = free_port()
        box.manifest("project", "app", port)
        box.run("use", "app", "--holder", "a", "--pid", str(box.live_holder().pid))
        box.run("use", "app", "--holder", "b", "--pid", str(box.live_holder().pid))
        box.run("done", "app", "--holder", "a")
        box.run("reap")
        self.assertTrue(box.active("app"))
        self.assertEqual(box.leases("app"), {"b"})
        box.run("done", "app", "--holder", "b")
        self.assertTrue(box.active("app"), "done must never stop anything")
        box.run("reap")
        self.assertFalse(box.active("app"))
        self.assertFalse(port_open(port))

    def test_dead_holder_pid_is_reaped_and_stack_stopped(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        holder = box.live_holder()
        box.run("use", "app", "--holder", "gone", "--pid", str(holder.pid))
        box.run("reap")
        self.assertTrue(box.active("app"))
        holder.kill()
        holder.wait()
        output = box.run("reap").stdout
        self.assertIn("dropped stale lease app:gone", output)
        self.assertFalse(box.active("app"))

    def test_shared_service_kept_while_another_project_uses_it(self):
        box = self.sandbox
        service_port = free_port()
        box.manifest("service", "svc", service_port)
        box.manifest("project", "one", free_port(), uses=["svc"])
        box.manifest("project", "two", free_port(), uses=["svc"])
        box.run("use", "one", "--holder", "a", "--pid", str(box.live_holder().pid))
        box.run("use", "two", "--holder", "b", "--pid", str(box.live_holder().pid))
        self.assertEqual(box.leases("svc"), {"a", "b"})
        box.run("done", "one", "--holder", "a")
        box.run("reap")
        self.assertFalse(box.active("one"))
        self.assertTrue(box.active("svc"))
        self.assertTrue(box.active("two"))
        self.assertEqual(box.leases("svc"), {"b"})
        box.run("done", "two", "--holder", "b")
        box.run("reap")
        self.assertFalse(box.active("two"))
        self.assertFalse(box.active("svc"))
        self.assertFalse(port_open(service_port))

    def test_service_with_no_leases_kept_while_a_dependent_stack_runs(self):
        box = self.sandbox
        box.manifest("service", "svc", free_port())
        box.manifest("project", "app", free_port(), uses=["svc"], idle_stop="never")
        box.run("up", "app")
        box.run("reap")
        self.assertTrue(box.active("app"))
        self.assertTrue(box.active("svc"))
        refused = box.run("down", "svc", "--holder", "me", check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("used by running app", refused.stderr)

    def test_down_refused_while_others_hold_it(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        box.run("use", "app", "--holder", "other-session", "--pid", str(box.live_holder().pid))
        refused = box.run("down", "app", "--holder", "me", check=False)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("held by other-session", refused.stderr)
        self.assertTrue(box.active("app"))
        box.run("down", "app", "--holder", "me", "--force")
        self.assertFalse(box.active("app"))
        self.assertEqual(box.leases("app"), set())

    def test_down_by_the_only_holder_stops_it(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        box.run("use", "app", "--holder", "me", "--pid", str(box.live_holder().pid))
        box.run("down", "app", "--holder", "me")
        self.assertFalse(box.active("app"))

    def test_port_conflict_refuses_to_start(self):
        box = self.sandbox
        port = free_port()
        box.manifest("project", "app", port)
        with socket.socket() as squatter:
            squatter.bind(("127.0.0.1", port))
            squatter.listen()
            result = box.run("use", "app", "--holder", "me", "--pid", str(box.live_holder().pid), check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"port {port}", result.stderr)
        self.assertIn("outside ai-setup stack", result.stderr)
        self.assertFalse(box.active("app"))
        self.assertEqual(box.leases("app"), set())

    def test_concurrent_use_starts_once_and_keeps_every_lease(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        pids = [box.live_holder().pid for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda index: box.run("use", "app", "--holder", f"h{index}", "--pid", str(pids[index])), range(4)))
        starts = sum(result.stdout.count("starting app") for result in results)
        self.assertEqual(starts, 1)
        self.assertEqual(box.leases("app"), {"h0", "h1", "h2", "h3"})
        self.assertTrue(box.active("app"))

    def test_failed_up_releases_the_lease(self):
        box = self.sandbox
        port = free_port()
        box.manifest("project", "app", port)
        manifest = box.root / "projects" / "projects" / "app.toml"
        manifest.write_text(manifest.read_text().replace(f"{sys.executable} -m http.server {port} --bind 127.0.0.1", "exit 3"))
        result = box.run("use", "app", "--holder", "me", "--pid", str(box.live_holder().pid), check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("exited while starting", result.stderr)
        self.assertEqual(box.leases("app"), set())

    def test_failed_use_keeps_the_lease_the_holder_already_had(self):
        box = self.sandbox
        box.manifest("service", "svc", free_port())
        box.manifest("project", "app", free_port(), uses=["svc"])
        pid = str(box.live_holder().pid)
        box.run("use", "app", "--holder", "me", "--pid", pid)
        subprocess.run(["systemctl", "--user", "stop", f"{box.prefix}app.service"], check=True)
        manifest = box.root / "projects" / "projects" / "app.toml"
        manifest.write_text(manifest.read_text().replace(f"{sys.executable} -m http.server", "exit 3 #"))
        result = box.run("use", "app", "--holder", "me", "--pid", pid, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(box.leases("app"), {"me"})
        self.assertEqual(box.state()["stacks"]["svc"]["leases"]["me"]["reasons"], ["via:app"])
        box.manifest("project", "late", free_port(), uses=["svc"])
        manifest = box.root / "projects" / "projects" / "late.toml"
        manifest.write_text(manifest.read_text().replace(f"{sys.executable} -m http.server", "exit 3 #"))
        box.run("use", "late", "--holder", "me", "--pid", pid, check=False)
        self.assertEqual(box.state()["stacks"]["svc"]["leases"]["me"]["reasons"], ["via:app"])
        self.assertEqual(box.leases("late"), set())

    def test_use_and_done_from_two_shells_of_one_agent_share_a_holder(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        fake_agent = box.root / "claude"
        shutil.copy(shutil.which("bash"), fake_agent)
        script = 'bash -c "$1 $2 use app; true"; cat "$3" > "$4"; bash -c "$1 $2 done app; true"; echo "$$"'
        snapshot = box.root / "after-use.json"
        state_file = box.root / "state" / "ai-setup" / "stacks" / "state.json"
        result = subprocess.run(
            [str(fake_agent), "-c", script, "agent", sys.executable, str(SCRIPT), str(state_file), str(snapshot)],
            env=box.environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        agent_pid = int(result.stdout.strip().splitlines()[-1])
        leases = json.loads(snapshot.read_text())["stacks"]["app"]["leases"]
        self.assertEqual(set(leases), {f"pid-{agent_pid}"})
        self.assertEqual(leases[f"pid-{agent_pid}"]["pid"], agent_pid)
        self.assertIn(f"released app for pid-{agent_pid}", result.stdout)
        self.assertEqual(box.leases("app"), set())

    def test_command_ready_and_down_command_run_in_the_stack_dir(self):
        box = self.sandbox
        port = free_port()
        box.manifest("project", "app", port)
        manifest = box.root / "projects" / "projects" / "app.toml"
        probe = f"{sys.executable} -c 'import socket; socket.create_connection((\\\"127.0.0.1\\\", {port}), 1)' && touch probed"
        body = manifest.read_text().replace(f'ready = "http://127.0.0.1:{port}/"', f'ready = "{probe}"')
        manifest.write_text(body.replace("[stack]", '[stack]\ndown = "touch went-down"'))
        box.run("up", "app")
        self.assertTrue((box.root / "probed").exists())
        box.run("down", "app", "--holder", "me")
        self.assertTrue((box.root / "went-down").exists())
        self.assertFalse(box.active("app"))

    def test_up_that_exits_without_ready_is_reported(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        manifest = box.root / "projects" / "projects" / "app.toml"
        body = "\n".join(line for line in manifest.read_text().splitlines() if not line.startswith(("ready =", "up =")))
        manifest.write_text(body.replace("[stack]", '[stack]\nup = "true"'))
        result = box.run("up", "app", check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("set ready", result.stderr)

    def test_ls_refreshes_the_heartbeat_of_a_lease_without_a_process(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        used = box.run("use", "app", "--holder", "agent", "--pid", "0").stdout
        self.assertIn("ai-setup stack done app --holder agent", used)
        self.assertIn("no process to watch", used)
        state_file = box.root / "state" / "ai-setup" / "stacks" / "state.json"
        state = box.state()
        state["stacks"]["app"]["leases"]["agent"]["heartbeat"] = time.time() - 14 * 60
        state_file.write_text(json.dumps(state))
        box.environment["CLAUDE_CODE_SESSION_ID"] = "agent"
        box.run("ls")
        self.assertGreater(box.state()["stacks"]["app"]["leases"]["agent"]["heartbeat"], time.time() - 60)
        box.run("reap")
        self.assertEqual(box.leases("app"), {"agent"})

    def test_down_waiting_on_a_start_rechecks_holders(self):
        box = self.sandbox
        box.manifest("project", "app", free_port())
        box.run("up", "app")
        lock_path = box.root / "state" / "ai-setup" / "stacks" / "up-app.lock"
        with open(lock_path, "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            down = subprocess.Popen(
                [sys.executable, str(SCRIPT), "down", "app", "--holder", "me"],
                env=box.environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            time.sleep(1.5)
            late = subprocess.Popen(
                [sys.executable, str(SCRIPT), "use", "app", "--holder", "late", "--pid", str(box.live_holder().pid)],
                env=box.environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 20
            while "late" not in box.leases("app") and time.monotonic() < deadline:
                time.sleep(0.1)
            time.sleep(1)
            fcntl.flock(handle, fcntl.LOCK_UN)
        stdout, stderr = down.communicate(timeout=60)
        late.wait(timeout=60)
        self.assertIn("waiting for app", stdout)
        self.assertEqual(down.returncode, 1, stdout + stderr)
        self.assertIn("held by late", stderr)
        self.assertTrue(box.active("app"))


if __name__ == "__main__":
    unittest.main()
