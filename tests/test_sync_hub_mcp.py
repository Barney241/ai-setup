import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FAKE_CLI = """#!/usr/bin/env bash
name="$(basename "$0")"
printf '%s %s\\n' "$name" "$*" >> "$FAKE_LOG"
state="$FAKE_STATE/$name.mcp"
touch "$state"
if [ "$1" = mcp ]; then
  case "$2" in
    get) grep -qx -- "$3" "$state"; exit $? ;;
    list) cat "$state"; exit 0 ;;
    add)
      shift 2
      [ "$1" = --scope ] && shift 2
      printf '%s\\n' "$1" >> "$state"
      exit 0 ;;
  esac
fi
exit 0
"""
HUB_URL = "https://hub.example.test:8317"


class SyncDoesNotRegisterHubMcp(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.state = self.root / "fake-state"
        self.state.mkdir()
        self.log = self.root / "fake.log"
        self.log.touch()
        self.checkout = self.root / "checkout"
        self.build_checkout()
        self.install_fake_clis()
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
            if not source.is_file():
                continue
            target = self.checkout / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]
        for args in (
            ["init", "-q", "-b", "main"],
            ["add", "-A"],
            ["commit", "-q", "-m", "snapshot"],
            ["remote", "add", "origin", str(self.checkout)],
        ):
            subprocess.run(git + args, cwd=self.checkout, check=True, capture_output=True)

    def install_fake_clis(self):
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("claude", "codex", "agy"):
            fake = self.bin / name
            fake.write_text(FAKE_CLI)
            fake.chmod(0o755)
        for name in ("claude", "codex", "agy"):
            (self.state / f"{name}.mcp").write_text("custom-server\n")

    def sync(self, hub_url, observer_key):
        self.log.write_text("")
        key_file = self.home / ".config/ai-setup/hub-observer-key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        if observer_key:
            key_file.write_text("observer-key\n")
        elif key_file.exists():
            key_file.unlink()
        environment = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "AI_SETUP_DIR": str(self.checkout),
            "AI_SETUP_BRANCH": "main",
            "AI_SETUP_HUB_URL": hub_url,
            "AI_SETUP_HUB_KEY_FILE": str(key_file),
            "AI_SETUP_TELEMETRY_QUERY_URL": "https://telemetry.example.test",
            "FAKE_LOG": str(self.log),
            "FAKE_STATE": str(self.state),
        }
        return subprocess.run(
            [str(REPO / "bin/ai-setup"), "sync"],
            env=environment, capture_output=True, text=True, timeout=120,
        )

    def assert_hub_untouched(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("cliproxy-hub", self.log.read_text())
        self.assertNotIn("hub MCP", result.stdout + result.stderr)
        for name in ("claude", "codex", "agy"):
            registered = (self.state / f"{name}.mcp").read_text().split()
            self.assertNotIn("cliproxy-hub", registered)
            self.assertIn("custom-server", registered)

    def test_hub_url_with_observer_key(self):
        self.assert_hub_untouched(self.sync(HUB_URL, observer_key=True))

    def test_hub_url_without_observer_key(self):
        self.assert_hub_untouched(self.sync(HUB_URL, observer_key=False))

    def test_other_registrations_still_happen(self):
        result = self.sync(HUB_URL, observer_key=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mcp add ai-setup-telemetry", self.log.read_text())

    def test_existing_hub_entry_is_left_alone(self):
        for name in ("claude", "codex", "agy"):
            (self.state / f"{name}.mcp").write_text("custom-server\ncliproxy-hub\n")
        result = self.sync(HUB_URL, observer_key=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("remove", self.log.read_text())
        for name in ("claude", "codex", "agy"):
            self.assertEqual(
                (self.state / f"{name}.mcp").read_text().split().count("cliproxy-hub"), 1
            )


if __name__ == "__main__":
    unittest.main()
