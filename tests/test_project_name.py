import importlib.util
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


class TemporaryDirs(unittest.TestCase):
    def temporary_dir(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name)


class ProjectNameTest(TemporaryDirs):
    def setUp(self):
        self.home = self.temporary_dir()
        self.scratch = self.temporary_dir()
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
        self.repo(self.scratch / "local-clone", "/home/x/Projects/parking-api/.git")
        plain = self.home / "notes"
        plain.mkdir()

        cases = {
            "": "",
            str(main): "kotaAI",
            str(self.scratch / "review-wt"): "kotaAI",
            str(self.scratch / "fix" / "hw-wt"): "hotel-web",
            str(self.scratch / "no-origin"): "",
            str(self.scratch / "local-clone"): "parking-api",
            str(self.home / ".t3" / "scratch" / "agentmark" / "1-orders"): "",
            str(self.home / ".t3" / "worktrees" / "print-api-v2" / "t3-1234abcd"): "print-api-v2",
            str(self.home / "Projects" / "ember" / ".claude" / "worktrees" / "x"): "ember",
            str(plain): "notes",
        }
        self.assertEqual({cwd: project_name.project_for(cwd) for cwd in cases}, cases)

    def test_project_for_plain_dir_prefers_t3_project_outside_scratch(self):
        plain = self.home / "notes"
        plain.mkdir()
        self.assertEqual(
            (
                project_name.project_for(str(plain), t3_project="Parking API"),
                project_name.project_for(str(self.home / ".t3" / "scratch" / "x"), t3_project="No project"),
            ),
            ("Parking API", ""),
        )

    def test_project_for_deleted_scratch_clone_uses_recorded_origin(self):
        cwd = str(self.scratch / "gone" / "parking-api-wt")
        self.assertEqual(
            (project_name.project_for(cwd, "https://github.com/someone/parking-api.git"), project_name.project_for(cwd, "")),
            ("parking-api", ""),
        )

    def test_project_for_scratch_clone_reached_through_symlink(self):
        clone = self.repo(self.scratch / "fix" / "parking-api-wt", "https://github.com/someone/parking-api.git")
        link = self.home / "tmp-link"
        link.symlink_to(self.scratch)
        self.assertEqual(
            (project_name.project_for(str(clone)), project_name.project_for(str(link / "fix" / "parking-api-wt"))),
            ("parking-api", "parking-api"),
        )


class CodexContextTest(TemporaryDirs):
    def setUp(self):
        self.codex_home = self.temporary_dir()
        self.state = self.temporary_dir()
        (self.codex_home / "state_4.sqlite").write_bytes(b"")
        (self.codex_home / "state_backup_99.sqlite").write_bytes(b"")

    def threads(self, rows, columns="id TEXT, cwd TEXT, git_branch TEXT, git_origin_url TEXT, created_at INTEGER, created_at_ms INTEGER"):
        db = sqlite3.connect(self.codex_home / "state_5.sqlite")
        db.execute(f"CREATE TABLE threads ({columns})")
        db.executemany(f"INSERT INTO threads VALUES ({', '.join('?' * len(rows[0]))})", rows)
        db.commit()
        db.close()

    def module(self):
        env = {"CODEX_HOME": str(self.codex_home), "XDG_STATE_HOME": str(self.state)}
        with mock.patch.dict(os.environ, env):
            spec = importlib.util.spec_from_file_location("codex_context", HOOKS / "codex-context.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module

    def run_sync(self, send=None, batch_size=200):
        module = self.module()
        module.BATCH_SIZE = batch_size
        sent = []

        def record(endpoint, records):
            sent.extend(records)
            return 0

        module.send = send or record
        module.sync("http://collector")
        return [(int(r["timeUnixNano"]), {a["key"]: a["value"]["stringValue"] for a in r["attributes"]}) for r in sent]

    def cursor(self):
        return (self.state / "ai-setup" / "codex-context-cursor").read_text()

    def test_sync_sends_each_thread_once(self):
        self.threads([
            ("t-old", "/home/x/.t3/worktrees/print-api-v2/t3-aaaaaaaa", "main", None, 1, 1000),
            ("t-review", "/home/x/.t3/worktrees/print-api-v2/t3-bbbbbbbb", "fix", "https://github.com/o/print-api-v2.git", 2, None),
            ("t-tmp", "/tmp/claude/nothing-here", "", None, 3, 3000),
        ])
        self.assertEqual(self.run_sync(), [
            (1_000_000_000, {"session.id": "t-old", "project": "print-api-v2", "branch": "main"}),
            (2_000_000_000, {"session.id": "t-review", "project": "print-api-v2", "branch": "fix"}),
        ])
        self.assertEqual(self.cursor(), "3000 t-tmp")
        self.assertEqual(self.run_sync(), [])

    def test_failed_batch_resends_threads_sharing_its_timestamp(self):
        self.threads([
            (f"t-{n}", f"/home/x/.t3/worktrees/repo-{n}/t3-aaaaaaaa", "", None, 1, 1000) for n in range(3)
        ])

        def fail_on_second(endpoint, records, calls=[]):
            calls.append(records)
            if len(calls) == 2:
                raise OSError("collector down")
            return 0

        with self.assertRaises(OSError):
            self.run_sync(send=fail_on_second, batch_size=1)
        self.assertEqual(self.cursor(), "1000 t-0")
        self.assertEqual([attrs["session.id"] for _, attrs in self.run_sync(batch_size=1)], ["t-1", "t-2"])

    def test_legacy_threads_table_without_millisecond_column(self):
        self.threads(
            [("t-legacy", "/home/x/.t3/worktrees/ember/t3-aaaaaaaa", "main", None, 5)],
            columns="id TEXT, cwd TEXT, git_branch TEXT, git_origin_url TEXT, created_at INTEGER",
        )
        self.assertEqual(self.run_sync(), [(5_000_000_000, {"session.id": "t-legacy", "project": "ember", "branch": "main"})])

    def test_collector_partial_rejection_keeps_the_batch_for_the_next_sync(self):
        self.threads([("t-1", "/home/x/.t3/worktrees/ember/t3-aaaaaaaa", "", None, 1, 1000)])
        module = self.module()
        response = mock.MagicMock()
        response.read.return_value = b'{"partialSuccess": {"rejectedLogRecords": 1, "errorMessage": "bad"}}'
        with mock.patch.object(module.urllib.request, "urlopen", return_value=response):
            self.assertEqual(module.sync("http://collector"), (0, 1))
        self.assertFalse((self.state / "ai-setup" / "codex-context-cursor").exists())


if __name__ == "__main__":
    unittest.main()
