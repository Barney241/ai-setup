import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOOKS = Path(__file__).resolve().parent.parent / "plugin" / "hooks"
sys.path.insert(0, str(HOOKS))

import otlp


def load_secrets():
    spec = importlib.util.spec_from_file_location("block_secrets", HOOKS / "block-secrets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.secrets = load_secrets()
        patch = mock.patch.object(otlp, "emit")
        self.emit = patch.start()
        self.addCleanup(patch.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = directory.name

    def bash_exit(self, command):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                self.secrets.check_bash(command, self.cwd)
            except SystemExit as exit_:
                return exit_.code, stderr.getvalue()
        return None, stderr.getvalue()

    def file_exit(self, tool_input):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            try:
                self.secrets.check_file_tool(tool_input)
            except SystemExit as exit_:
                return exit_.code, stderr.getvalue()
        return None, stderr.getvalue()

    def assertBlocked(self, command):
        code, message = self.bash_exit(command)
        self.assertEqual(code, 2, command)
        self.assertIn("BLOCKED", message, command)

    def assertAllowed(self, command):
        code, message = self.bash_exit(command)
        self.assertIsNone(code, f"{command}: {message}")


class KubeconfigPathTest(GuardCase):
    def test_kubeconfig_paths_are_sensitive(self):
        paths = [
            "/etc/rancher/k3s/k3s.yaml",
            "k3s.yaml",
            "/tmp/copy/k3s.yml",
            "/etc/rancher/k3s/config.yaml",
            "/etc/rancher/k3s/server/token",
            "/etc/rancher/rke2/rke2.yaml",
            "/var/lib/rancher/rke2/server/tls/client-admin.key",
            "/var/lib/rancher/k3s/server/cred/admin.kubeconfig",
            "/home/x/.kube/config",
            "~/.kube/config",
            "$HOME/.kube/config",
            "/home/x/.kube/prod.yaml",
            "/home/x/.kube/../.kube/config",
        ]
        self.assertEqual([p for p in paths if not self.secrets.sensitivity(p)], [])

    def test_lookalike_paths_are_not_sensitive(self):
        paths = [
            "docs/kube/config.md",
            "kubeconfig.example",
            "/home/x/.kube/config.example",
            "/home/x/.kube/config.pub",
            "/home/x/.kube/cache/discovery/host/servergroups.json",
            "/home/x/.kube/http-cache/abc",
            "/etc/rancher/k3s.d/readme.md",
            "/opt/rancher/other/config.yaml",
            "/etc/rancher",
            "/etc/rancher/k3s",
            "k3s.yaml.example",
            "k3s.yaml.pub",
            "my-k3s.yaml",
            "/home/x/kube/config",
            "",
        ]
        self.assertEqual([p for p in paths if self.secrets.sensitivity(p)], [])

    def test_file_tools_block_kubeconfigs(self):
        for key in ("file_path", "notebook_path"):
            for path in ("/etc/rancher/k3s/k3s.yaml", "/home/x/.kube/config", "/var/lib/rancher/rke2/server/token"):
                code, message = self.file_exit({key: path})
                self.assertEqual(code, 2, path)
                self.assertIn("BLOCKED", message)

    def test_file_tools_allow_safe_kube_paths(self):
        for path in ("/home/x/.kube/config.example", "/home/x/.kube/cache/a.json", "docs/kube/config.md"):
            self.assertEqual(self.file_exit({"file_path": path})[0], None, path)

    def test_dumping_readers_block_kubeconfigs(self):
        for reader in ("cat", "jq .", "yq .", "base64", "head -n 3", "bat", "strings"):
            self.assertBlocked(f"{reader} /etc/rancher/k3s/k3s.yaml")
        self.assertBlocked("cat ~/.kube/config")
        self.assertBlocked("echo ok && base64 -d /home/x/.kube/config | head")
        self.assertBlocked("cat /var/lib/rancher/rke2/server/tls/client-admin.crt")

    def test_written_files_and_filters_are_not_reads(self):
        for command in (
            "cat > .env.test <<'EOF'\nAPP_ENV=test\nEOF",
            "cat a.crt b.crt > trust.key",
            "jq '.key' flags.json",
            "jq -r .key flags/*.json | sort",
            "jq --arg name x .env package.json",
            "yq .env compose.yaml",
            "cat > notes.md <<'EOF'\ncat .env\nEOF",
            "git commit -m \"$(cat <<'EOF'\nStop reading secrets\ncat .env\nEOF\n)\"",
        ):
            self.assertAllowed(command)

    def test_reads_stay_blocked_next_to_filters_and_redirects(self):
        Path(self.cwd, ".key").write_text("secret")
        for command in (
            "cat .env > copy.txt",
            "cat .env 2>/dev/null",
            "cat < .env",
            "cat '>' .env",
            "jq . .env",
            "jq .key",
            "jq -f filter.jq secrets.json",
            "jq --arg name x . secrets.json",
            "yq .key .env.local",
            "bash <<'EOF'\ncat .env\nEOF",
            "cat > dump.sh <<'EOF'\ncat .env\nEOF\nbash dump.sh",
            "echo $((1<<3))\ncat .env",
        ):
            self.assertBlocked(command)

    def test_dumping_readers_allow_safe_kube_files(self):
        self.assertAllowed("cat docs/kube/config.md")
        self.assertAllowed("cat kubeconfig.example")
        self.assertAllowed("cat ~/.kube/config.example")
        self.assertAllowed("ls -la ~/.kube")
        self.assertAllowed("grep -c server ~/.kube/config")

    def test_glob_over_kube_dir_blocks(self):
        kube = Path(self.cwd) / ".kube"
        kube.mkdir()
        (kube / "config").write_text("x")
        code, message = self.bash_exit(f"cat {kube}/*")
        self.assertEqual(code, 2)
        self.assertIn("expanded onto config", message)
        code, _ = self.bash_exit("cat .kube/*")
        self.assertEqual(code, 2)

    def test_tilde_glob_and_relative_names_block(self):
        home = Path(self.cwd) / "home"
        (home / ".kube").mkdir(parents=True)
        (home / ".kube" / "config").write_text("x")
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertBlocked("cat ~/.kube/*")
            self.assertBlocked("cat ~/.kube/config")
        self.cwd = str(home / ".kube")
        self.assertBlocked("cat config")
        self.assertBlocked("cat ./config")
        self.assertAllowed("cat config.example")

    def test_glob_over_kube_dir_holding_only_cache_allows(self):
        (Path(self.cwd) / ".kube" / "cache").mkdir(parents=True)
        (Path(self.cwd) / ".kube" / "cache" / "a.json").write_text("x")
        self.assertAllowed("cat .kube/*")

    def test_pathological_globs_never_crash_the_hook(self):
        self.assertAllowed("cat " + "*/" * 1200 + "leaf")
        self.assertAllowed("cat ./\x00/*")

    def test_glob_over_kube_cache_dir_allows(self):
        cache = Path(self.cwd) / ".kube" / "cache"
        cache.mkdir(parents=True)
        (cache / "a.json").write_text("x")
        self.assertAllowed(f"cat {cache}/*")


class KubectlDumpTest(GuardCase):
    def test_config_view_raw_and_flatten_block(self):
        for command in (
            "kubectl config view --raw",
            "kubectl config view --flatten",
            "kubectl config view --minify --raw",
            "kubectl config view --raw=true",
            "kubectl config view --raw -o jsonpath='{.users[0].user.token}'",
            "kubectl --context prod config view --raw",
            "kubectl --kubeconfig /x/y config view --raw",
            "kubectl -n kube-system --context=prod config view --flatten",
            "kubectl config --kubeconfig /x/y view --raw",
            "k3s kubectl config view --raw",
            "sudo kubectl config view --raw",
            "sudo -u root k3s kubectl config view --raw",
            "env KUBECONFIG=/x kubectl config view --raw",
            "/usr/local/bin/kubectl config view --raw",
            "kubecolor config view --raw",
            "oc config view --flatten",
            "echo $(kubectl config view --raw)",
            "kubectl config view --raw | base64",
            "true && kubectl config view --raw",
            "kubectl config view --raw > /tmp/kc",
            "kubectl config view \\\n--raw",
            "kubectl get secret foo \\\n-o yaml",
            "cat ~/.kube/\\\nconfig",
            "kubectl --as-uid u config view --kubeconfig ./f.yaml --raw",
            "kubectl config view --raw=false --raw",
            "kubectl config view --raw=true --raw=true",
            "sudo env FIXTURE=1 sh -c 'kubectl config view --kubeconfig ./f.yaml --raw'",
            "bash -lc 'kubectl config view --flatten'",
            "sh -c \"sh -c 'kubectl config view --raw'\"",
        ):
            self.assertBlocked(command)

    def test_config_view_without_raw_allows(self):
        for command in (
            "kubectl config view",
            "kubectl config view --minify",
            "kubectl config view -o jsonpath='{.contexts[*].name}'",
            "kubectl config view --raw=false",
            "kubectl config view --raw=true --raw=false",
            "kubectl config view --flatten=false",
            "kubectl config view --raw=0",
            "kubectl config view --raw=f",
            "kubectl config get-contexts",
            "kubectl --context x config get-contexts -o name",
            "kubectl config current-context",
            "k3s kubectl config view",
            "sudo kubectl config view",
            "git commit -m 'document kubectl config view --raw'",
        ):
            self.assertAllowed(command)

    def test_get_secret_value_output_blocks(self):
        for command in (
            "kubectl get secret foo -o yaml",
            "kubectl get secrets -o yaml",
            "kubectl get secret foo -oyaml",
            "kubectl get secret foo -o json",
            "kubectl get secret foo -ojson",
            "kubectl get secret foo --output=json",
            "kubectl get secret foo --output yaml",
            "kubectl get secret foo -o jsonpath='{.data}'",
            "kubectl get secret foo -ojsonpath='{.data.token}'",
            "kubectl get secret foo -o go-template='{{.data}}'",
            "kubectl get secret foo -o custom-columns=D:.data",
            "kubectl get secrets/foo -o yaml",
            "kubectl get secret/foo -o yaml",
            "kubectl get -o yaml secret foo",
            "kubectl -n kube-system get secret foo -o yaml",
            "kubectl --context prod -n x get secrets -A -o json",
            "kubectl get secret foo -n x -o jsonpath='{.data}' | jq 'keys'",
            "kubectl get secret foo -o jsonpath='{.data.password}' | base64 -d",
            "kubectl get secrets.v1 -o yaml",
            "kubectl get cm,secret -o yaml",
            "kubectl get secret,cm -o yaml",
            "k3s kubectl get secret foo -o yaml",
            "sudo k3s kubectl get secret foo -o yaml",
            "oc get secret foo -o yaml",
            "kubecolor get secret foo -o yaml",
            "x=$(kubectl get secret foo -o json)",
            "kubectl get secrets -Aoyaml",
            "kubectl get secret foo -o template='{{.data}}'",
            "kubectl get secret foo -o go-template-file=/tmp/t",
            "kubectl get secrets -A -oyaml",
            "kubectl get -o go-template='{{.metadata.name | printf \"%s\"}}' secret foo",
            "kubectl get --as-uid u secrets -o yaml",
            "kubectl get pods secret/foo -o yaml",
            "bash -c 'kubectl get secret foo -o yaml'",
        ):
            self.assertBlocked(command)

    def test_get_secret_names_and_other_resources_allow(self):
        for command in (
            "kubectl get secrets",
            "kubectl get secrets -n x",
            "kubectl get secret foo",
            "kubectl get secrets -o name",
            "kubectl get secrets -oname",
            "kubectl get secrets -o wide",
            "kubectl get pods -o yaml",
            "kubectl get pods -oyaml",
            "kubectl get pods -o json | jq '.items[].metadata.name'",
            "kubectl -n x get deploy,svc -o yaml",
            "kubectl get cm secretish-config -o yaml",
            "kubectl get pods secret -o yaml",
            "kubectl get -o go-template='{{.metadata.name | printf \"%s\"}}' pods",
            "kubectl get secrets -n x; kubectl get pods -o yaml",
            "kubectl get secrets\nkubectl get pods -o yaml",
            "bash -c 'kubectl get pods -o yaml'",
            "kubectl get pods -l app=secret -o yaml",
            "kubectl get pods -n secrets -o yaml",
            "kubectl get pods --selector secrets -o yaml",
            "kubectl describe secret foo",
            "kubectl get secretproviderclass -o yaml",
            "kubectl get externalsecrets.external-secrets.io -o yaml",
            "kubectl apply -f secret.yaml",
        ):
            self.assertAllowed(command)

    def test_unbalanced_quotes_fall_back_to_whitespace_split(self):
        self.assertBlocked("kubectl get secret foo -o yaml 'unterminated")
        self.assertAllowed("kubectl get pods -o yaml 'unterminated")

    def test_block_reports_hint_and_emits_reason(self):
        code, message = self.bash_exit("kubectl config view --raw")
        self.assertEqual(code, 2)
        self.assertIn("kubectl config get-contexts", message)
        self.assertEqual(self.emit.call_args.args[0], "hook_block")
        self.assertEqual(self.emit.call_args.args[1]["hook"], "block-secrets")
        code, message = self.bash_exit("kubectl get secret foo -o yaml")
        self.assertIn("kubectl get secrets", message)


class PreToolGuardsRoutingTest(unittest.TestCase):
    def run_guard(self, payload):
        return subprocess.run(
            [sys.executable, str(HOOKS / "pre-tool-guards.py")],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**os.environ, "AI_SETUP_TELEMETRY": "off", "OTEL_EXPORTER_OTLP_ENDPOINT": ""},
        )

    def test_payloads_route_through_the_guard(self):
        cwd = tempfile.gettempdir()
        cases = [
            ({"tool_name": "Read", "tool_input": {"file_path": "/etc/rancher/k3s/k3s.yaml"}}, 2),
            ({"tool_name": "Read", "tool_input": {"file_path": "/home/x/.kube/config.example"}}, 0),
            ({"tool_name": "Bash", "tool_input": {"command": "cat /home/x/.kube/config"}}, 2),
            ({"tool_name": "Bash", "tool_input": {"command": "kubectl config view --raw"}}, 2),
            ({"tool_name": "Bash", "tool_input": {"command": "kubectl config view"}}, 0),
            ({"tool_name": "Bash", "tool_input": {"command": "kubectl get secret a -o yaml"}}, 2),
            ({"tool_name": "Bash", "tool_input": {"command": "kubectl get secrets"}}, 0),
        ]
        results = [
            (self.run_guard({**payload, "cwd": cwd, "session_id": "t"}).returncode, expected)
            for payload, expected in cases
        ]
        self.assertEqual([got for got, _ in results], [expected for _, expected in results])


if __name__ == "__main__":
    unittest.main()
