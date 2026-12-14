import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOOKS = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
sys.path.insert(0, str(HOOKS))

import project_name


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


class ProjectNameTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.scratch = Path(tempfile.mkdtemp())
        roots = {str(self.scratch), str(self.home / ".t3" / "scratch")}
        patch = mock.patch.object(project_name, "scratch_roots", return_value=roots)
        patch.start()
        self.addCleanup(patch.stop)

    def repo(self, path, origin=""):
        path.mkdir(parents=True)
        git(path, "init", "-q")
        if origin:
            git(path, "remote", "add", "origin", origin)
        return path

    def test_project_for(self):
        main = self.repo(self.home / "Projects" / "kotaAI", "https://github.com/someone/Kota.ai.git")
        git(main, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "x")
        git(main, "worktree", "add", "-q", str(self.scratch / "review-wt"))
        self.repo(self.scratch / "fix" / "hw-wt", "git@github.com:someone/hotel-web.git")
        self.repo(self.scratch / "no-origin")
        plain = self.home / "notes"
        plain.mkdir()

        cases = {
            "": "",
            str(main): "kotaAI",
            str(self.scratch / "review-wt"): "kotaAI",
            str(self.scratch / "fix" / "hw-wt"): "hotel-web",
            str(self.scratch / "no-origin"): "",
            str(self.home / ".t3" / "scratch" / "agentmark" / "1-orders"): "",
            str(self.home / ".t3" / "worktrees" / "print-api-v2" / "t3-1234abcd"): "print-api-v2",
            str(self.home / "Projects" / "ember" / ".claude" / "worktrees" / "x"): "ember",
            str(plain): "notes",
        }
        self.assertEqual({cwd: project_name.project_for(cwd) for cwd in cases}, cases)

    def test_project_for_deleted_scratch_clone_uses_recorded_origin(self):
        cwd = str(self.scratch / "gone" / "parking-api-wt")
        self.assertEqual(
            (project_name.project_for(cwd, "https://github.com/someone/parking-api.git"), project_name.project_for(cwd, "")),
            ("parking-api", ""),
        )


class CodexContextTest(unittest.TestCase):
    def setUp(self):
        self.codex_home = Path(tempfile.mkdtemp())
        self.state = Path(tempfile.mkdtemp())
        db = sqlite3.connect(self.codex_home / "state_5.sqlite")
        db.execute(
            "CREATE TABLE threads (id TEXT, cwd TEXT, git_branch TEXT, git_origin_url TEXT, created_at INTEGER, created_at_ms INTEGER)"
        )
        db.executemany("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)", [
            ("t-old", "/home/x/.t3/worktrees/print-api-v2/t3-aaaaaaaa", "main", None, 1, 1000),
            ("t-review", "/home/x/.t3/worktrees/print-api-v2/t3-bbbbbbbb", "fix", "https://github.com/o/print-api-v2.git", 2, None),
            ("t-tmp", "/tmp/claude/nothing-here", "", None, 3, 3000),
        ])
        db.commit()
        db.close()
        (self.codex_home / "state_4.sqlite").write_bytes(b"")

    def run_sync(self):
        env = {**os.environ, "CODEX_HOME": str(self.codex_home), "XDG_STATE_HOME": str(self.state)}
        script = (
            "import importlib.util, json, sys\n"
            f"sys.path.insert(0, {str(HOOKS)!r})\n"
            f"spec = importlib.util.spec_from_file_location('cc', {str(HOOKS / 'codex-context.py')!r})\n"
            "cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)\n"
            "sent = []\n"
            "cc.send = lambda endpoint, records: sent.extend(records)\n"
            "cc.sync('http://collector')\n"
            "print(json.dumps(sent))\n"
        )
        result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_sync_sends_each_thread_once(self):
        first = self.run_sync()
        summary = [
            (int(r["timeUnixNano"]), {a["key"]: a["value"]["stringValue"] for a in r["attributes"]}) for r in first
        ]
        self.assertEqual(summary, [
            (1_000_000_000, {"session.id": "t-old", "project": "print-api-v2", "branch": "main"}),
            (2_000_000_000, {"session.id": "t-review", "project": "print-api-v2", "branch": "fix"}),
        ])
        self.assertEqual((self.state / "ai-setup" / "codex-context-cursor").read_text(), "3000")
        self.assertEqual(self.run_sync(), [])


if __name__ == "__main__":
    unittest.main()
