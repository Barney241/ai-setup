import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "bin" / "ai-setup-project.py"
spec = importlib.util.spec_from_file_location("ai_setup_project", TOOL)
project = importlib.util.module_from_spec(spec)
spec.loader.exec_module(project)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "protocol.file.allow",
    "GIT_CONFIG_VALUE_0": "always",
    "GIT_CONFIG_KEY_1": "init.defaultBranch",
    "GIT_CONFIG_VALUE_1": "main",
}
FLEET = """owners = ["acme"]

[[hosts]]
name = "host-a"
os = "linux"

[[hosts]]
name = "host-b"
os = "linux"
ssh = "me@host-b"

[[hosts]]
name = "laptop"
os = "macos"
"""
SECRET_VALUE = "v4lue-" + "that-must-never-print-9Qx"


def fake_tokens():
    return {
        "sk": "sk-" + "proj" + "A1b2C3d4E5f6G7h8I9j0",
        "ghp": "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8",
        "aws": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
        "slack": "xo" + "xb-" + "1234567890-abcdefgh",
        "pem": "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----",
        "entropy": "".join(["Q7xK2mP9vL4n", "R8sT1wY6zB3c", "D5fG0hJqWe"]),
    }


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ai-setup-project-test-"))
        self.root = self.tmp / "Projects"
        self.data = self.tmp / "private"
        self.remotes = self.tmp / "remotes"
        for folder in (self.root, self.data, self.remotes):
            folder.mkdir()
        (self.data / "fleet.toml").write_text(FLEET)
        self.env = {
            **{k: v for k, v in os.environ.items() if k not in ("AGENT_VAULT_BROKER", "CLAUDECODE")},
            **GIT_ENV,
            "AI_SETUP_PROJECTS_ROOT": str(self.root),
            "AI_SETUP_PROJECTS_DIR": str(self.data),
            "AI_SETUP_HOST": "host-a",
        }
        self.saved_env = dict(os.environ)
        os.environ.update({k: v for k, v in self.env.items() if k.startswith(("GIT_", "AI_SETUP_"))})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        subprocess.run(["rm", "-rf", str(self.tmp)], check=True)

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], env=self.env, check=True, capture_output=True, text=True).stdout

    def make_repo(self, rel, files, origin="https://github.com/acme/{name}.git", ignore=""):
        repo = self.root / rel
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q")
        for name, content in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        if ignore:
            (repo / ".gitignore").write_text(ignore)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "init", "--allow-empty")
        if origin:
            self.git(repo, "remote", "add", "origin", origin.format(name=repo.name))
        return repo

    def cli(self, *args, check=None, env=None):
        result = subprocess.run(
            [sys.executable, str(TOOL), *args], env=env or self.env, capture_output=True, text=True
        )
        if check is not None:
            self.assertEqual(result.returncode, check, result.stdout + result.stderr)
        return result

    def write_manifest(self, **fields):
        fields.setdefault("branch", "main")
        fields.setdefault("tier", "active")
        fields.setdefault("archetype", "plain")
        (self.data / "projects").mkdir(exist_ok=True)
        (self.data / "projects" / f"{fields['name']}.toml").write_text(project.to_toml(fields))

    def make_remote(self, name, files, ignore=""):
        work = self.remotes / f"{name}-work"
        work.mkdir()
        self.git(work, "init", "-q")
        for rel, content in files.items():
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_text(content)
        if ignore:
            (work / ".gitignore").write_text(ignore)
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", "init")
        bare = self.remotes / f"{name}.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], env=self.env, check=True)
        return bare, work


class ArchetypeTest(Fixture):
    def draft(self, repo):
        fleet = project.load_fleet(self.data)
        manifest, _ = project.draft_manifest(repo, self.root, fleet, repo.name.lower())
        return manifest

    def test_every_archetype(self):
        cases = {
            "nix-direnv": self.make_repo("acme/nix", {"flake.nix": "{}", ".envrc": "use flake\n", "Tiltfile": "", ".gitmodules": ""}),
            "node": self.make_repo("acme/web", {"package.json": "{}", "package-lock.json": "{}", ".npmrc": "//npm.pkg/:_authToken=${NPM_TOKEN}\n"}),
            "mobile": self.make_repo("acme/ios", {"App.xcodeproj/project.pbxproj": "", ".gitattributes": "*.png filter=lfs diff=lfs merge=lfs -text\n"}),
            "infra": self.make_repo("acme/platform", {"main.tf": "", "README.md": ""}),
            "compose": self.make_repo("acme/pb", {"docker-compose.yml": "", "server/pb_data/data.db": "x"}, ignore="pb_data/\n"),
            "host-bound": self.make_repo("host-a-containers", {"compose/x.yml": ""}),
            "stranded": self.make_repo("scratch/lonely", {"go.mod": ""}, origin=None),
            "upstream": self.make_repo("forks/thing", {"go.mod": ""}, origin="git@github.com:someone/{name}.git"),
            "plain": self.make_repo("acme/cli", {"go.mod": ""}),
        }
        for archetype, repo in cases.items():
            with self.subTest(archetype=archetype):
                self.assertEqual(self.draft(repo)["archetype"], archetype)
        self.assertTrue(self.draft(cases["nix-direnv"])["submodules"])
        self.assertEqual(self.draft(cases["nix-direnv"])["setup"], ["direnv allow", "direnv exec . true"])
        node = self.draft(cases["node"])
        self.assertEqual(node["setup"], ["npm ci"])
        self.assertIn("NPM_TOKEN", node["secrets"])
        mobile = self.draft(cases["mobile"])
        self.assertEqual(mobile["hosts"], ["laptop"])
        self.assertTrue(mobile["lfs"])
        self.assertEqual(self.draft(cases["compose"])["data"], ["server/pb_data"])
        self.assertEqual(self.draft(cases["host-bound"])["hosts"], ["host-a"])
        stranded = self.draft(cases["stranded"])
        self.assertEqual((stranded["repo"], stranded["tier"]), ("", "on-demand"))
        upstream = self.draft(cases["upstream"])
        self.assertEqual(upstream["tier"], "archive")
        self.assertEqual(upstream["repo"], "https://github.com/someone/thing.git")

    def test_overlay_and_secret_names_are_drafted_without_values(self):
        repo = self.make_repo(
            "acme/app",
            {"go.mod": ""},
            ignore=".env\n.claude/settings.local.json\nnode_modules/\nTASKS.md\nempty.txt\n",
        )
        (repo / ".env").write_text(f"export API_KEY={SECRET_VALUE}\n# COMMENT=x\nDB_URL = postgres://u:{SECRET_VALUE}@h/db\n")
        (repo / ".claude").mkdir()
        (repo / ".claude/settings.local.json").write_text("{}")
        (repo / "TASKS.md").write_text("todo")
        (repo / "empty.txt").write_text("")
        (repo / "node_modules/x").mkdir(parents=True)
        (repo / "node_modules/x/index.js").write_text("x")
        manifest = self.draft(repo)
        self.assertEqual(manifest["secrets"], ["API_KEY", "DB_URL"])
        self.assertEqual(manifest["overlay"], [".claude/**", "TASKS.md"])
        result = self.cli("scan", "-v", check=0)
        self.assertNotIn(SECRET_VALUE, result.stdout + result.stderr)
        self.assertIn('secrets = ["API_KEY", "DB_URL"]', result.stdout)

    def test_scan_skips_worktrees_node_modules_and_excluded_dirs(self):
        self.make_repo("acme/keep", {"go.mod": ""})
        for rel in ("acme/keep-worktrees/x", "acme/.worktrees/y", "node_modules/z", "claude-code/w", "shannon/repos/v"):
            self.make_repo(rel, {"go.mod": ""})
        found = [p.relative_to(self.root).as_posix() for p in project.discover_repos(self.root)]
        self.assertEqual(found, ["acme/keep"])

    def test_duplicate_and_generic_names(self):
        repos = [self.root / "a/tool", self.root / "b/tool", self.root / "svc/src"]
        self.assertEqual(project.project_names(repos, self.root), ["a-tool", "b-tool", "svc-src"])


class ScanWriteTest(Fixture):
    def test_write_never_overwrites(self):
        self.make_repo("acme/api", {"flake.nix": "{}", ".envrc": "use flake\n"})
        self.cli("scan", check=0)
        self.assertFalse((self.data / "projects").exists())
        self.cli("scan", "--write", check=0)
        target = self.data / "projects" / "api.toml"
        manifest = project.load_manifest(target)
        self.assertEqual((manifest["path"], manifest["archetype"]), ("acme/api", "nix-direnv"))
        self.assertTrue((self.data / "overlays").is_dir() and (self.data / "services").is_dir())
        target.write_text(target.read_text().replace('tier = "active"', 'tier = "on-demand"'))
        edited = target.read_text()
        result = self.cli("scan", "--write", check=0)
        self.assertEqual(target.read_text(), edited)
        self.assertIn("1 existed, left untouched", result.stdout)


class ValidationTest(Fixture):
    def test_unknown_key_is_loud_but_stack_passes_through(self):
        folder = self.data / "projects"
        folder.mkdir()
        (folder / "x.toml").write_text('name = "x"\nrepo = "r"\npath = "x"\ncolour = "red"\n[stack]\nanything = 1\n')
        result = self.cli("up", "x", check=2)
        self.assertIn("unknown key 'colour'", result.stderr)
        (folder / "x.toml").write_text('name = "x"\nrepo = "r"\npath = "x"\n[stack]\nanything = 1\nnested = { a = 1 }\n')
        self.assertEqual(project.load_manifest(folder / "x.toml")["stack"]["anything"], 1)

    def test_bad_values(self):
        for body, message in (
            ('name = "y"\nrepo = "r"\npath = "x"\n', "must match the file name"),
            ('name = "x"\nrepo = "r"\npath = "x"\ntier = "hot"\n', "tier must be"),
            ('name = "x"\npath = "x"\n', "missing 'repo'"),
            ('name = "x"\nrepo = "r"\npath = "../x"\n', "relative to the projects root"),
            ('name = "x"\nrepo = "r"\npath = "x"\nhosts = "a"\n', "'hosts' must be list"),
        ):
            with self.subTest(message=message):
                file = self.tmp / "x.toml"
                file.write_text(body)
                with self.assertRaisesRegex(project.ProjectError, message):
                    project.load_manifest(file)

    def test_broken_fleet_file_is_a_clean_error(self):
        (self.data / "fleet.toml").write_text("owners = [\n")
        result = self.cli("status", check=2)
        self.assertIn("fleet.toml", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_shipped_examples_are_valid(self):
        examples = REPO / "docs" / "projects" / "examples"
        self.assertTrue(project.load_fleet(examples)["hosts"])
        manifests = project.load_manifests(examples)
        self.assertEqual(sorted(manifests), ["acme-api", "host-a-containers"])


class UpTest(Fixture):
    def setUp(self):
        super().setUp()
        sub_bare, _ = self.make_remote("lib", {"lib.txt": "lib"})
        bare, work = self.make_remote("app", {"app.txt": "app"}, ignore=".claude/settings.local.json\n.env\n")
        self.git(work, "submodule", "add", "-q", str(sub_bare), "vendor-lib")
        self.git(work, "commit", "-qm", "submodule")
        self.git(work, "push", "-q", str(bare), "HEAD:main")
        (self.data / "overlays/app/.claude").mkdir(parents=True)
        (self.data / "overlays/app/.claude/settings.local.json").write_text('{"local": true}')
        self.write_manifest(
            name="app",
            repo=str(bare),
            path="acme/app",
            submodules=True,
            overlay=[".claude/settings.local.json"],
            setup=['echo ran >> "$(git rev-parse --git-dir)/setup-count"'],
            secrets=["APP_TOKEN", "PRESENT_TOKEN"],
            t3=True,
        )
        self.dest = self.root / "acme/app"

    def test_up_is_idempotent(self):
        env = {**self.env, "PRESENT_TOKEN": "x"}
        first = self.cli("up", "app", check=0, env=env)
        self.assertIn("clone", first.stdout)
        self.assertEqual((self.dest / "vendor-lib/lib.txt").read_text(), "lib")
        self.assertEqual((self.dest / ".claude/settings.local.json").read_text(), '{"local": true}')
        self.assertIn("overlay: applied .claude/settings.local.json", first.stdout)
        self.assertIn("missing secrets APP_TOKEN", first.stderr)
        self.assertNotIn("PRESENT_TOKEN", first.stderr)
        self.assertIn("t3_project_create", first.stdout)
        second = self.cli("up", "app", check=0, env=env)
        self.assertIn("checkout present", second.stdout)
        self.assertNotIn("overlay: applied", second.stdout)
        self.assertIn("setup: up to date", second.stdout)
        self.assertEqual((self.dest / ".git/setup-count").read_text(), "ran\n")
        self.assertEqual(self.git(self.dest, "status", "--porcelain"), "")
        self.cli("up", "app", "--setup", check=0, env=env)
        self.assertEqual((self.dest / ".git/setup-count").read_text(), "ran\nran\n")

    def test_secret_present_in_env_file_is_not_missing(self):
        self.cli("up", "app", check=0)
        (self.dest / ".env").write_text(f"APP_TOKEN={SECRET_VALUE}\nPRESENT_TOKEN={SECRET_VALUE}\n")
        result = self.cli("up", "app", check=0)
        self.assertNotIn("missing secrets", result.stderr)
        self.assertNotIn(SECRET_VALUE, result.stdout + result.stderr)

    def test_overlay_is_never_written_through_a_symlink(self):
        self.cli("up", "app", check=0)
        outside = self.tmp / "outside"
        outside.mkdir()
        shutil.rmtree(self.dest / ".claude")
        (self.dest / ".claude").symlink_to(outside)
        result = self.cli("up", "app", check=0)
        self.assertIn("through a symlink; not applied", result.stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_overlay_never_overwrites_local_changes(self):
        self.cli("up", "app", check=0)
        (self.dest / ".claude/settings.local.json").write_text('{"mine": 1}')
        result = self.cli("up", "app", check=0)
        self.assertIn("differs from the private overlay", result.stderr)
        self.assertEqual((self.dest / ".claude/settings.local.json").read_text(), '{"mine": 1}')

    def test_host_config_install_runs_on_every_up_and_failures_only_warn(self):
        self.cli("up", "app", check=0)
        script_dir = self.data / "host-config/app"
        script_dir.mkdir(parents=True)
        (script_dir / "token-refs.env").write_text("APP_TOKEN=vault://app/app-token\n")
        marker = self.tmp / "installed"
        (script_dir / "install.sh").write_text(f'cp token-refs.env "{marker}"\n')
        first = self.cli("up", "app", check=0)
        self.assertIn("host-config: installed (app)", first.stdout)
        self.assertEqual(marker.read_text(), "APP_TOKEN=vault://app/app-token\n")
        marker.unlink()
        self.cli("up", "app", check=0)
        self.assertTrue(marker.exists())
        (script_dir / "install.sh").write_text('echo "target is a symlink; refusing" >&2\nexit 3\n')
        failed = self.cli("up", "app", check=0)
        self.assertIn("host-config install failed (target is a symlink; refusing)", failed.stderr)
        self.assertIn("from your own shell", failed.stderr)

    def test_hosts_and_tiers_are_respected(self):
        self.write_manifest(name="maconly", repo="r", path="m", hosts=["macos"])
        self.write_manifest(name="old", repo="r", path="o", tier="archive")
        self.write_manifest(name="later", repo="r", path="l", tier="on-demand")
        self.assertIn("not host-a", self.cli("up", "maconly", check=2).stderr)
        self.assertIn("archived", self.cli("up", "old", check=2).stderr)
        result = self.cli("up", "--all", check=0)
        self.assertIn("1 active project(s)", result.stdout)
        for name in ("maconly", "old", "later"):
            self.assertNotIn(f"{name} ->", result.stdout)
        self.assertFalse((self.root / "m").exists())

    def test_data_is_opt_in_and_uses_rsync_from_a_fleet_host(self):
        self.write_manifest(name="pb", repo=str(self.remotes / "app.git"), path="acme/pb", data=["pb_data"])
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        log = self.tmp / "rsync.log"
        (bin_dir / "rsync").write_text(f'#!/bin/sh\necho "$@" >> {log}\n')
        (bin_dir / "rsync").chmod(0o755)
        env = {**self.env, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        self.cli("up", "pb", check=0, env=env)
        self.assertFalse(log.exists())
        self.assertIn("--from", self.cli("up", "pb", "--data", check=1, env=env).stderr)
        self.cli("up", "pb", "--data", "--from", "host-b", check=0, env=env)
        self.assertEqual(log.read_text().split(), ["-a", "me@host-b:Projects/acme/pb/pb_data/", f"{self.root}/acme/pb/pb_data/"])

    def test_stranded_project_cannot_be_cloned(self):
        self.write_manifest(name="lonely", repo="", path="x/lonely", archetype="stranded")
        self.assertIn("no origin", self.cli("up", "lonely", check=1).stderr)


class WriteGuardTest(Fixture):
    DENY = ".env.local\n.envrc\n# hooks\ndev_tools/mcp/with-env.sh\nsecrets/**\n../outside\n/etc/passwd\n*.env\n"

    def setUp(self):
        super().setUp()
        bare, _ = self.make_remote("app", {"app.txt": "app"})
        self.write_manifest(name="app", repo=str(bare), path="acme/app")
        (self.data / "host-config/app").mkdir(parents=True)
        (self.data / "host-config/app/claude-deny-write").write_text(self.DENY)
        self.dest = self.root / "acme/app"
        self.settings = self.dest / ".claude/settings.local.json"
        self.env = {**self.env, "XDG_CONFIG_HOME": str(self.tmp / "xdg")}

    def test_up_denies_listed_paths_relative_to_each_worktree(self):
        result = self.cli("up", "app", check=0)
        self.assertIn("write guard: agents cannot write .env.local, .envrc, dev_tools/mcp/with-env.sh, secrets/**", result.stdout)
        for bad in ("../outside", "/etc/passwd", "*.env"):
            self.assertIn(f"entry '{bad}' skipped", result.stderr)
        settings = json.loads(self.settings.read_text())
        self.assertEqual(settings["permissions"]["deny"], [
            "Edit(/.env.local)", "Edit(/.envrc)", "Edit(/dev_tools/mcp/with-env.sh)", "Edit(/secrets/**)",
            "Edit(/.claude/settings.local.json)",
        ])
        self.assertEqual(settings["sandbox"]["filesystem"]["denyWrite"], [
            "./.env.local", "./.envrc", "./dev_tools/mcp/with-env.sh", "./secrets/**",
        ])
        self.assertIn("write guard: in place (4 paths)", self.cli("up", "app", check=0).stdout)

    def test_existing_entries_are_kept_and_nothing_shows_in_git_status(self):
        self.cli("up", "app", check=0)
        self.settings.write_text(json.dumps({
            "permissions": {"allow": ["Bash(make *)"], "deny": ["Bash(rm *)", "Edit(/.envrc)"]},
            "sandbox": {"filesystem": {"denyWrite": ["~/secret"]}},
        }))
        self.settings.chmod(0o600)
        self.cli("guard", "app", check=0)
        settings = json.loads(self.settings.read_text())
        self.assertEqual(settings["permissions"]["allow"], ["Bash(make *)"])
        self.assertEqual(settings["permissions"]["deny"][:2], ["Bash(rm *)", "Edit(/.envrc)"])
        self.assertEqual(settings["permissions"]["deny"].count("Edit(/.envrc)"), 1)
        self.assertEqual(settings["sandbox"]["filesystem"]["denyWrite"][0], "~/secret")
        self.assertEqual(self.settings.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.git(self.dest, "status", "--porcelain"), "")
        self.assertIn("/.claude/settings.local.json", (self.dest / ".git/info/exclude").read_text())
        self.cli("guard", "--all", check=0)
        self.assertEqual((self.dest / ".git/info/exclude").read_text().count("settings.local.json"), 1)

    def test_tracked_symlinked_or_broken_settings_are_left_alone(self):
        self.cli("up", "app", check=0)
        self.settings.write_text("{not json")
        self.assertIn("write guard not applied", self.cli("guard", "app", check=0).stderr)
        self.assertEqual(self.settings.read_text(), "{not json")
        self.settings.write_text("{}")
        self.git(self.dest, "add", "-f", ".claude/settings.local.json")
        self.assertIn("tracked by git; write guard not applied", self.cli("guard", "app", check=0).stderr)
        self.assertEqual(self.settings.read_text(), "{}")
        self.git(self.dest, "rm", "-q", "--cached", ".claude/settings.local.json")
        shutil.rmtree(self.dest / ".claude")
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.dest / ".claude").symlink_to(outside)
        self.assertIn("through a symlink", self.cli("guard", "app", check=0).stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_projects_without_a_deny_list_are_untouched(self):
        (self.data / "host-config/app/claude-deny-write").unlink()
        result = self.cli("up", "app", check=0)
        self.assertNotIn("write guard", result.stdout + result.stderr)
        self.assertFalse(self.settings.exists())
        self.assertNotIn("app ->", self.cli("guard", "--all", check=0).stdout)


class VaultTest(Fixture):
    LISTING = '{"namespace": "app", "credentials": [{"ref": "vault://app/app-token"}], "databases": [{"ref": "vault://app/postgres/main"}]}'

    def setUp(self):
        super().setUp()
        refs = "# comment\nAPP_TOKEN=vault://app/app-token\nDB_DSN=vault://app/postgres/main\nUNLISTED_KEY=vault://app/unlisted\n"
        bare, _ = self.make_remote("app", {"dev/refs.env": refs})
        self.write_manifest(
            name="app",
            repo=str(bare),
            path="acme/app",
            secrets=["APP_TOKEN", "DB_DSN", "UNLISTED_KEY", "PLAIN_KEY"],
            vault={"refs": "dev/refs.env"},
        )
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.config = self.tmp / "config"
        self.token = self.config / "agent-vault/app.token"
        self.token.parent.mkdir(parents=True)
        self.token.write_text(SECRET_VALUE)
        self.argv_log = self.tmp / "argv"
        self.fake_vault(f"printf '%s' '{self.LISTING}'")
        self.vault_env = {
            **self.env,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(self.config),
            "AGENT_VAULT_ADDR": "vault.example.test:14322",
        }

    def fake_vault(self, body):
        script = self.bin / "agent-vault"
        script.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{self.argv_log}"\n{body}\n')
        script.chmod(0o755)

    def missing_line(self, result):
        return next(line for line in result.stderr.splitlines() if "missing secrets" in line)

    def test_only_refs_the_vault_lists_count_as_provided(self):
        result = self.cli("up", "app", check=0, env=self.vault_env)
        missing = self.missing_line(result)
        self.assertIn("UNLISTED_KEY", missing)
        self.assertIn("PLAIN_KEY", missing)
        self.assertNotIn("APP_TOKEN", missing)
        self.assertNotIn("DB_DSN", missing)
        self.assertEqual(self.argv_log.read_text().split(), ["agent", "status", "--json", "--token-file", str(self.token)])
        self.assertNotIn(SECRET_VALUE, result.stdout + result.stderr + self.argv_log.read_text())

    def test_without_a_token_every_name_stays_missing_and_says_why(self):
        self.token.unlink()
        result = self.cli("up", "app", check=0, env=self.vault_env)
        self.assertIn("vault refs not checked (no agent token at", result.stderr)
        self.assertIn("APP_TOKEN", self.missing_line(result))
        self.assertFalse(self.argv_log.exists())

    def test_without_an_address_the_vault_is_not_asked(self):
        env = {key: value for key, value in self.vault_env.items() if key != "AGENT_VAULT_ADDR"}
        result = self.cli("up", "app", check=0, env=env)
        self.assertIn("AGENT_VAULT_ADDR is not set", result.stderr)
        self.assertFalse(self.argv_log.exists())

    def test_a_failing_vault_is_reported_not_fatal(self):
        self.fake_vault("echo 'agent-vault: 401 token rejected' >&2; exit 3")
        result = self.cli("up", "app", check=0, env=self.vault_env)
        self.assertIn("agent-vault status failed: agent-vault: 401 token rejected", result.stderr)
        self.assertIn("DB_DSN", self.missing_line(result))

    def test_a_token_path_in_the_manifest_wins(self):
        other = self.tmp / "elsewhere.token"
        other.write_text(SECRET_VALUE)
        manifest = project.load_manifest(self.data / "projects/app.toml")
        manifest["vault"]["token"] = str(other)
        self.write_manifest(**manifest)
        self.cli("up", "app", check=0, env=self.vault_env)
        self.assertIn(str(other), self.argv_log.read_text())

    def test_vault_table_is_validated_and_round_trips(self):
        manifest = project.load_manifest(self.data / "projects/app.toml")
        self.assertEqual(manifest["vault"], {"refs": "dev/refs.env"})
        project.validate_manifest({**manifest, "vault": {"namespace": "app-ns"}}, "app.toml")
        for vault, problem in (
            ({}, "needs 'refs'"),
            ({"refs": "../x"}, "must stay inside"),
            ({"refs": "a", "extra": "b"}, "unknown key 'extra'"),
            ({"namespace": "App/x"}, "namespace must be"),
        ):
            with self.assertRaisesRegex(project.ProjectError, problem):
                project.validate_manifest({**manifest, "vault": vault}, "app.toml")

    def use_namespace(self, namespace):
        manifest = project.load_manifest(self.data / "projects/app.toml")
        manifest["vault"]["namespace"] = namespace
        self.write_manifest(**manifest)

    def test_a_namespace_without_refs_leaves_every_name_missing(self):
        manifest = project.load_manifest(self.data / "projects/app.toml")
        manifest["vault"] = {"namespace": "app-ns"}
        self.write_manifest(**manifest)
        result = self.cli("up", "app", check=0, env=self.vault_env)
        missing = self.missing_line(result)
        for name in manifest["secrets"]:
            self.assertIn(name, missing)
        self.assertFalse(self.argv_log.exists())
        self.assertIn('namespace = "app-ns"', self.broker_config().read_text())

    def test_the_token_file_follows_the_namespace(self):
        self.use_namespace("app-ns")
        self.token.rename(self.token.with_name("app-ns.token"))
        self.fake_vault("printf '%s' '" + self.LISTING.replace('"app"', '"app-ns"') + "'")
        self.cli("up", "app", check=0, env=self.vault_env)
        self.assertIn("app-ns.token", self.argv_log.read_text())

    def test_without_a_token_the_broker_is_asked_without_one(self):
        self.token.unlink()
        env = {**self.vault_env, "AGENT_VAULT_BROKER": "127.0.0.1:14500"}
        result = self.cli("up", "app", check=0, env=env)
        self.assertEqual(self.argv_log.read_text().split(), ["agent", "status", "--json"])
        self.assertNotIn("APP_TOKEN", self.missing_line(result))

    def test_a_broker_serving_another_namespace_is_not_trusted(self):
        self.token.unlink()
        self.fake_vault("printf '%s' '" + self.LISTING.replace('"app"', '"other"') + "'")
        env = {**self.vault_env, "AGENT_VAULT_BROKER": "127.0.0.1:14500"}
        result = self.cli("up", "app", check=0, env=env)
        self.assertIn("answered for namespace 'other', not 'app'", result.stderr)
        self.assertIn("APP_TOKEN", self.missing_line(result))

    def broker_config(self):
        return self.config / "agent-vault/broker.toml"

    def test_up_maps_the_checkout_to_its_namespace_for_the_broker(self):
        self.cli("up", "app", check=0, env=self.vault_env)
        config = tomllib.loads(self.broker_config().read_text())
        dest = str((self.root / "acme/app").resolve())
        self.assertEqual(config, {"project": [{"dir": dest, "namespace": "app"}]})
        self.assertEqual(stat.S_IMODE(self.broker_config().stat().st_mode), 0o600)
        again = self.cli("up", "app", check=0, env=self.vault_env)
        self.assertIn("in place", again.stdout)

    def test_broker_mapping_keeps_other_entries_and_replaces_its_own(self):
        dest = str((self.root / "acme/app").resolve())
        self.broker_config().write_text(
            'vault = "vault.example.test:14322"\nallow_exe = ["/opt/agent"]\n\n'
            '[[project]]\ndir = "/elsewhere/other"\nnamespace = "other"\n\n'
            f'[[project]]\ndir = "{dest}"\nnamespace = "stale"\n'
        )
        self.use_namespace("app-ns")
        self.cli("up", "app", check=0, env=self.vault_env)
        config = tomllib.loads(self.broker_config().read_text())
        self.assertEqual(config["vault"], "vault.example.test:14322")
        self.assertEqual(config["allow_exe"], ["/opt/agent"])
        self.assertEqual(config["project"], [
            {"dir": "/elsewhere/other", "namespace": "other"},
            {"dir": dest, "namespace": "app-ns"},
        ])

    def test_broker_command_maps_without_running_setup(self):
        self.cli("up", "app", check=0, env=self.vault_env)
        self.broker_config().unlink()
        result = self.cli("broker", "--all", check=0, env=self.vault_env)
        self.assertIn("app ->", result.stdout)
        self.assertIn('namespace = "app"', self.broker_config().read_text())

    def test_an_unwritable_broker_config_warns_with_the_command_to_run(self):
        self.broker_config().parent.chmod(0o500)
        try:
            result = self.cli("up", "app", check=0, env=self.vault_env)
        finally:
            self.broker_config().parent.chmod(0o700)
        self.assertIn("run 'ai-setup project broker app' from your own shell", result.stderr)


class BrokerCheckTest(Fixture):
    BROKER = "127.0.0.1:14500"

    def setUp(self):
        super().setUp()
        self.write_manifest(name="app", repo="https://github.com/acme/app.git", path="acme/app", vault={"namespace": "app-ns"})
        self.write_manifest(name="plain", repo="https://github.com/acme/plain.git", path="acme/plain")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.config = self.tmp / "config"
        self.argv_log = self.tmp / "argv"
        self.check_env = {
            **{key: value for key, value in self.env.items() if key not in ("CLAUDECODE", "XDG_CONFIG_HOME")},
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_CONFIG_HOME": str(self.config),
            "AGENT_VAULT_BROKER": self.BROKER,
        }

    def answer(self, body):
        script = self.bin / "agent-vault"
        script.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" > "{self.argv_log}"\n{body}\n')
        script.chmod(0o755)

    def answer_line(self, route, broker=BROKER, namespace="app-ns"):
        self.answer(f"printf '%s\\n' 'OK broker {broker} namespace {namespace} {route}'")

    def check(self, *extra, code, env=None):
        result = self.cli("broker", *extra, env=env or self.check_env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def assert_no_writes(self):
        self.assertFalse((self.config / "agent-vault").exists())
        self.assertFalse((self.root / "acme").exists())

    def test_session_requires_manifest_namespace_and_preserves_provider_arguments(self):
        self.answer("exit 17")
        for provider in ("codex", "agy"):
            result = self.cli("session", "app", provider, "--", "a b", env=self.check_env)
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertEqual(self.argv_log.read_text().strip(),
                             f"agent session --expect-namespace app-ns -- {provider} -- a b")
        self.argv_log.unlink()
        self.cli("session", "plain", "codex", check=2, env=self.check_env)
        self.assertFalse(self.argv_log.exists())
        self.assert_no_writes()

    def test_direct_and_proxied_answers_pass_without_a_checkout_or_claude(self):
        for route, shown in (
            ("(directly)", "directly"),
            ("(through the outer proxy proxy.internal:3128)", "through the outer proxy proxy.internal:3128"),
            ("(through the outer proxy 10.0.0.1:8080)", "through the outer proxy 10.0.0.1:8080"),
            ("(through the outer proxy [::1]:3128)", "through the outer proxy [::1]:3128"),
            ("(through the outer proxy [2001:db8::1]:65535)", "through the outer proxy [2001:db8::1]:65535"),
        ):
            with self.subTest(route=route):
                self.answer_line(route)
                result = self.check("app", "--check", code=0)
                self.assertIn(f"{self.BROKER} serves namespace app-ns {shown}", result.stdout)
                self.assertEqual(self.argv_log.read_text().split(), ["agent", "broker", "--self-test", "--expect-namespace=app-ns"])
        self.assert_no_writes()

    def test_malformed_proxy_authorities_are_rejected(self):
        for authority in (
            "proxy.internal", "proxy.internal:", "proxy.internal:0", "proxy.internal:65536", "proxy.internal:08",
            "proxy.internal:3128/path", "http://proxy.internal:3128", "user@proxy:3128", "-proxy:3128",
            "::1:3128", "[::1]", "[::1]:3128/x", "[fe80::1%eth0]:3128", "[not-ip]:3128", "999.1.1.1:3128",
            "1.2.3:3128", "proxy_host:3128", "proxy..internal:3128",
        ):
            with self.subTest(authority=authority):
                self.answer_line(f"(through the outer proxy {authority})")
                result = self.check("app", "--check", code=2)
                self.assertIn("unexpected answer from agent-vault (output withheld)", result.stderr)
                self.assertNotIn(authority, result.stdout + result.stderr)

    def test_unexpected_output_is_rejected_and_never_relayed(self):
        leak = SECRET_VALUE
        cases = {
            "wrong namespace": f"printf 'OK broker {self.BROKER} namespace other (directly)\\n'",
            "wrong broker": "printf 'OK broker 127.0.0.1:1 namespace app-ns (directly)\\n'",
            "two lines": f"printf 'OK broker {self.BROKER} namespace app-ns (directly)\\n{leak}\\n'",
            "carriage return": f"printf 'OK broker {self.BROKER} namespace app-ns (directly)\\r\\n'",
            "trailing text": f"printf 'OK broker {self.BROKER} namespace app-ns (directly) {leak}\\n'",
            "empty": "true",
            "not utf-8": "printf '\\377\\n'",
            "unknown route": f"printf 'OK broker {self.BROKER} namespace app-ns (via {leak})\\n'",
        }
        for label, body in cases.items():
            with self.subTest(label):
                self.answer(body)
                result = self.check("app", "--check", code=2)
                self.assertIn("unexpected answer from agent-vault (output withheld)", result.stderr)
                self.assertNotIn(leak, result.stdout + result.stderr)

    def test_failures_and_stderr_are_sanitized(self):
        ok = f"printf 'OK broker {self.BROKER} namespace app-ns (directly)\\n'"
        for body, reason in (
            (f"echo '{SECRET_VALUE}' >&2; exit 3", "exited 3 (output withheld)"),
            (f"echo '{SECRET_VALUE}'; exit 1", "exited 1 (output withheld)"),
            (f"{ok}; echo '{SECRET_VALUE}' >&2", "wrote to stderr (output withheld)"),
        ):
            with self.subTest(reason):
                self.answer(body)
                result = self.check("app", "--check", code=2)
                self.assertIn(reason, result.stderr)
                self.assertNotIn(SECRET_VALUE, result.stdout + result.stderr)

    def test_missing_prerequisites_and_bad_selection_are_errors(self):
        self.answer_line("(directly)")
        no_broker = {key: value for key, value in self.check_env.items() if key != "AGENT_VAULT_BROKER"}
        no_binary = {**self.check_env, "PATH": "/nonexistent"}
        for extra, env, reason in (
            (("app", "--check"), no_broker, "AGENT_VAULT_BROKER is not set"),
            (("app", "--check"), no_binary, "agent-vault is not installed"),
            (("--all", "--check"), None, "not --all"),
            (("app", "--all", "--check"), None, "not --all"),
            (("--check",), None, "needs a project name"),
            (("ghost", "--check"), None, "no manifest named 'ghost'"),
            (("plain", "--check"), None, "plain has no [vault] table"),
        ):
            with self.subTest(extra=extra, reason=reason):
                result = self.check(*extra, code=2, env=env)
                self.assertIn(reason, result.stderr)
        self.assertFalse(self.argv_log.exists())
        self.assert_no_writes()

    def test_timeout_and_os_errors_are_sanitized_project_errors(self):
        manifest = {"name": "app", "vault": {"namespace": "app-ns"}}
        self.answer_line("(directly)")
        os.environ.update({"PATH": self.check_env["PATH"], "AGENT_VAULT_BROKER": self.BROKER})
        seen = []

        def timeout(command, **kwargs):
            seen.append(kwargs)
            raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=SECRET_VALUE.encode())

        def broken(command, **kwargs):
            raise PermissionError(13, SECRET_VALUE)

        for fake, reason in ((timeout, "no answer within 50s"), (broken, "could not be run")):
            with self.subTest(reason), mock.patch.object(project.subprocess, "run", fake):
                with self.assertRaises(project.ProjectError) as caught:
                    project.broker_check(manifest)
                self.assertIn(reason, str(caught.exception))
                self.assertNotIn(SECRET_VALUE, str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(seen, [{"capture_output": True, "timeout": 50}])

    def test_named_mapping_runs_the_pinned_check_in_claude_and_only_warns(self):
        (self.root / "acme/app/.git").mkdir(parents=True)
        claude = {**self.check_env, "CLAUDECODE": "1"}
        self.answer_line("(directly)")
        result = self.check("app", code=0, env=claude)
        self.assertIn("vault broker check:", result.stdout)
        self.assertIn("--expect-namespace=app-ns", self.argv_log.read_text())
        self.answer(f"echo '{SECRET_VALUE}' >&2; exit 4")
        result = self.check("app", code=0, env=claude)
        self.assertIn("exited 4 (output withheld)", result.stderr)
        self.assertNotIn(SECRET_VALUE, result.stdout + result.stderr)

    def test_mapping_all_never_runs_an_unpinned_check(self):
        (self.root / "acme/app/.git").mkdir(parents=True)
        self.answer_line("(directly)")
        result = self.check("--all", code=0, env={**self.check_env, "CLAUDECODE": "1"})
        self.assertIn("broker <name> --check", result.stdout)
        self.assertFalse(self.argv_log.exists())

    def test_named_mapping_outside_claude_points_at_the_check(self):
        (self.root / "acme/app/.git").mkdir(parents=True)
        self.answer_line("(directly)")
        result = self.check("app", code=0)
        self.assertIn("'ai-setup project broker app --check'", result.stdout)
        self.assertFalse(self.argv_log.exists())


class CaptureTest(Fixture):
    def setUp(self):
        super().setUp()
        self.git(self.data, "init", "-q")
        self.git(self.data, "commit", "-qm", "init", "--allow-empty")
        self.repo = self.make_repo("acme/app", {"go.mod": ""}, ignore="conf/\n")
        self.write_manifest(name="app", repo="https://github.com/acme/app.git", path="acme/app", overlay=["conf/**"])
        self.conf = self.repo / "conf"
        self.conf.mkdir()

    def test_refuses_secret_names_and_content(self):
        tokens = fake_tokens()
        refused = {
            ".env.local": "A=b\n",
            "server.pem": "x",
            "tls.key": "x",
            "id_ed25519": "x",
            "aws_credentials.json": "{}",
            "client-secret.yaml": "x",
            "openai.yaml": f"key: {tokens['sk']}\n",
            "gh.yaml": f"token: {tokens['ghp']}\n",
            "aws.yaml": f"id: {tokens['aws']}\n",
            "slack.yaml": f"bot: {tokens['slack']}\n",
            "cert.txt": tokens["pem"] + "\n",
            "random.yaml": f"value: {tokens['entropy']}\n",
            "npmrc.txt": "//registry/:_authToken=abcdef1234567890\n",
            "db.yaml": "password: " + "hunter2hunter2\n",
            "app.json": '{"apiToken": "' + 'plainvalue42"}\n',
            "dsn.txt": "DATABASE_URL=postgres://app:" + "pw42@db.internal/app\n",
            "secrets/prod.json": '{"a": 1}\n',
            ".ssh/config": "Host x\n",
        }
        for name, content in refused.items():
            (self.conf / name).parent.mkdir(parents=True, exist_ok=True)
            (self.conf / name).write_text(content)
        (self.conf / "ok.yaml").write_text(
            "port: 8080\nsha: 0123456789abcdef0123456789abcdef01234567\npassword: ${DB_PASSWORD}\ntoken: null\n"
        )
        result = self.cli("capture", "app", "--yes", check=1)
        output = result.stdout + result.stderr
        for name in refused:
            self.assertIn(f"REFUSED conf/{name}", output)
        for value in tokens.values():
            self.assertNotIn(value.splitlines()[0], output)
        self.assertIn("A conf/ok.yaml", output)
        stored = project.files_under(self.data / "overlays" / "app")
        self.assertEqual(sorted(stored), ["conf/ok.yaml"])
        self.assertEqual(self.git(self.data, "log", "-1", "--name-only", "--format="), "overlays/app/conf/ok.yaml\n")
        self.assertEqual(self.git(self.data, "status", "--porcelain", "--", "overlays"), "")

    def test_files_reached_through_a_symlink_are_refused(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "plain.yaml").write_text("a: 1\n")
        (self.conf / "linked").symlink_to(outside)
        (self.conf / "file-link.yaml").symlink_to(outside / "plain.yaml")
        output = self.cli("capture", "app", "--yes", check=1).stdout
        self.assertIn("REFUSED conf/linked/plain.yaml: reached through a symlink", output)
        self.assertIn("REFUSED conf/file-link.yaml: reached through a symlink", output)
        self.assertFalse((self.data / "overlays").exists())

    def test_uncommitted_overlay_changes_block_capture(self):
        stored = self.data / "overlays/app/conf/ok.yaml"
        stored.parent.mkdir(parents=True)
        stored.write_text("a: 0\n")
        (self.conf / "ok.yaml").write_text("a: 1\n")
        self.assertIn("uncommitted changes", self.cli("capture", "app", "--yes", check=2).stderr)
        self.assertEqual(stored.read_text(), "a: 0\n")

    def test_files_ignored_by_the_private_repo_are_still_committed(self):
        (self.data / ".gitignore").write_text("*.local.json\n")
        (self.conf / "settings.local.json").write_text('{"a": 1}')
        self.cli("capture", "app", "--yes", check=0)
        self.assertEqual(self.git(self.data, "log", "-1", "--name-only", "--format="), "overlays/app/conf/settings.local.json\n")

    def test_failed_commit_rolls_back_the_copy(self):
        (self.conf / "ok.yaml").write_text("a: 1\n")
        hook = self.data / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertIn("failed", self.cli("capture", "app", "--yes", check=2).stderr)
        self.assertFalse((self.data / "overlays/app/conf/ok.yaml").exists())
        hook.unlink()
        self.assertIn("A conf/ok.yaml", self.cli("capture", "app", "--yes", check=0).stdout)

    def test_without_yes_nothing_is_copied(self):
        (self.conf / "ok.yaml").write_text("a: 1\n")
        result = self.cli("capture", "app", check=0)
        self.assertIn("re-run with --yes", result.stdout)
        self.assertFalse((self.data / "overlays").exists())

    def test_only_changes_are_captured(self):
        (self.conf / "ok.yaml").write_text("a: 1\n")
        self.cli("capture", "app", "--yes", check=0)
        self.assertIn("nothing to capture", self.cli("capture", "app", "--yes", check=0).stdout)
        (self.conf / "ok.yaml").write_text("a: 2\n")
        self.assertIn("M conf/ok.yaml", self.cli("capture", "app", "--yes", check=0).stdout)


class StatusTest(Fixture):
    def test_status_signals(self):
        bare, _ = self.make_remote("app", {"a.txt": "a"}, ignore="local.yaml\n")
        dest = self.root / "acme/app"
        subprocess.run(["git", "clone", "-q", str(bare), str(dest)], env=self.env, check=True)
        (dest / "a.txt").write_text("changed")
        (dest / "b.txt").write_text("new")
        self.git(dest, "commit", "-qm", "local", "--allow-empty")
        self.git(dest, "worktree", "add", "-q", str(self.tmp / "wt"), "-b", "side")
        subprocess.run(["rm", "-rf", str(self.tmp / "wt")], check=True)
        (dest / "local.yaml").write_text("x: 1\n")
        self.write_manifest(name="app", repo=str(bare), path="acme/app", overlay=["local.yaml"])
        self.write_manifest(name="gone", repo=str(bare), path="acme/gone")
        self.write_manifest(name="elsewhere", repo=str(bare), path="acme/elsewhere", hosts=["laptop"])
        self.make_repo("loose/stray", {"go.mod": ""})
        result = self.cli("status", check=0)
        line = next(l for l in result.stdout.splitlines() if l.startswith("app "))
        for signal in ("dirty=2", "unpushed=1", "stale-worktrees=1", "overlay-drift=+1~0-0"):
            self.assertIn(signal, line)
        self.assertRegex(result.stdout, r"gone\s+missing")
        self.assertNotIn("elsewhere", result.stdout)
        self.assertIn("(unmanaged)", result.stdout)
        self.assertIn("loose/stray", result.stdout)


class HelpTest(Fixture):
    def test_no_args_prints_help_via_dispatcher(self):
        result = subprocess.run(
            ["bash", str(REPO / "bin" / "ai-setup"), "project"],
            env={**self.env, "AI_SETUP_DIR": str(REPO)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ("scan", "up", "status", "capture", "park", "resume", "adopt"):
            self.assertIn(command, result.stdout)


if __name__ == "__main__":
    unittest.main()
