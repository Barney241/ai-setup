import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LEGACY = {"command": "ai-setup", "args": ["hub-mcp"]}
CUSTOM = {"command": "my-hub-wrapper", "args": ["serve"]}

FAKE_CLAUDE = """#!/usr/bin/env bash
printf 'claude %s\\n' "$*" >> "$FAKE_LOG"
if [ "$1 $2" = "mcp remove" ]; then
  file="${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json"
  jq --arg name "${@: -1}" 'del(.mcpServers[$name])' "$file" > "$file.new" && mv "$file.new" "$file"
fi
exit 0
"""
FAKE_CODEX = """#!/usr/bin/env bash
printf 'codex %s\\n' "$*" >> "$FAKE_LOG"
state="$FAKE_STATE/codex.json"
[ -f "$state" ] || echo '{}' > "$state"
[ "$1" = mcp ] || exit 0
case "$2" in
  get) jq -e --arg n "$3" '{name: $n, transport: .[$n]} | select(.transport)' "$state" ;;
  add) list="$(jq -cn '$ARGS.positional' --args -- "${@:6}")"
       jq --arg n "$3" --arg c "$5" --argjson a "$list" '. + {($n): {command: $c, args: $a}}' "$state" > "$state.new" && mv "$state.new" "$state" ;;
  remove) jq --arg n "$3" 'del(.[$n])' "$state" > "$state.new" && mv "$state.new" "$state" ;;
esac
"""
FAKE_AGY = """#!/usr/bin/env bash
printf 'agy %s\\n' "$*" >> "$FAKE_LOG"
state="$FAKE_STATE/agy.txt"
touch "$state"
[ "$1" = mcp ] || exit 0
case "$2" in
  list) cat "$state" ;;
  add) printf '%s\\n' "${*:3}" >> "$state" ;;
  remove) grep -v "^$3 " "$state" > "$state.new"; mv "$state.new" "$state" ;;
esac
exit 0
"""


class FakeHub(BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeHub.seen.append((self.path, self.headers["Authorization"], body))
        if body["method"] == "tools/list":
            result = {"tools": [{"name": "hub_health", "description": "hub health", "inputSchema": {}}]}
        else:
            result = {"content": [{"type": "text", "text": "ok"}]}
        payload = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *arguments):
        pass


class HubFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        (self.home / ".config/ai-setup").mkdir(parents=True)
        (self.home / ".codex").mkdir()
        self.state = self.root / "fake-state"
        self.state.mkdir()
        self.log = self.root / "fake.log"
        self.log.touch()
        self.checkout = self.root / "checkout"
        self.build_checkout()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name, script in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX), ("agy", FAKE_AGY)):
            (self.bin / name).write_text(script)
            (self.bin / name).chmod(0o755)
        self.profile = self.home / ".claude-work"
        accounts = self.home / ".local/state/ai-setup/claude-accounts"
        accounts.mkdir(parents=True)
        (accounts / "work.json").write_text("{}\n")

    def tearDown(self):
        self.temporary.cleanup()

    def build_checkout(self):
        tracked = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"],
            cwd=REPO, check=True, capture_output=True, text=True,
        ).stdout.split("\n")
        for relative in filter(None, tracked):
            source = REPO / relative
            if source.is_file():
                target = self.checkout / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target, follow_symlinks=False)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "snapshot"],
                     ["remote", "add", "origin", str(self.checkout)]):
            subprocess.run(git + args, cwd=self.checkout, check=True, capture_output=True)

    def environment(self, hub_url="https://hub.example.test:8317"):
        return {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "AI_SETUP_DIR": str(self.checkout),
            "AI_SETUP_BRANCH": "main",
            "AI_SETUP_HUB_URL": hub_url,
            "AI_SETUP_TELEMETRY_QUERY_URL": "https://telemetry.example.test",
            "FAKE_LOG": str(self.log),
            "FAKE_STATE": str(self.state),
        }

    def run_cli(self, *arguments, **overrides):
        environment = self.environment(**overrides)
        return subprocess.run(
            [str(REPO / "bin/ai-setup"), *arguments],
            env=environment, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )

    def seed(self, entry):
        claude = {"mcpServers": {"cliproxy-hub": entry, "other": {"command": "other"}}}
        (self.home / ".claude.json").write_text(json.dumps(claude))
        (self.profile).mkdir(exist_ok=True)
        (self.profile / ".claude.json").write_text(json.dumps(claude))
        (self.home / ".codex/config.toml").write_text("[mcp_servers.cliproxy-hub]\n")
        (self.state / "codex.json").write_text(json.dumps({"cliproxy-hub": entry, "other": {"command": "other", "args": []}}))
        command = " ".join([entry["command"], *entry["args"]])
        (self.state / "agy.txt").write_text(f"cliproxy-hub  stdio  enabled  {command}\nother other\n")

    def claude_servers(self, config):
        return json.loads(config.read_text())["mcpServers"]

    def codex_servers(self):
        return json.loads((self.state / "codex.json").read_text())

    def agy_names(self):
        return [line.split()[0] for line in (self.state / "agy.txt").read_text().splitlines()]


class SyncAndLegacyCleanup(HubFixture):
    def test_sync_registers_no_hub_server_but_keeps_other_registrations(self):
        result = self.run_cli("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertNotIn("cliproxy-hub", log)
        self.assertIn("mcp add ai-setup-telemetry", log)

    def test_sync_without_hub_url_is_clean(self):
        result = self.run_cli("sync", hub_url="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("cliproxy-hub", self.log.read_text())

    def test_legacy_entries_are_removed_everywhere_and_others_kept(self):
        self.seed(LEGACY)
        result = self.run_cli("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        for config in (self.home / ".claude.json", self.profile / ".claude.json"):
            self.assertEqual(list(self.claude_servers(config)), ["other"])
        self.assertEqual(list(self.codex_servers()), ["other", "ai-setup-telemetry"])
        self.assertNotIn("cliproxy-hub", self.agy_names())
        self.assertIn("other", self.agy_names())
        self.assertIn("ai-setup-telemetry", self.agy_names())

    def test_custom_entries_with_the_same_name_are_preserved(self):
        self.seed(CUSTOM)
        result = self.run_cli("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        for config in (self.home / ".claude.json", self.profile / ".claude.json"):
            self.assertEqual(self.claude_servers(config)["cliproxy-hub"], CUSTOM)
        self.assertEqual(self.codex_servers()["cliproxy-hub"], CUSTOM)
        self.assertIn("cliproxy-hub", self.agy_names())
        self.assertNotIn(" remove", self.log.read_text())

    def test_agy_preserves_custom_arguments_and_similar_names(self):
        state = self.state / "agy.txt"
        state.write_text("cliproxy-hub  stdio  enabled  ai-setup hub-mcp --custom\n"
                         "cliproxy-hub-copy  stdio  enabled  ai-setup hub-mcp\n")
        result = self.run_cli("sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cliproxy-hub", self.agy_names())
        self.assertNotIn(" remove", self.log.read_text())

    def test_clean_host_makes_no_extra_cli_calls(self):
        self.run_cli("sync")
        log = self.log.read_text()
        self.assertNotIn("get cliproxy-hub", log)
        self.assertNotIn(" remove", log)


class HubCommand(HubFixture):
    def test_hub_mcp_command_is_gone(self):
        result = self.run_cli("hub-mcp")
        self.assertEqual(result.returncode, 2)

    def test_help_works_offline_without_url_or_key(self):
        for arguments in (("hub", "--help"), ("hub", "-h"), ("hub", "help")):
            result = self.run_cli(*arguments, hub_url="")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("usage: ai-setup hub", result.stdout)

    def test_hub_without_url_still_dies(self):
        result = self.run_cli("hub", "health", hub_url="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not configured", result.stderr)

    def test_hub_calls_the_private_api_with_the_observer_key(self):
        FakeHub.seen = []
        server = HTTPServer(("127.0.0.1", 0), FakeHub)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.home / ".config/ai-setup/hub-observer-key").write_text("observer-key\n")
        url = f"http://127.0.0.1:{server.server_port}"
        listed = self.run_cli("hub", hub_url=url)
        called = self.run_cli("hub", "health", hub_url=url)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("health", listed.stdout)
        self.assertEqual(called.stdout.strip(), "ok")
        self.assertEqual([path for path, _, _ in FakeHub.seen], ["/hub/mcp", "/hub/mcp"])
        self.assertEqual({key for _, key, _ in FakeHub.seen}, {"Bearer observer-key"})
        self.assertEqual(FakeHub.seen[1][2]["params"], {"name": "hub_health", "arguments": {}})


if __name__ == "__main__":
    unittest.main()
