import json
import os
import shutil
import shlex
import stat
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

from test_project import FLEET, Fixture, fake_tokens, project

FAKE_SSH = """#!{python}
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"tool": "ssh", "argv": args}}) + "\\n")
target = args[-2]
if target == "me@host-b":
    print("app                              dirty=2 unpushed=1")
    print("(unmanaged)                      loose/stray")
    print("host-b: 1 project(s) need attention, 1 unmanaged repo(s)")
    sys.exit(0)
if target == "slow":
    time.sleep(20)
if target == "bare":
    sys.exit(127)
print("ssh: connect to host " + target + " port 22: No route to host", file=sys.stderr)
sys.exit(255)
"""

FAKE_GH = """#!{python}
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"tool": "gh", "argv": args, "tokens": [k for k in ("GH_TOKEN", "GITHUB_TOKEN") if k in os.environ]}}) + "\\n")
if args[:2] == ["repo", "create"]:
    source = args[args.index("--source") + 1]
    subprocess.run(["git", "-C", source, "remote", "add", "origin", "https://github.com/me/" + args[2] + ".git"], check=True)
elif args[:2] == ["repo", "view"]:
    print(os.environ.get("FAKE_VISIBILITY", "PRIVATE"))
"""


def snapshot(folder):
    files = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if rel.parts[0] == ".git":
            continue
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            files[rel.as_posix()] = ("link", os.readlink(path))
        elif stat.S_ISREG(mode):
            files[rel.as_posix()] = ("file", stat.S_IMODE(mode) & 0o111, path.read_bytes())
    return files


class MoveFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.log = self.tmp / "calls.jsonl"
        self.bin = self.tmp / "fakebin"
        self.bin.mkdir()
        for name, body in (("ssh", FAKE_SSH), ("gh", FAKE_GH)):
            script = self.bin / name
            script.write_text(body.format(python=sys.executable))
            script.chmod(0o755)
        self.env["FAKE_LOG"] = str(self.log)
        self.env["PATH"] = f"{self.bin}:{os.environ['PATH']}"

    def calls(self, tool):
        if not self.log.exists():
            return []
        return [entry for entry in map(json.loads, self.log.read_text().splitlines()) if entry["tool"] == tool]


class ParkResumeTest(MoveFixture):
    def setUp(self):
        super().setUp()
        self.bare, _ = self.make_remote(
            "app",
            {"a.txt": "a\n", "dir/b.txt": "b\n", "dir/c.txt": "c\n", "gone.txt": "bye\n", "run.sh": "echo hi\n"},
            ignore="local.conf\nconf/\n",
        )
        self.private_bare = self.tmp / "private.git"
        self.write_manifest(name="app", repo=str(self.bare), path="acme/app", overlay=["local.conf"])
        self.git(self.data, "init", "-q")
        self.git(self.data, "add", "-A")
        self.git(self.data, "commit", "-qm", "init")
        subprocess.run(["git", "clone", "-q", "--bare", str(self.data), str(self.private_bare)], env=self.env, check=True)
        self.git(self.data, "remote", "add", "origin", str(self.private_bare))
        self.git(self.data, "fetch", "-q", "origin")
        self.git(self.data, "branch", "-q", "--set-upstream-to=origin/main")
        self.src = self.root / "acme/app"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.src)], env=self.env, check=True)
        self.root_b = self.tmp / "ProjectsB"
        self.root_b.mkdir()
        self.data_b = self.tmp / "private-b"
        subprocess.run(["git", "clone", "-q", str(self.private_bare), str(self.data_b)], env=self.env, check=True)
        self.dest = self.root_b / "acme/app"
        self.env_b = {
            **self.env,
            "AI_SETUP_PROJECTS_ROOT": str(self.root_b),
            "AI_SETUP_PROJECTS_DIR": str(self.data_b),
            "AI_SETUP_HOST": "host-b",
        }

    def edit_source(self):
        (self.src / "a.txt").write_text("a\nunpushed\n")
        self.git(self.src, "commit", "-qam", "unpushed")
        (self.src / "a.txt").write_text("a\nunpushed\nedited\n")
        (self.src / "dir/b.txt").write_text("b staged\n")
        self.git(self.src, "add", "dir/b.txt")
        (self.src / "dir/b.txt").write_text("b staged then edited\n")
        (self.src / "gone.txt").unlink()
        (self.src / "dir/c.txt").unlink()
        (self.src / "run.sh").chmod(0o755)
        (self.src / "new/deep").mkdir(parents=True)
        (self.src / "new/deep/x.txt").write_text("brand new\n")
        os.symlink("a.txt", self.src / "link-to-a")
        (self.src / "local.conf").write_text("port: 8080\n")

    def source_state(self):
        git_dir = self.src / ".git"
        return (
            snapshot(self.src),
            (git_dir / "index").read_bytes(),
            (git_dir / "HEAD").read_bytes(),
            self.git(self.src, "rev-parse", "HEAD"),
            self.git(self.src, "status", "--porcelain=v2"),
        )

    def remote_refs(self):
        return self.git(self.bare, "for-each-ref", "--format=%(refname)", "refs/heads/wip/")

    def test_park_leaves_source_identical_and_resume_reproduces_it(self):
        self.edit_source()
        before = self.source_state()
        result = self.cli("park", "app", "-m", "moving to b", check=0)
        self.assertEqual(self.source_state(), before)
        self.assertIn("parked main", result.stdout)
        self.assertIn("unpushed commits=1", result.stdout)
        self.assertEqual(self.remote_refs().split(), ["refs/heads/wip/host-a/main"])
        message = self.git(self.bare, "log", "-1", "--format=%B", "wip/host-a/main")
        self.assertIn("moving to b", message)
        self.assertIn("ai-setup-park: host=host-a branch=main", message)
        self.assertEqual(self.git(self.private_bare, "show", "main:overlays/app/local.conf"), "port: 8080\n")

        resumed = self.cli("up", "app", "--resume", "--drop", check=0, env=self.env_b)
        self.assertIn("resumed origin/wip/host-a/main", resumed.stdout)
        self.assertIn("fast-forward", resumed.stdout)
        self.assertIn("overlay: applied local.conf", resumed.stdout)
        self.assertEqual(snapshot(self.dest), snapshot(self.src))
        self.assertEqual(self.git(self.dest, "rev-parse", "HEAD"), self.git(self.src, "rev-parse", "HEAD"))
        self.assertEqual(self.git(self.dest, "symbolic-ref", "--short", "HEAD").strip(), "main")
        self.assertEqual(self.git(self.dest, "diff", "--cached", "--name-only"), "")
        status = set(self.git(self.dest, "status", "--porcelain").splitlines())
        self.assertTrue({" M a.txt", " D gone.txt", " D dir/c.txt", "?? new/", "?? link-to-a"} <= status, status)
        self.assertEqual(self.remote_refs(), "")

    def test_clean_and_pushed_checkout_has_nothing_to_park(self):
        result = self.cli("park", "app", check=0)
        self.assertIn("no wip to park", result.stdout)
        self.assertEqual(self.remote_refs(), "")

    def test_resume_refuses_a_dirty_target_unless_forced(self):
        (self.src / "a.txt").write_text("parked\n")
        self.cli("park", "app", check=0)
        self.cli("up", "app", check=0, env=self.env_b)
        (self.dest / "a.txt").write_text("local edit\n")
        (self.dest / "scratch.txt").write_text("mine\n")
        refused = self.cli("resume", "app", check=2, env=self.env_b)
        self.assertIn("uncommitted change", refused.stderr)
        self.assertEqual((self.dest / "a.txt").read_text(), "local edit\n")
        self.cli("resume", "app", "--force", check=0, env=self.env_b)
        self.assertEqual((self.dest / "a.txt").read_text(), "parked\n")
        self.assertEqual((self.dest / "scratch.txt").read_text(), "mine\n")
        self.assertIn("wip/host-a/main", self.remote_refs())

    def test_newest_wip_wins_and_from_filters_by_host(self):
        (self.src / "a.txt").write_text("from host-a\n")
        self.cli("park", "app", check=0, env={**self.env, "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"})
        (self.src / "a.txt").write_text("from laptop\n")
        self.cli("park", "app", check=0, env={**self.env, "AI_SETUP_HOST": "laptop", "GIT_COMMITTER_DATE": "2026-02-01T00:00:00Z"})
        self.cli("up", "app", check=0, env=self.env_b)
        newest = self.cli("resume", "app", check=0, env=self.env_b)
        self.assertIn("wip/laptop/main", newest.stdout)
        self.assertIn("older wip left alone: origin/wip/host-a/main", newest.stdout)
        self.assertEqual((self.dest / "a.txt").read_text(), "from laptop\n")
        self.git(self.dest, "checkout", "--", "a.txt")
        chosen = self.cli("resume", "app", "--from", "host-a", check=0, env=self.env_b)
        self.assertIn("wip/host-a/main", chosen.stdout)
        self.assertEqual((self.dest / "a.txt").read_text(), "from host-a\n")
        self.assertIn("no wip ref from vega", self.cli("resume", "app", "--from", "vega", "--force", check=2, env=self.env_b).stderr)

    def test_new_branch_is_created_and_diverged_branch_is_refused(self):
        self.git(self.src, "checkout", "-q", "-b", "feature")
        (self.src / "a.txt").write_text("feature work\n")
        self.cli("park", "app", check=0)
        self.cli("up", "app", check=0, env=self.env_b)
        self.cli("resume", "app", check=0, env=self.env_b)
        self.assertEqual(self.git(self.dest, "symbolic-ref", "--short", "HEAD").strip(), "feature")
        self.assertEqual((self.dest / "a.txt").read_text(), "feature work\n")
        self.git(self.dest, "checkout", "-q", "--", "a.txt")
        self.git(self.dest, "commit", "-q", "--allow-empty", "-m", "diverge")
        result = self.cli("resume", "app", check=2, env=self.env_b)
        self.assertIn("not behind the parked base", result.stderr)

    def test_secret_files_and_key_shaped_additions_stop_the_park(self):
        tokens = fake_tokens()
        (self.src / ".env").write_text("SOMETHING=1\n")
        (self.src / ".env.example").write_text("SOMETHING=\n")
        (self.src / "a.txt").write_text(f"a\ntoken {tokens['ghp']}\n")
        (self.src / "tokenizer.py").write_text("def split(text):\n    return text.split()\n")
        result = self.cli("park", "app", check=2)
        self.assertIn("REFUSED .env: name matches .env", result.stdout)
        self.assertIn("REFUSED a.txt: adds a github token", result.stdout)
        self.assertNotIn(".env.example", result.stdout)
        self.assertNotIn("tokenizer.py", result.stdout)
        self.assertNotIn(tokens["ghp"], result.stdout + result.stderr)
        self.assertEqual(self.remote_refs(), "")

    def test_overlay_secret_is_refused_but_code_is_parked(self):
        self.write_manifest(name="app", repo=str(self.bare), path="acme/app", overlay=["conf/**"])
        self.git(self.data, "commit", "-qam", "conf overlay")
        (self.src / "conf").mkdir()
        (self.src / "conf/ok.yaml").write_text("debug: true\n")
        (self.src / "conf/bad.yaml").write_text(fake_tokens()["pem"])
        (self.src / "a.txt").write_text("work\n")
        result = self.cli("park", "app", check=1)
        self.assertIn("REFUSED conf/bad.yaml", result.stdout)
        self.assertIn("parked main", result.stdout)
        self.assertEqual(self.git(self.private_bare, "show", "main:overlays/app/conf/ok.yaml"), "debug: true\n")
        self.assertFalse((self.data / "overlays/app/conf/bad.yaml").exists())
        self.assertNotIn("BEGIN", result.stdout + result.stderr)

    def test_park_refuses_foreign_origin_and_detached_head(self):
        self.git(self.src, "checkout", "-q", "--detach")
        self.assertIn("detached HEAD", self.cli("park", "app", check=2).stderr)
        self.git(self.src, "checkout", "-q", "main")
        self.git(self.src, "remote", "set-url", "origin", "https://github.com/someone-else/app.git")
        self.assertIn("not owned by acme", self.cli("park", "app", check=2).stderr)

    def test_every_push_url_must_be_owned_and_credentials_never_print(self):
        (self.src / "a.txt").write_text("work\n")
        self.git(self.src, "remote", "set-url", "--push", "origin", "https://github.com/someone-else/app.git")
        self.assertIn("github.com/someone-else/app.git is not owned by acme", self.cli("park", "app", check=2).stderr)
        self.git(self.src, "remote", "set-url", "--push", "origin", str(self.bare))
        self.git(self.src, "remote", "set-url", "origin", "https://me:FAKETOKENVALUE@github.com/someone-else/app.git")
        result = self.cli("park", "app", check=2)
        self.assertIn("https://github.com/someone-else/app.git is not owned", result.stderr)
        self.assertNotIn("FAKETOKENVALUE", result.stdout + result.stderr)
        self.git(self.src, "remote", "set-url", "origin", str(self.bare))
        (self.data / "fleet.toml").write_text(FLEET.replace('owners = ["acme"]', ""))
        self.git(self.src, "remote", "set-url", "--push", "origin", "https://github.com/acme/app.git")
        self.assertIn("lists no owners", self.cli("park", "app", check=2).stderr)
        self.assertEqual(self.remote_refs(), "")

    def test_park_refuses_an_origin_not_confirmed_private(self):
        (self.src / "a.txt").write_text("work\n")
        self.git(self.src, "remote", "set-url", "--push", "origin", "https://github.com/acme/app.git")
        public = self.cli("park", "app", check=2, env={**self.env, "FAKE_VISIBILITY": "PUBLIC"})
        self.assertIn("origin https://github.com/acme/app.git reports PUBLIC visibility, not PRIVATE", public.stderr)
        self.assertIn("--public-ok", public.stderr)
        self.assertEqual([call["argv"][:3] for call in self.calls("gh")], [["repo", "view", "acme/app"]])
        self.assertEqual([call["tokens"] for call in self.calls("gh")], [[]])
        self.git(self.src, "remote", "set-url", "--push", "origin", "git@gitlab.com:acme/app.git")
        self.assertIn("is not on GitHub, so it cannot be confirmed PRIVATE", self.cli("park", "app", check=2).stderr)
        self.assertEqual(self.remote_refs(), "")

    def test_public_ok_also_refuses_credential_assignments(self):
        (self.src / "settings.yaml").write_text("db_password: " + "hunter" + "2xyz\n")
        refused = self.cli("park", "app", "--public-ok", check=2)
        self.assertIn("REFUSED settings.yaml: adds a credential assignment (uncommitted)", refused.stdout)
        self.assertNotIn("hunter" + "2xyz", refused.stdout + refused.stderr)
        self.assertEqual(self.remote_refs(), "")
        self.cli("park", "app", check=0)
        self.assertEqual(self.remote_refs().split(), ["refs/heads/wip/host-a/main"])

    def test_stale_tracking_ref_does_not_hide_an_unpushed_secret(self):
        (self.src / "k.txt").write_text(f"token {fake_tokens()['ghp']}\n")
        self.git(self.src, "add", "k.txt")
        self.git(self.src, "commit", "-qm", "add token")
        self.git(self.src, "push", "-q", "origin", "HEAD:refs/heads/leak")
        self.git(self.bare, "branch", "-q", "-D", "leak")
        result = self.cli("park", "app", check=2)
        self.assertRegex(result.stdout, r"REFUSED k\.txt: adds a github token \(commit [0-9a-f]{12}\)")
        self.assertEqual(self.remote_refs(), "")

    def test_unpushed_commits_are_scanned_before_they_are_pushed(self):
        token = fake_tokens()["ghp"]
        (self.src / "k.txt").write_text(f"token {token}\n")
        self.git(self.src, "add", "k.txt")
        self.git(self.src, "commit", "-qm", "add token")
        (self.src / ".env").write_text("A=b\n")
        self.git(self.src, "add", ".env")
        self.git(self.src, "commit", "-qm", "add env")
        self.git(self.src, "rm", "-q", "k.txt", ".env")
        self.git(self.src, "commit", "-qm", "remove both")
        (self.src / "a.txt").write_text("work\n")
        result = self.cli("park", "app", check=2)
        self.assertRegex(result.stdout, r"REFUSED k\.txt: adds a github token \(commit [0-9a-f]{12}\)")
        self.assertRegex(result.stdout, r"REFUSED \.env: name matches \.env \(commit [0-9a-f]{12}\)")
        self.assertNotIn(token, result.stdout + result.stderr)
        self.assertEqual(self.remote_refs(), "")

    def test_secrets_in_any_encoding_or_attribute_are_found(self):
        token = fake_tokens()["ghp"]
        shapes = {
            "utf16.txt": token.encode("utf-16"),
            "nul.bin": b"\0" + token.encode(),
            "cr.txt": b"x\r" + token.encode() + b"\n",
            "z.gen": token.encode(),
            "prod.env": b"DB_PASSWORD=hunter2hunter2\n",
            ".envrc": b"export DB_PASSWORD=hunter2hunter2\n",
        }
        for name, data in shapes.items():
            (self.src / name).write_bytes(data)
        (self.src / ".gitattributes").write_text("*.gen -diff\n")
        (self.src / "latin1.txt").write_bytes(b"caf\xe9\n")
        result = self.cli("park", "app", check=2)
        for name in shapes:
            self.assertIn(f"REFUSED {name}:", result.stdout)
        self.assertNotIn("latin1.txt", result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.remote_refs(), "")
        for name in shapes:
            (self.src / name).unlink()
        parked = self.cli("park", "app", check=0)
        self.assertIn("parked main", parked.stdout)
        self.assertEqual(self.git(self.bare, "cat-file", "-s", "wip/host-a/main:latin1.txt").strip(), "5")

    def test_dirty_or_unpushed_submodule_is_refused(self):
        sub, _ = self.make_remote("sub", {"s.txt": "s\n"})
        self.git(self.src, "submodule", "add", "-q", str(sub), "sub")
        self.git(self.src, "commit", "-qm", "sub")
        self.git(self.src, "push", "-q", "origin", "main")
        (self.src / "sub/s.txt").write_text("edited in submodule\n")
        result = self.cli("park", "app", check=2)
        self.assertIn("REFUSED sub: submodule has uncommitted changes", result.stdout)
        self.git(self.src / "sub", "commit", "-qam", "local only")
        self.assertIn("REFUSED sub: submodule commit is not pushed", self.cli("park", "app", check=2).stdout)
        self.assertEqual(self.remote_refs(), "")

    def test_repark_keeps_the_earlier_park_as_a_parent(self):
        (self.src / "a.txt").write_text("big work\n")
        first = self.cli("park", "app", check=0)
        self.git(self.src, "checkout", "--", "a.txt")
        (self.src / "run.sh").write_text("small\n")
        second = self.cli("park", "app", check=0)
        self.assertIn("is kept as its second parent", second.stdout)
        self.assertEqual(self.git(self.bare, "show", "wip/host-a/main^2:a.txt"), "big work\n")
        self.assertEqual(self.git(self.bare, "show", "wip/host-a/main:run.sh"), "small\n")
        self.assertIn("nothing new", self.cli("park", "app", check=0).stdout)
        self.assertIn("parked main", first.stdout)
        self.cli("up", "app", check=0, env=self.env_b)
        self.cli("resume", "app", "--drop", check=0, env=self.env_b)
        self.assertEqual((self.dest / "run.sh").read_text(), "small\n")
        self.assertEqual((self.dest / "a.txt").read_text(), "a\n")
        self.assertEqual(self.remote_refs(), "")

    def test_resume_never_deletes_through_a_symlink(self):
        (self.src / "dir").rename(self.src / "moved")
        os.symlink("moved", self.src / "dir")
        self.cli("park", "app", check=0)
        self.cli("up", "app", check=0, env=self.env_b)
        self.cli("resume", "app", check=0, env=self.env_b)
        self.assertEqual(sorted(os.listdir(self.dest / "moved")), ["b.txt", "c.txt"])
        self.assertEqual(os.readlink(self.dest / "dir"), "moved")
        self.assertEqual(snapshot(self.dest), snapshot(self.src))

    def test_forced_resume_never_deletes_through_a_local_symlink(self):
        (self.src / "dir/c.txt").unlink()
        self.cli("park", "app", check=0)
        self.cli("up", "app", check=0, env=self.env_b)
        outside = self.tmp / "outside"
        shutil.move(self.dest / "dir", outside)
        os.symlink(outside, self.dest / "dir")
        result = self.cli("resume", "app", "--force", check=0, env=self.env_b)
        self.assertEqual(sorted(os.listdir(outside)), ["b.txt", "c.txt"])
        self.assertIn("dir/c.txt", result.stdout)

    def test_resume_refuses_to_overwrite_differing_ignored_files(self):
        self.cli("up", "app", check=0, env=self.env_b)
        (self.dest / "notes.md").write_text("precious\n")
        (self.src / ".gitignore").write_text("conf/\n")
        (self.src / "notes.md").write_text("from a\n")
        (self.src / "same.md").write_text("same\n")
        (self.dest / "same.md").write_text("same\n")
        self.git(self.dest, "config", "core.excludesFile", str(self.tmp / "ignore-b"))
        (self.tmp / "ignore-b").write_text("notes.md\nsame.md\n")
        self.cli("park", "app", check=0)
        refused = self.cli("resume", "app", check=2, env=self.env_b)
        self.assertIn("would overwrite 1 untracked or ignored path(s) that differ here: notes.md", refused.stderr)
        self.assertEqual((self.dest / "notes.md").read_text(), "precious\n")
        self.assertEqual(self.git(self.dest, "rev-parse", "HEAD"), self.git(self.bare, "rev-parse", "main"))
        self.cli("resume", "app", "--force", check=0, env=self.env_b)
        self.assertEqual((self.dest / "notes.md").read_text(), "from a\n")

    def test_branches_not_made_by_park_are_ignored_and_never_dropped(self):
        self.git(self.src, "checkout", "-q", "-b", "wip/auth/login")
        (self.src / "a.txt").write_text("one\n")
        self.git(self.src, "commit", "-qam", "one")
        self.git(self.src, "push", "-q", "origin", "HEAD")
        self.cli("up", "app", check=0, env=self.env_b)
        result = self.cli("resume", "app", "--drop", check=2, env=self.env_b)
        self.assertIn("ignored origin/wip/auth/login: not a commit made by", result.stdout)
        self.assertIn("no wip ref on origin", result.stderr)
        self.assertEqual(self.remote_refs().split(), ["refs/heads/wip/auth/login"])

    def test_overlay_parks_from_two_hosts_in_turn_stay_in_sync(self):
        (self.src / "local.conf").write_text("A1\n")
        self.cli("park", "app", check=0)
        self.cli("up", "app", check=0, env=self.env_b)
        (self.dest / "local.conf").write_text("B2\n")
        self.cli("park", "app", check=0, env=self.env_b)
        self.assertEqual(self.git(self.private_bare, "show", "main:overlays/app/local.conf"), "B2\n")
        (self.src / "local.conf").write_text("A3\n")
        self.cli("park", "app", check=0)
        self.assertEqual(self.git(self.private_bare, "show", "main:overlays/app/local.conf"), "A3\n")
        self.assertEqual(self.git(self.data, "rev-parse", "HEAD"), self.git(self.private_bare, "rev-parse", "main"))


class RemoteTest(MoveFixture):
    def test_host_runs_the_same_command_over_ssh(self):
        self.cli("up", "app", "--resume", "--host", "host-b", "--from", "host-a", check=0)
        argv = self.calls("ssh")[-1]["argv"]
        self.assertEqual(argv[:5], ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "me@host-b"])
        self.assertEqual(
            shlex.split(argv[5]),
            ["sh", "-lc", project.REMOTE_SCRIPT, "ai-setup-project", "up", "app", "--resume", "--from", "host-a"],
        )
        self.cli("park", "app", "--host=host-b", "-m", "it's mine", check=0)
        self.assertEqual(shlex.split(self.calls("ssh")[-1]["argv"][5])[4:], ["park", "app", "-m", "it's mine"])

    def test_abbreviated_host_flag_is_rejected(self):
        self.assertIn("unrecognized arguments", self.cli("park", "app", "--hos", "host-b", check=2).stderr)
        self.assertEqual(self.calls("ssh"), [])

    def test_remote_failures_are_clear(self):
        unreachable = self.cli("status", "--host", "laptop", check=2)
        self.assertIn("cannot reach laptop over ssh", unreachable.stderr)
        self.assertIn("unknown host 'nowhere'", self.cli("resume", "app", "--host", "nowhere", check=2).stderr)
        self.assertEqual(self.calls("ssh")[-1]["argv"][4], "laptop")

    def test_remote_script_finds_ai_setup_or_exits_127(self):
        tools = self.tmp / "remote-bin"
        tools.mkdir()
        shell = Path("/bin/sh")
        run = lambda: subprocess.run([str(shell), "-c", project.REMOTE_SCRIPT, "x", "status", "-v"],
                                     env={"PATH": str(tools)}, capture_output=True, text=True)
        self.assertEqual(run().returncode, project.REMOTE_NO_AI_SETUP)
        fake = tools / "ai-setup"
        fake.write_text(f'#!{shell}\necho "args:$*"\n')
        fake.chmod(0o755)
        self.assertEqual(run().stdout.strip(), "args:project status -v")
        (self.data / "fleet.toml").write_text(FLEET + '\n[[hosts]]\nname = "bare"\n')
        self.assertIn("not installed on bare", self.cli("status", "--host", "bare", check=2).stderr)

    def test_host_naming_this_host_runs_locally(self):
        result = self.cli("status", "--host", "host-a", check=0)
        self.assertIn("no manifests", result.stdout)
        self.assertEqual(self.calls("ssh"), [])

    def test_fleet_status_survives_unreachable_hosts(self):
        (self.data / "fleet.toml").write_text(
            FLEET + '\n[[hosts]]\nname = "slow"\nos = "linux"\n\n[[hosts]]\nname = "bare"\nos = "linux"\n'
        )
        bare, _ = self.make_remote("app", {"a.txt": "a"})
        dest = self.root / "acme/app"
        subprocess.run(["git", "clone", "-q", str(bare), str(dest)], env=self.env, check=True)
        (dest / "a.txt").write_text("changed")
        self.write_manifest(name="app", repo=str(bare), path="acme/app")
        result = self.cli("status", "--fleet", "--timeout", "2", check=0)
        lines = result.stdout.splitlines()
        self.assertRegex(result.stdout, r"host-a\s+app\s+dirty=1")
        self.assertRegex(result.stdout, r"host-b\s+app\s+dirty=2 unpushed=1")
        self.assertRegex(result.stdout, r"host-b\s+\(unmanaged\)\s+loose/stray")
        self.assertRegex(result.stdout, r"laptop\s+-\s+UNREACHABLE: cannot reach laptop over ssh: ssh: connect")
        self.assertRegex(result.stdout, r"slow\s+-\s+UNREACHABLE: timed out after 2s")
        self.assertRegex(result.stdout, r"bare\s+-\s+UNREACHABLE: ai-setup is not installed on bare")
        self.assertEqual(lines[-1], "2/5 host(s) answered, 3 unreachable")
        self.assertTrue(all("BatchMode=yes" in call["argv"] for call in self.calls("ssh")))
        self.assertNotIn("host-a", [call["argv"][4] for call in self.calls("ssh")])


class AdoptTest(MoveFixture):
    def setUp(self):
        super().setUp()
        self.repo = self.make_repo("loose/thing", {"main.go": "package main\n"}, origin=None)
        self.env["GH_TOKEN"] = "fine-grained-placeholder"
        self.env["GITHUB_TOKEN"] = "fine-grained-placeholder"
        self.target = self.data / "projects/thing.toml"

    def test_dry_run_touches_nothing(self):
        result = self.cli("adopt", str(self.repo), check=0)
        self.assertIn("create PRIVATE GitHub repo 'thing'", result.stdout)
        self.assertIn("dry run", result.stdout)
        self.assertEqual(self.calls("gh"), [])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.git(self.repo, "remote"), "")

    def test_yes_creates_a_private_repo_and_writes_the_manifest(self):
        result = self.cli("adopt", str(self.repo), "--yes", check=0)
        create, view = self.calls("gh")
        self.assertEqual(create["argv"][:3], ["repo", "create", "thing"])
        self.assertIn("--private", create["argv"])
        self.assertFalse({"--public", "--internal"} & set(create["argv"]))
        self.assertEqual(create["tokens"], [])
        self.assertEqual(view["argv"][:2], ["repo", "view"])
        manifest = tomllib.loads(self.target.read_text())
        self.assertEqual(manifest["repo"], "https://github.com/me/thing.git")
        self.assertEqual(manifest["path"], "loose/thing")
        self.assertNotEqual(manifest["archetype"], "stranded")
        self.assertIn("thing.git is private", result.stdout)

    def test_existing_stranded_manifest_keeps_its_curated_fields(self):
        self.write_manifest(name="thing", repo="", path="loose/thing", archetype="stranded", tier="on-demand", overlay=["notes.md"],
                            stack={"compose": "compose.yaml"})
        self.cli("adopt", str(self.repo), "--yes", check=0)
        manifest = tomllib.loads(self.target.read_text())
        self.assertEqual(manifest["overlay"], ["notes.md"])
        self.assertEqual(manifest["tier"], "on-demand")
        self.assertEqual(manifest["stack"], {"compose": "compose.yaml"})
        self.assertEqual(manifest["repo"], "https://github.com/me/thing.git")

    def test_archive_only_writes_a_manifest(self):
        self.cli("adopt", str(self.repo), "--archive", "--yes", check=0)
        self.assertEqual(self.calls("gh"), [])
        manifest = tomllib.loads(self.target.read_text())
        self.assertEqual((manifest["tier"], manifest["archetype"], manifest["repo"]), ("archive", "stranded", ""))

    def test_a_repo_without_commits_can_only_be_archived(self):
        empty = self.root / "loose/empty"
        empty.mkdir(parents=True)
        self.git(empty, "init", "-q")
        self.assertIn("has no commits", self.cli("adopt", str(empty), "--yes", check=2).stderr)
        self.cli("adopt", str(empty), "--archive", "--yes", check=0)
        self.assertEqual(tomllib.loads((self.data / "projects/empty.toml").read_text())["tier"], "archive")

    def test_refusals(self):
        (self.repo / ".env").write_text("A=b\n")
        self.git(self.repo, "add", ".env")
        self.git(self.repo, "commit", "-qm", "oops")
        result = self.cli("adopt", str(self.repo), "--yes", check=2)
        self.assertIn("REFUSED .env", result.stdout)
        self.assertEqual(self.calls("gh"), [])
        with_origin = self.make_repo("acme/has-origin", {"x": "x"})
        self.assertIn("already has origin", self.cli("adopt", str(with_origin), check=2).stderr)
        outside = self.tmp / "outside"
        outside.mkdir()
        self.git(outside, "init", "-q")
        self.assertIn("not under the projects root", self.cli("adopt", str(outside), check=2).stderr)

    def test_history_is_scanned_not_just_the_worktree(self):
        token = fake_tokens()["ghp"]
        (self.repo / "k.txt").write_text(token)
        self.git(self.repo, "add", "k.txt")
        self.git(self.repo, "commit", "-qm", "k")
        self.git(self.repo, "rm", "-q", "--cached", "k.txt")
        result = self.cli("adopt", str(self.repo), "--yes", check=2)
        self.assertRegex(result.stdout, r"REFUSED k\.txt: adds a github token \(commit [0-9a-f]{12}\)")
        self.assertNotIn(token, result.stdout + result.stderr)
        self.assertEqual(self.calls("gh"), [])

    def test_a_failed_adopt_can_be_finished_and_nested_stack_tables_survive(self):
        self.write_manifest(name="thing", repo="", path="loose/thing", archetype="stranded",
                            stack={"compose": "compose.yaml", "ports": {"web": 8080}})
        self.cli("adopt", str(self.repo), "--yes", check=2, env={**self.env, "FAKE_VISIBILITY": "PUBLIC"})
        self.assertNotIn("github.com", self.target.read_text())
        finished = self.cli("adopt", str(self.repo), "--yes", check=0)
        self.assertIn("already exists; check it is PRIVATE", finished.stdout)
        self.assertEqual([call["argv"][1] for call in self.calls("gh")], ["create", "view", "view"])
        manifest = tomllib.loads(self.target.read_text())
        self.assertEqual(manifest["stack"], {"compose": "compose.yaml", "ports": {"web": 8080}})
        self.assertEqual(manifest["repo"], "https://github.com/me/thing.git")
        self.assertIn("already has origin", self.cli("adopt", str(self.repo), check=2).stderr)

    def test_non_private_visibility_is_an_error(self):
        result = self.cli("adopt", str(self.repo), "--yes", check=2, env={**self.env, "FAKE_VISIBILITY": "PUBLIC"})
        self.assertIn("does not report PRIVATE", result.stderr)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
