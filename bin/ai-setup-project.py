#!/usr/bin/env python3
import argparse
import fnmatch
import glob
import hashlib
import ipaddress
import json
import math
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ARCHETYPES = ("nix-direnv", "node", "mobile", "infra", "compose", "host-bound", "stranded", "upstream", "plain")
TIERS = ("active", "on-demand", "archive")
MANIFEST_KEYS = {
    "name": str,
    "repo": str,
    "path": str,
    "branch": str,
    "tier": str,
    "hosts": list,
    "archetype": str,
    "submodules": bool,
    "lfs": bool,
    "overlay": list,
    "data": list,
    "setup": list,
    "secrets": list,
    "t3": bool,
    "stack": dict,
    "vault": dict,
}
TABLE_KEYS = ("stack", "vault")
VAULT_KEYS = {"refs": str, "token": str, "namespace": str}
NAMESPACE_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
BROKER_ENV = "AGENT_VAULT_BROKER"
VAULT_STATUS_TIMEOUT = 15
BROKER_CHECK_TIMEOUT = 50
BROKER_PROXY_ROUTE_RE = re.compile(r"\(through the outer proxy ([^\s()]+)\)")
HOSTNAME_RE = re.compile(r"(?=[A-Za-z0-9.-]{1,253}\Z)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")
NUMERIC_HOST_RE = re.compile(r"[0-9.]+")
PORT_RE = re.compile(r"[1-9][0-9]{0,4}")
FLEET_KEYS = {"owners": list}
HOST_KEYS = {"name": str, "os": str, "ssh": str, "projects": str}
WALK_SKIP_NAMES = {"node_modules", "vendor", "target", "dist", "build", ".worktrees"}
SKIP_REL_DIRS = {"claude-code", "shannon/repos"}
MAX_REPO_DEPTH = 3
STALE_DAYS_ON_DEMAND = 120
STALE_DAYS_ARCHIVE = 730
ENV_FILE_GLOBS = (".env", ".env.*", "*/.env", "*/.env.*")
BUILD_DIR_NAMES = {
    "node_modules", ".direnv", ".devenv", "target", "build", "dist", "out", "bin", "obj", ".gradle",
    "vendor", "__pycache__", ".venv", "venv", ".next", "coverage", ".idea", ".vscode", ".cache",
    ".pytest_cache", ".mypy_cache", "tmp", ".terraform", ".dart_tool", "Pods", "DerivedData", ".turbo",
    ".nuxt", ".svelte-kit", "result", ".gen", "gen", ".kotlin", ".cxx", ".expo", "log", "logs",
    ".pnpm-store", ".swc", ".husky", "worktrees", ".worktrees", "test-results", ".fastembed_cache",
    ".gopath", "public", ".ruff_cache", ".nix", ".tanstack", "output", "traces",
}
SANDBOX_PLACEHOLDERS = {
    ".bash_profile", ".bashrc", ".profile", ".zshrc", ".zprofile", ".gitconfig", ".gitmodules", ".ripgreprc",
    ".mcp.json", ".idea", ".vscode", ".claude/hooks", ".claude/launch.json", ".claude/loop.md",
    ".claude/output-styles", ".claude/routines", ".claude/scheduled_tasks.json", ".claude/workflows",
    ".claude/skills", ".claude/commands", ".claude/agents", ".claude/settings.json",
}
BUILD_FILE_SUFFIXES = (
    ".log", ".pyc", ".class", ".o", ".iml", ".DS_Store", ".tsbuildinfo", ".aux", ".bbl", ".blg",
    ".fdb_latexmk", ".fls", ".lof", ".lot", ".out", ".ptc", ".toc", ".pdf", ".zip", ".lock",
    ".db", ".db-shm", ".db-wal", ".sqlite", ".sqlite3", ".fault",
)
BUILD_FILE_NAMES = {"next-env.d.ts", ".eslintcache", "Cargo.lock", ".DS_Store", "workspace.xml"}
DATA_DIR_NAMES = {"pb_data", "storage", "uploads", "data"}
MAX_OVERLAY_DRAFT = 25
MAX_OVERLAY_FILE_BYTES = 1024 * 1024

REFUSED_NAME_GLOBS = (
    ".env*", "*.pem", "*.key", "id_*", "*credentials*", "*secret*", "*token*", "*.p12", "*.pfx", "*.keystore", ".netrc",
    "*.tfvars", ".ssh", ".aws", ".gnupg", ".kube", ".docker",
)
KEY_SHAPED = (
    ("openai-style key", re.compile(r"sk-[A-Za-z0-9_\-]{16,}")),
    ("github token", re.compile(r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{20,}")),
    ("github token", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("gitlab token", re.compile(r"glpat-[A-Za-z0-9_\-]{16,}")),
    ("aws access key", re.compile(r"\bA(?:KIA|SIA)[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"xox[abposr]-[A-Za-z0-9\-]{8,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE)")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{20,}")),
    ("npm auth token", re.compile(r"_auth(?:Token)?\s*=\s*(?!\$\{)\S{8,}")),
    ("google api key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("credential assignment", re.compile(
        r"(?i)[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key)[\w.-]*[\"']?\s*[:=]\s*[\"']?"
        r"(?!\$\{|\$[A-Za-z_]|<|(?:null|true|false|none|changeme)\b)[^\s\"'#,;]{4,}"
    )),
    ("url with credentials", re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^/\s:@\"']+:(?!\$\{)[^@\s/\"']+@")),
)
TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")
ENTROPY_THRESHOLD = 4.3
ENV_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
NPMRC_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
STATE_FILE = "ai-setup-project.json"
MERGED_WORKTREE_IDLE_SECONDS = 24 * 3600
SECRET_FILE_GLOBS = (
    ".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.p12", "*.pfx",
    "*.keystore", "*.jks", ".netrc", "*.tfvars", "credentials.json", "*.kdbx", "*.env", ".envrc",
)
MAX_SCAN_BYTES = 64 * 1024 * 1024
NON_ASCII_TO_SPACE = bytes.maketrans(bytes(range(128, 256)), b" " * 128)
STRONG_KEYS = tuple((label, regex) for label, regex in KEY_SHAPED if label != "credential assignment")
WIP_PREFIX = "wip"
WIP_TRAILER = "ai-setup-park:"
SSH_NOT_REACHABLE = 255
REMOTE_NO_AI_SETUP = 127
REMOTE_SCRIPT = 'command -v ai-setup >/dev/null 2>&1 || exit 127; exec ai-setup project "$@"'
FLEET_STATUS_TIMEOUT = 30
SUMMARY_RE = re.compile(r"project\(s\) need attention")


class ProjectError(Exception):
    pass


def say(message):
    print(message, flush=True)


def warn(message):
    print(f"warning: {message}", file=sys.stderr, flush=True)


def projects_root():
    return Path(os.environ.get("AI_SETUP_PROJECTS_ROOT") or Path.home() / "Projects").expanduser()


def data_dir():
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(os.environ.get("AI_SETUP_PROJECTS_DIR") or Path(state) / "ai-setup" / "projects").expanduser()


def this_host():
    return os.environ.get("AI_SETUP_HOST") or socket.gethostname().split(".")[0]


def run(cmd, cwd=None, check=False, capture=True, env=None, stdin=None):
    result = subprocess.run(cmd, cwd=cwd, capture_output=capture, text=True, errors="surrogateescape", env=env, input=stdin)
    if check and result.returncode != 0:
        detail = (result.stderr or "").strip() if capture else ""
        raise ProjectError(f"{' '.join(map(str, cmd))} failed ({result.returncode}) {detail}".strip())
    return result


def git(repo, *args, check=False):
    return run(["git", "-C", str(repo), *args], check=check)


def git_out(repo, *args):
    result = git(repo, *args)
    return result.stdout.strip() if result.returncode == 0 else ""


def check_types(source, table, schema):
    problems = []
    for key, value in table.items():
        if key not in schema:
            problems.append(f"{source}: unknown key '{key}'")
        elif not isinstance(value, schema[key]):
            problems.append(f"{source}: '{key}' must be {schema[key].__name__}")
        elif schema[key] is list and not all(isinstance(item, str) for item in value):
            problems.append(f"{source}: '{key}' must be a list of strings")
    return problems


def validate_manifest(manifest, source):
    problems = check_types(source, manifest, MANIFEST_KEYS)
    for key in ("name", "path"):
        if not manifest.get(key):
            problems.append(f"{source}: missing '{key}'")
    if manifest.get("tier", "active") not in TIERS:
        problems.append(f"{source}: tier must be one of {', '.join(TIERS)}")
    if manifest.get("archetype", "plain") not in ARCHETYPES:
        problems.append(f"{source}: archetype must be one of {', '.join(ARCHETYPES)}")
    if not manifest.get("repo") and manifest.get("archetype") != "stranded":
        problems.append(f"{source}: missing 'repo' (only a stranded project may omit it)")
    path = manifest.get("path", "")
    if isinstance(path, str) and (path.startswith("/") or ".." in Path(path).parts):
        problems.append(f"{source}: 'path' must be relative to the projects root")
    for pattern in manifest.get("overlay", []) + manifest.get("data", []):
        if isinstance(pattern, str) and (pattern.startswith("/") or ".." in Path(pattern).parts):
            problems.append(f"{source}: '{pattern}' must stay inside the project")
    vault = manifest.get("vault")
    if isinstance(vault, dict):
        problems += check_types(f"{source} [vault]", vault, VAULT_KEYS)
        refs = vault.get("refs")
        namespace = vault.get("namespace")
        if not refs and not namespace:
            problems.append(f"{source}: [vault] needs 'refs' (the repo file of NAME=vault://... lines), 'namespace', or both")
        elif isinstance(refs, str) and (refs.startswith("/") or ".." in Path(refs).parts):
            problems.append(f"{source}: [vault] refs must stay inside the project")
        if isinstance(namespace, str) and not NAMESPACE_RE.fullmatch(namespace):
            problems.append(f"{source}: [vault] namespace must be lowercase letters, digits and dashes")
    if problems:
        raise ProjectError("invalid manifest:\n  " + "\n  ".join(problems))
    return manifest


def load_manifest(file):
    try:
        manifest = tomllib.loads(file.read_text())
    except tomllib.TOMLDecodeError as error:
        raise ProjectError(f"{file}: {error}") from error
    validate_manifest(manifest, str(file))
    if manifest["name"] != file.stem:
        raise ProjectError(f"{file}: name '{manifest['name']}' must match the file name")
    return manifest


def load_manifests(base=None):
    folder = (base or data_dir()) / "projects"
    if not folder.is_dir():
        return {}
    return {file.stem: load_manifest(file) for file in sorted(folder.glob("*.toml"))}


def load_fleet(base=None):
    file = (base or data_dir()) / "fleet.toml"
    if not file.is_file():
        return {"owners": [], "hosts": []}
    try:
        fleet = tomllib.loads(file.read_text())
    except tomllib.TOMLDecodeError as error:
        raise ProjectError(f"{file}: {error}") from error
    hosts = fleet.get("hosts", [])
    problems = check_types(str(file), {k: v for k, v in fleet.items() if k != "hosts"}, FLEET_KEYS)
    if not isinstance(hosts, list):
        problems.append(f"{file}: 'hosts' must be an array of tables ([[hosts]])")
        hosts = []
    for index, host in enumerate(hosts):
        if not isinstance(host, dict):
            problems.append(f"{file}: hosts[{index}] must be a table")
            continue
        problems += check_types(f"{file} hosts[{index}]", host, HOST_KEYS)
        if not host.get("name"):
            problems.append(f"{file}: hosts[{index}] missing 'name'")
    if problems:
        raise ProjectError("invalid fleet.toml:\n  " + "\n  ".join(problems))
    fleet.setdefault("owners", [])
    fleet.setdefault("hosts", [])
    return fleet


def host_tags(fleet, host=None):
    host = host or this_host()
    tags = {host}
    for entry in fleet.get("hosts", []):
        if entry.get("name") == host and entry.get("os"):
            tags.add(entry["os"])
    return tags


def runs_here(manifest, fleet):
    hosts = manifest.get("hosts")
    return not hosts or bool(host_tags(fleet) & set(hosts))


def https_url(url):
    match = re.fullmatch(r"git@([^:]+):(.+)", url)
    if match:
        return f"https://{match.group(1)}/{match.group(2)}"
    return url


def repo_location(url):
    match = re.search(r"(?:https?://|git@|ssh://(?:[^@/]+@)?)([^/:]+)[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url or "")
    return match.groups() if match else ("", "", "")


def repo_owner(url):
    match = re.search(r"(?:https?://|git@|ssh://(?:[^@/]+@)?)([^/:]+)[:/]([^/]+)/", url or "")
    return match.group(2) if match else ""


def env_key_names(file):
    names = []
    try:
        lines = file.read_text(errors="replace").splitlines()
    except OSError:
        return names
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip().removeprefix("export ").strip()
        if ENV_KEY_RE.fullmatch(key):
            names.append(key)
    return names


def is_env_example(file):
    return any(word in file.name.lower() for word in ("example", "sample", "template", "dist"))


def secret_names(repo, include_examples=True):
    names = []
    for pattern in ENV_FILE_GLOBS:
        for file in sorted(repo.glob(pattern)):
            if not file.is_file() or file.is_symlink():
                continue
            if include_examples or not is_env_example(file):
                names += env_key_names(file)
    npmrc = repo / ".npmrc"
    if npmrc.is_file():
        names += NPMRC_VAR_RE.findall(npmrc.read_text(errors="replace"))
    return sorted(set(names))


def discover_repos(root):
    found = []
    root = root.resolve()
    for current, dirs, _files in os.walk(root):
        here = Path(current)
        rel = here.relative_to(root)
        depth = len(rel.parts)
        if (here / ".git").is_dir() and depth > 0:
            found.append(here)
        keep = []
        for name in dirs:
            child_rel = (rel / name).as_posix()
            if name in WALK_SKIP_NAMES or name.startswith(".") or name.endswith("-worktrees"):
                continue
            if child_rel in SKIP_REL_DIRS:
                continue
            if depth + 1 <= MAX_REPO_DEPTH:
                keep.append(name)
        dirs[:] = sorted(keep)
    return sorted(found)


def has_any(repo, *names):
    return any((repo / name).exists() for name in names)


def has_glob(repo, *patterns, depth=2):
    for current, dirs, files in os.walk(repo):
        rel_depth = len(Path(current).relative_to(repo).parts)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in BUILD_DIR_NAMES] if rel_depth < depth else []
        if any(fnmatch.fnmatch(name, pattern) for name in files + dirs for pattern in patterns):
            return True
    return False


def uses_lfs(repo):
    attributes = repo / ".gitattributes"
    return attributes.is_file() and "filter=lfs" in attributes.read_text(errors="replace")


def direnv_flake(repo):
    envrc = repo / ".envrc"
    return envrc.is_file() and re.search(r"^\s*use (flake|devenv|nix)", envrc.read_text(errors="replace"), re.M)


def last_commit_age_days(repo):
    stamp = git_out(repo, "log", "-1", "--format=%ct")
    return (time.time() - int(stamp)) / 86400 if stamp.isdigit() else 0


def detect_archetype(repo, rel, origin, fleet_hosts, owners):
    if not origin:
        return "stranded"
    parts = {part.lower() for part in Path(rel).parts}
    if any(host and any(host.lower() in part for part in parts) for host in fleet_hosts):
        return "host-bound"
    if owners and repo_owner(origin).lower() not in {owner.lower() for owner in owners}:
        return "upstream"
    if has_glob(repo, "*.xcodeproj", "*.xcworkspace", "pubspec.yaml", depth=1) or (
        has_any(repo, "build.gradle.kts", "build.gradle", "settings.gradle.kts") and not has_any(repo, "package.json", "go.mod")
    ):
        return "mobile"
    name = Path(rel).name.lower()
    if any(word in name for word in ("infra", "gitops", "argocd", "cluster", "terraform", "helm")) or has_glob(
        repo, "*.tf", "kustomization.yaml", "kustomization.yml", "Chart.yaml", depth=2
    ):
        if not has_any(repo, "package.json", "go.mod", "Cargo.toml", "pyproject.toml"):
            return "infra"
    if has_any(repo, "flake.nix", "devenv.nix", "shell.nix") and direnv_flake(repo):
        return "nix-direnv"
    if has_any(repo, "docker-compose.yml", "docker-compose.yaml", "compose.yaml", "compose.yml", "composer.json") or has_glob(
        repo, "pb_data", depth=2
    ):
        return "compose"
    if has_any(repo, "package.json"):
        return "node"
    return "plain"


def is_build_noise(rel):
    parts = Path(rel.rstrip("/")).parts
    if any(part in BUILD_DIR_NAMES for part in parts[:-1]) or parts[-1] in BUILD_DIR_NAMES:
        return True
    name = parts[-1]
    return name in BUILD_FILE_NAMES or name.endswith(BUILD_FILE_SUFFIXES) or bool(re.search(r"\.log(\.\d+)?$", name))


def refused_name(rel):
    for part in Path(rel.rstrip("/")).parts:
        pattern = next((glob for glob in REFUSED_NAME_GLOBS if fnmatch.fnmatch(part.lower(), glob)), None)
        if pattern:
            return pattern
    return None


def leaves_root(root, rel):
    real_root = Path(os.path.realpath(root))
    return Path(os.path.realpath(Path(root) / rel)) != real_root / rel


def ignored_entries(repo):
    result = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory")
    return [line for line in result.stdout.splitlines() if line] if result.returncode == 0 else []


def without_nested(entries):
    kept = []
    for entry in sorted(set(entries)):
        if not any(entry.startswith(parent.removesuffix("/**") + "/") for parent in kept):
            kept.append(entry)
    return kept


def draft_local_files(repo):
    overlay, data = [], []
    for entry in ignored_entries(repo):
        rel = entry.rstrip("/")
        path = repo / rel
        name = Path(rel).name
        if rel in SANDBOX_PLACEHOLDERS or path.is_symlink():
            continue
        if set(Path(rel).parts) & DATA_DIR_NAMES:
            if path.is_dir() and not name.startswith("."):
                data.append(rel)
            continue
        if is_build_noise(entry) or refused_name(entry):
            continue
        if path.is_dir():
            if name in {"worktrees", "plans"}:
                continue
            files = [p for p in path.rglob("*") if p.is_file() and not p.is_symlink() and p.stat().st_size > 0]
            if 0 < len(files) <= 20 and not any(refused_name(p.name) or is_build_noise(p.name) for p in files):
                overlay.append(entry.rstrip("/") + "/**")
        elif path.is_file() and 0 < path.stat().st_size <= MAX_OVERLAY_FILE_BYTES:
            overlay.append(entry)
    return without_nested(overlay), without_nested(data)


def draft_setup(repo, archetype):
    if archetype == "nix-direnv":
        return ["direnv allow", "direnv exec . true"]
    if archetype in ("node", "compose") and (repo / "package.json").is_file():
        for lockfile, command in (
            ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
            ("yarn.lock", "yarn install --frozen-lockfile"),
            ("bun.lockb", "bun install --frozen-lockfile"),
            ("package-lock.json", "npm ci"),
        ):
            if (repo / lockfile).is_file():
                return [command]
        return ["npm install"]
    return []


def draft_tier(repo, archetype):
    if archetype == "upstream":
        return "archive"
    age = last_commit_age_days(repo)
    dirty = bool(git_out(repo, "status", "--porcelain"))
    if age > STALE_DAYS_ARCHIVE and not dirty:
        return "archive"
    if age > STALE_DAYS_ON_DEMAND or archetype == "stranded":
        return "on-demand"
    return "active"


def mac_hosts(fleet):
    return [h["name"] for h in fleet.get("hosts", []) if h.get("os", "").lower() in ("macos", "darwin", "mac")]


def draft_manifest(repo, root, fleet, name):
    rel = repo.relative_to(root).as_posix()
    origin = git_out(repo, "remote", "get-url", "origin")
    fleet_hosts = [h["name"] for h in fleet.get("hosts", [])] or [this_host()]
    archetype = detect_archetype(repo, rel, origin, fleet_hosts, fleet.get("owners", []))
    overlay, data = draft_local_files(repo)
    branch = git_out(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    branch = branch or git_out(repo, "symbolic-ref", "--short", "HEAD") or "main"
    tier = draft_tier(repo, archetype)
    manifest = {
        "name": name,
        "repo": https_url(origin),
        "path": rel,
        "branch": branch,
        "tier": tier,
        "archetype": archetype,
        "submodules": (repo / ".gitmodules").is_file(),
        "lfs": uses_lfs(repo),
        "overlay": overlay[:MAX_OVERLAY_DRAFT],
        "data": data,
        "setup": draft_setup(repo, archetype),
        "secrets": secret_names(repo),
        "t3": tier == "active",
    }
    if archetype == "mobile" and has_glob(repo, "*.xcodeproj", "*.xcworkspace", depth=1):
        manifest["hosts"] = mac_hosts(fleet) or ["mac"]
    if archetype == "host-bound":
        manifest["hosts"] = [h for h in fleet_hosts if h.lower() in rel.lower()] or [this_host()]
    truncated = max(0, len(overlay) - MAX_OVERLAY_DRAFT)
    return validate_manifest(manifest, rel), truncated


GENERIC_DIR_NAMES = {"src", "app", "repo", "code", "project"}


def slug(text):
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")


def project_names(repos, root):
    base = [slug(repo.parent.name + "-" + repo.name if repo.name.lower() in GENERIC_DIR_NAMES else repo.name) or "project" for repo in repos]
    counts = Counter(base)
    names = []
    for repo, name in zip(repos, base):
        if counts[name] > 1:
            parent = slug(repo.parent.relative_to(root).as_posix())
            name = f"{parent}-{name}" if parent else name
        names.append(name)
    return names


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    raise ProjectError(f"cannot write {type(value).__name__} to TOML")


def toml_key(key):
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def toml_table(name, table):
    lines = ["", f"[{name}]"]
    lines += [f"{toml_key(key)} = {toml_value(value)}" for key, value in table.items() if not isinstance(value, dict)]
    for key, value in table.items():
        if isinstance(value, dict):
            lines += toml_table(f"{name}.{toml_key(key)}", value)
    return lines


def to_toml(manifest):
    order = [key for key in MANIFEST_KEYS if key in manifest and key not in TABLE_KEYS]
    lines = [f"{key} = {toml_value(manifest[key])}" for key in order]
    for table in TABLE_KEYS:
        if manifest.get(table):
            lines += toml_table(table, manifest[table])
    return "\n".join(lines) + "\n"


def cmd_scan(args):
    root = projects_root()
    base = data_dir()
    fleet = load_fleet(base)
    repos = discover_repos(root)
    names = project_names(repos, root)
    counts = Counter()
    written = skipped = 0
    for repo, name in zip(repos, names):
        manifest, truncated = draft_manifest(repo, root, fleet, name)
        counts[manifest["archetype"]] += 1
        target = base / "projects" / f"{name}.toml"
        line = (
            f"{name:32} {manifest['archetype']:11} {manifest['tier']:9} {manifest['path']}"
            f"  overlay={len(manifest['overlay'])} data={len(manifest['data'])} secrets={len(manifest['secrets'])}"
        )
        say(line)
        if truncated:
            warn(f"{name}: {truncated} more local files not drafted into overlay; review by hand")
        if args.verbose:
            print(to_toml(manifest))
        if args.write:
            if target.exists():
                skipped += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(to_toml(manifest))
            written += 1
    say("")
    say(f"{len(repos)} repos under {root}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if args.write:
        for folder in ("overlays", "services"):
            (base / folder).mkdir(parents=True, exist_ok=True)
            keep = base / folder / ".gitkeep"
            if not any((base / folder).iterdir()):
                keep.touch()
        say(f"wrote {written} manifests to {base / 'projects'} ({skipped} existed, left untouched)")
    else:
        say(f"dry run: re-run with --write to draft into {base / 'projects'}")
    return 0


def project_dest(manifest):
    return projects_root() / manifest["path"]


def files_under(folder):
    if not folder.is_dir():
        return {}
    return {
        p.relative_to(folder).as_posix(): p
        for p in sorted(folder.rglob("*"))
        if p.is_file() and not p.is_symlink() and ".git" not in p.relative_to(folder).parts
    }


def overlay_source(name):
    return data_dir() / "overlays" / name


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apply_overlay(manifest, dest):
    applied, drift = [], []
    for rel, source in files_under(overlay_source(manifest["name"])).items():
        if refused_name(rel):
            warn(f"{manifest['name']}: overlay file {rel} has a secret-shaped name; not applied")
            continue
        if leaves_root(dest, rel):
            warn(f"{manifest['name']}: overlay file {rel} would be written through a symlink; not applied")
            continue
        target = dest / rel
        if target.is_file() and file_digest(target) == file_digest(source):
            continue
        if target.exists():
            drift.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        applied.append(rel)
    return applied, drift


def vault_ref_lines(file):
    refs = {}
    try:
        lines = file.read_text(errors="replace").splitlines()
    except OSError:
        return refs
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, ref = (part.strip() for part in stripped.split("=", 1))
        if ENV_KEY_RE.fullmatch(key) and ref.startswith("vault://"):
            refs[key] = ref
    return refs


def vault_namespace(manifest):
    return manifest["vault"].get("namespace") or manifest["name"]


def agent_vault_config_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "agent-vault"


def vault_token_file(manifest):
    configured = manifest["vault"].get("token")
    if configured:
        return Path(configured).expanduser()
    return agent_vault_config_dir() / f"{vault_namespace(manifest)}.token"


def vault_status_command(binary, manifest):
    token = vault_token_file(manifest)
    if token.is_file():
        if not os.environ.get("AGENT_VAULT_ADDR"):
            return None, "AGENT_VAULT_ADDR is not set"
        return [binary, "agent", "status", "--json", "--token-file", str(token)], None
    if os.environ.get(BROKER_ENV):
        return [binary, "agent", "status", "--json"], None
    return None, f"no agent token at {token} and {BROKER_ENV} is not set"


def vault_listed_refs(manifest):
    binary = shutil.which("agent-vault")
    if not binary:
        return None, "agent-vault is not installed"
    command, reason = vault_status_command(binary, manifest)
    if not command:
        return None, reason
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=VAULT_STATUS_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "the vault did not answer"
    if result.returncode != 0:
        reason = (result.stderr.strip().splitlines() or [f"exit {result.returncode}"])[-1]
        return None, f"agent-vault status failed: {reason}"
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, "agent-vault status printed no JSON"
    served = report.get("namespace")
    if served != vault_namespace(manifest):
        return None, f"the vault answered for namespace '{served}', not '{vault_namespace(manifest)}' (a broker serves the namespace of the directory this session started in)"
    listed = report.get("credentials", []) + report.get("databases", [])
    return {item["ref"] for item in listed if isinstance(item, dict) and item.get("ref")}, None


def vault_provided_names(manifest, dest):
    refs_file = manifest.get("vault", {}).get("refs")
    if not refs_file:
        return set()
    refs = vault_ref_lines(dest / refs_file)
    if not refs:
        return set()
    listed, reason = vault_listed_refs(manifest)
    if listed is None:
        warn(f"{manifest['name']}: vault refs not checked ({reason})")
        return set()
    return {key for key, ref in refs.items() if ref in listed}


def missing_secrets(manifest, dest):
    wanted = manifest.get("secrets", [])
    if not wanted:
        return []
    present = set(secret_names(dest, include_examples=False)) | {key for key in wanted if os.environ.get(key)} | vault_provided_names(manifest, dest)
    return [key for key in wanted if key not in present]


def setup_fingerprint(manifest, dest):
    payload = json.dumps({"setup": manifest.get("setup", []), "head": git_out(dest, "rev-parse", "HEAD")})
    return hashlib.sha256(payload.encode()).hexdigest()


def state_path(dest):
    git_dir = git_out(dest, "rev-parse", "--absolute-git-dir")
    return Path(git_dir) / STATE_FILE if git_dir else None


def setup_done(manifest, dest):
    path = state_path(dest)
    if not path or not path.is_file():
        return False
    try:
        return json.loads(path.read_text()).get("setup") == setup_fingerprint(manifest, dest)
    except (json.JSONDecodeError, OSError):
        return False


def record_setup(manifest, dest):
    path = state_path(dest)
    if path:
        path.write_text(json.dumps({"setup": setup_fingerprint(manifest, dest), "at": int(time.time())}))


def run_setup(manifest, dest, force):
    commands = manifest.get("setup", [])
    if not commands:
        return
    if not force and setup_done(manifest, dest):
        say("  setup: up to date (use --setup to re-run)")
        return
    for command in commands:
        tool = shlex.split(command)[0]
        if not shutil.which(tool):
            raise ProjectError(f"setup needs '{tool}', which is not on PATH")
        if tool == "nix" or (tool == "direnv" and "exec" in command):
            say("  note: Nix warm-up builds the dev shell; run it outside the Claude sandbox")
        say(f"  setup: {command}")
        result = subprocess.run(command, shell=True, cwd=dest)
        if result.returncode != 0:
            raise ProjectError(f"setup step failed ({result.returncode}): {command}")
    record_setup(manifest, dest)


GUARDED_SETTINGS = Path(".claude") / "settings.local.json"


def write_guard_paths(manifest):
    listing = data_dir() / "host-config" / manifest["name"] / "claude-deny-write"
    if not listing.is_file():
        return []
    paths = []
    for line in listing.read_text().splitlines():
        rel = line.strip()
        if not rel or rel.startswith("#"):
            continue
        stem = rel[:-3] if rel.endswith("/**") else rel
        if rel.startswith(("/", "~")) or ".." in Path(stem).parts or any(c in stem for c in "*?[]\\"):
            warn(f"{manifest['name']}: claude-deny-write entry '{rel}' skipped (repo-relative path, optional trailing /** only)")
            continue
        paths.append(rel)
    return paths


def write_guard_rules(paths):
    guarded = paths + [str(GUARDED_SETTINGS)]
    return [f"Edit(/{rel})" for rel in guarded], [f"./{rel}" for rel in paths]


def merged_list(current, wanted):
    current = current if isinstance(current, list) else []
    return current + [entry for entry in wanted if entry not in current]


def keep_untracked(dest, rel):
    if subprocess.run(["git", "-C", str(dest), "check-ignore", "-q", str(rel)]).returncode == 0:
        return
    common = Path(git_out(dest, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    exclude = common / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text() if exclude.exists() else ""
    exclude.write_text(existing + ("" if existing.endswith("\n") or not existing else "\n") + f"/{rel}\n")
    say(f"  write guard: {rel} added to .git/info/exclude")


def apply_write_guard(manifest, dest):
    paths = write_guard_paths(manifest)
    if not paths:
        return
    target = dest / GUARDED_SETTINGS
    if target.parent.is_symlink() or target.is_symlink():
        warn(f"{manifest['name']}: {GUARDED_SETTINGS} is reached through a symlink; write guard not applied")
        return
    try:
        settings = json.loads(target.read_text()) if target.exists() else {}
    except (json.JSONDecodeError, OSError) as error:
        warn(f"{manifest['name']}: cannot read {GUARDED_SETTINGS} ({error}); write guard not applied")
        return
    if not isinstance(settings, dict):
        warn(f"{manifest['name']}: {GUARDED_SETTINGS} is not a JSON object; write guard not applied")
        return
    if git(dest, "ls-files", "--error-unmatch", str(GUARDED_SETTINGS)).returncode == 0:
        warn(f"{manifest['name']}: {GUARDED_SETTINGS} is tracked by git; write guard not applied")
        return
    deny_rules, deny_writes = write_guard_rules(paths)
    permissions = settings.setdefault("permissions", {})
    filesystem = settings.setdefault("sandbox", {}).setdefault("filesystem", {})
    before = json.dumps(settings, sort_keys=True)
    permissions["deny"] = merged_list(permissions.get("deny"), deny_rules)
    filesystem["denyWrite"] = merged_list(filesystem.get("denyWrite"), deny_writes)
    try:
        keep_untracked(dest, GUARDED_SETTINGS)
        if json.dumps(settings, sort_keys=True) == before:
            say(f"  write guard: in place ({len(paths)} paths)")
            return
        target.parent.mkdir(exist_ok=True)
        staged = target.with_name(target.name + ".new")
        staged.write_text(json.dumps(settings, indent=2) + "\n")
        if target.exists():
            shutil.copymode(target, staged)
        staged.replace(target)
    except OSError as error:
        warn(f"{manifest['name']}: write guard not applied ({error.strerror or error}); run 'ai-setup project guard {manifest['name']}' from your own shell")
        return
    say(f"  write guard: agents cannot write {', '.join(paths)} in this checkout or its worktrees")


def cmd_guard(args):
    manifests = load_manifests()
    if args.all:
        chosen = [m for m in manifests.values() if write_guard_paths(m) and (project_dest(m) / ".git").exists()]
    elif args.name in manifests:
        chosen = [manifests[args.name]]
    else:
        raise ProjectError("name a project or pass --all")
    for manifest in chosen:
        dest = project_dest(manifest)
        if not (dest / ".git").exists():
            raise ProjectError(f"{manifest['name']} has no checkout at {dest}; run 'ai-setup project up {manifest['name']}'")
        say(f"{manifest['name']} -> {dest}")
        apply_write_guard(manifest, dest)
    return 0


def broker_config_path():
    return agent_vault_config_dir() / "broker.toml"


def toml_value(value):
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value)


def render_broker_config(config):
    lines = [f"{key} = {toml_value(value)}" for key, value in config.items() if key != "project"]
    for entry in config.get("project", []):
        lines += ["", "[[project]]"] + [f"{key} = {toml_value(value)}" for key, value in entry.items()]
    return "\n".join(lines).lstrip("\n") + "\n"


def write_private_file(target, text):
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = target.with_name(target.name + ".new")
    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.chmod(staged, 0o600)
    staged.replace(target)


def apply_broker_mapping(manifest, dest):
    if not manifest.get("vault"):
        return
    name, namespace, directory = manifest["name"], vault_namespace(manifest), str(dest.resolve())
    retry = f"run 'ai-setup project broker {name}' from your own shell"
    target = broker_config_path()
    try:
        config = tomllib.loads(target.read_text()) if target.exists() else {}
    except tomllib.TOMLDecodeError as error:
        warn(f"{name}: {target} is not valid TOML ({error}); broker mapping not written")
        return
    except OSError as error:
        warn(f"{name}: cannot read {target} ({error.strerror or error}); {retry}")
        return
    entry = {"dir": directory, "namespace": namespace}
    projects = [p for p in config.get("project", []) if isinstance(p, dict) and p.get("dir") != directory]
    if entry in config.get("project", []) and len(projects) == len(config["project"]) - 1:
        say(f"  vault broker: {directory} -> {namespace} in place")
        return
    config["project"] = projects + [entry]
    try:
        write_private_file(target, render_broker_config(config))
    except OSError as error:
        warn(f"{name}: broker mapping not written ({error.strerror or error}); {retry}")
        return
    say(f"  vault broker: agents launched in {directory} get namespace {namespace}")


def valid_port(text):
    return bool(PORT_RE.fullmatch(text)) and int(text) <= 65535


def valid_proxy_host(host):
    if host.startswith("[") and host.endswith("]"):
        address = host[1:-1]
        if "%" in address:
            return False
        try:
            ipaddress.IPv6Address(address)
        except ValueError:
            return False
        return True
    if not HOSTNAME_RE.fullmatch(host):
        return False
    if NUMERIC_HOST_RE.fullmatch(host):
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            return False
    return True


def valid_proxy_authority(authority):
    host, separator, port = authority.rpartition(":")
    return bool(separator) and valid_proxy_host(host) and valid_port(port)


def broker_route(stdout, broker, namespace):
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None
    line = text[:-1] if text.endswith("\n") else text
    if not line or any(char in line for char in "\r\n"):
        return None
    prefix = f"OK broker {broker} namespace {namespace} "
    if not line.startswith(prefix):
        return None
    route = line[len(prefix):]
    if route == "(directly)":
        return "directly"
    proxied = BROKER_PROXY_ROUTE_RE.fullmatch(route)
    if proxied and valid_proxy_authority(proxied.group(1)):
        return f"through the outer proxy {proxied.group(1)}"
    return None


def broker_check(manifest):
    name, namespace = manifest["name"], vault_namespace(manifest)
    failed = f"broker check for {name} (namespace {namespace}) failed"
    broker = os.environ.get(BROKER_ENV)
    if not broker:
        raise ProjectError(f"{failed}: {BROKER_ENV} is not set; run the check from an agent session")
    binary = shutil.which("agent-vault")
    if not binary:
        raise ProjectError(f"{failed}: agent-vault is not installed")
    command = [binary, "agent", "broker", "--self-test", f"--expect-namespace={namespace}"]
    try:
        result = subprocess.run(command, capture_output=True, timeout=BROKER_CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ProjectError(f"{failed}: no answer within {BROKER_CHECK_TIMEOUT}s") from None
    except OSError:
        raise ProjectError(f"{failed}: agent-vault could not be run") from None
    if result.returncode != 0:
        raise ProjectError(f"{failed}: agent-vault exited {result.returncode} (output withheld)")
    if result.stderr:
        raise ProjectError(f"{failed}: agent-vault wrote to stderr (output withheld)")
    route = broker_route(result.stdout, broker, namespace)
    if not route:
        raise ProjectError(f"{failed}: unexpected answer from agent-vault (output withheld)")
    return f"{broker} serves namespace {namespace} {route}"


def broker_auto_check(manifest):
    if not shutil.which("agent-vault") or not os.environ.get(BROKER_ENV):
        return
    name = manifest["name"]
    if not os.environ.get("CLAUDECODE"):
        say(f"  vault broker: check from an agent session with 'ai-setup project broker {name} --check'")
        return
    try:
        say(f"  vault broker check: {broker_check(manifest)}")
    except ProjectError as error:
        warn(str(error))


def vault_manifest(manifests, name):
    if name not in manifests:
        raise ProjectError(f"no manifest named '{name}'")
    manifest = manifests[name]
    if not manifest.get("vault"):
        raise ProjectError(f"{name} has no [vault] table")
    return manifest


def cmd_session(args):
    manifest = vault_manifest(load_manifests(), args.name)
    if not args.provider_args or args.provider_args[0] not in ("codex", "agy"):
        raise ProjectError("session needs codex or agy followed by provider arguments")
    command = ["agent-vault", "agent", "session", "--expect-namespace", vault_namespace(manifest),
               "--", *args.provider_args]
    try:
        os.execvp(command[0], command)
    except OSError as error:
        raise ProjectError(f"cannot start agent-vault: {error.strerror}") from error


def cmd_broker_check(args):
    if args.all:
        raise ProjectError("--check takes one project name, not --all")
    if not args.name:
        raise ProjectError("--check needs a project name")
    manifest = vault_manifest(load_manifests(), args.name)
    say(f"{manifest['name']}: vault broker {broker_check(manifest)}")
    return 0


def cmd_broker(args):
    if args.check:
        return cmd_broker_check(args)
    manifests = load_manifests()
    if args.all:
        chosen = [m for m in manifests.values() if m.get("vault") and (project_dest(m) / ".git").exists()]
    elif args.name in manifests:
        chosen = [vault_manifest(manifests, args.name)]
    else:
        raise ProjectError("name a project or pass --all")
    for manifest in chosen:
        dest = project_dest(manifest)
        if not (dest / ".git").exists():
            raise ProjectError(f"{manifest['name']} has no checkout at {dest}; run 'ai-setup project up {manifest['name']}'")
        say(f"{manifest['name']} -> {dest}")
        apply_broker_mapping(manifest, dest)
    if args.all:
        if chosen:
            say("  vault broker: check each project with 'ai-setup project broker <name> --check'")
    else:
        broker_auto_check(chosen[0])
    return 0


def install_host_config(manifest):
    script = data_dir() / "host-config" / manifest["name"] / "install.sh"
    if not script.is_file():
        return
    result = subprocess.run(["bash", str(script)], cwd=script.parent, capture_output=True, text=True)
    if result.returncode == 0:
        say(f"  host-config: installed ({script.parent.name})")
        return
    reason = (result.stderr.strip().splitlines() or [f"exit {result.returncode}"])[-1]
    warn(f"{manifest['name']}: host-config install failed ({reason}); run 'bash {script}' from your own shell")


def clone(manifest, dest):
    if not manifest.get("repo"):
        raise ProjectError(f"{manifest['name']} has no origin; push it somewhere before bringing it up elsewhere")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["git", "clone", https_url(manifest["repo"]), str(dest)]
    if manifest.get("branch"):
        cmd[2:2] = ["--branch", manifest["branch"]]
    say(f"  clone {https_url(manifest['repo'])}")
    run(cmd, check=True)


def pull_data(manifest, dest, fleet, source_host):
    dirs = manifest.get("data", [])
    if not dirs:
        say("  data: none declared")
        return
    host = next((h for h in fleet.get("hosts", []) if h.get("name") == source_host), None)
    if not host:
        raise ProjectError(f"--data needs --from <host> naming a host in fleet.toml (got '{source_host or ''}')")
    remote_root = host.get("projects", "Projects").rstrip("/")
    for rel in dirs:
        target = dest / rel
        if target.exists() and any(target.iterdir()):
            say(f"  data: {rel} already present; left untouched")
            continue
        target.mkdir(parents=True, exist_ok=True)
        source = f"{host.get('ssh') or host['name']}:{remote_root}/{manifest['path']}/{rel}/"
        say(f"  data: {rel} <- {source}")
        run(["rsync", "-a", source, f"{target}/"], check=True, capture=False)


def bring_up(manifest, fleet, args, after_checkout=None):
    dest = project_dest(manifest)
    say(f"{manifest['name']} -> {dest}")
    if not dest.exists():
        clone(manifest, dest)
    elif not (dest / ".git").exists():
        raise ProjectError(f"{dest} exists but is not a git checkout")
    else:
        origin = git_out(dest, "remote", "get-url", "origin")
        if manifest.get("repo") and https_url(origin) != https_url(manifest["repo"]):
            warn(f"{manifest['name']}: origin {origin or '<none>'} differs from manifest repo")
        say("  checkout present")
    if after_checkout:
        after_checkout(manifest)
    if manifest.get("submodules"):
        say("  submodules: update --init --recursive")
        git(dest, "submodule", "update", "--init", "--recursive", check=True)
    if manifest.get("lfs"):
        if shutil.which("git-lfs"):
            git(dest, "lfs", "install", "--local", check=True)
            git(dest, "lfs", "pull", check=True)
            say("  lfs: pulled")
        else:
            warn(f"{manifest['name']}: uses Git LFS but git-lfs is not installed; large files are pointers")
    applied, drift = apply_overlay(manifest, dest)
    for rel in applied:
        say(f"  overlay: applied {rel}")
    for rel in drift:
        warn(f"{manifest['name']}: local {rel} differs from the private overlay; left as is (see status/capture)")
    if args.data:
        pull_data(manifest, dest, fleet, args.source)
    missing = missing_secrets(manifest, dest)
    if missing:
        warn(f"{manifest['name']}: missing secrets {', '.join(missing)} (set them yourself; values are never copied)")
    install_host_config(manifest)
    apply_write_guard(manifest, dest)
    apply_broker_mapping(manifest, dest)
    run_setup(manifest, dest, args.setup)
    if manifest.get("t3"):
        say(f"  t3: register with t3_project_create (path {dest}); the CLI cannot do this")


def select_projects(args, manifests, fleet):
    if args.all:
        chosen = []
        for manifest in manifests.values():
            if manifest.get("tier", "active") != "active":
                continue
            if not runs_here(manifest, fleet):
                continue
            chosen.append(manifest)
        say(f"{len(chosen)} active project(s) for {this_host()}; on-demand and archived ones need a name")
        return chosen
    if not args.name:
        raise ProjectError("name a project or pass --all")
    manifest = manifests.get(args.name)
    if not manifest:
        raise ProjectError(f"no manifest named '{args.name}' in {data_dir() / 'projects'}")
    if manifest.get("tier") == "archive":
        raise ProjectError(f"{args.name} is archived; change its tier to bring it up")
    if not runs_here(manifest, fleet):
        raise ProjectError(f"{args.name} runs on {', '.join(manifest['hosts'])}, not {this_host()}")
    return [manifest]


def cmd_up(args):
    if args.resume:
        if args.all:
            raise ProjectError("--resume takes one project name, not --all")
        sync_private_repo()
    fleet = load_fleet()
    manifests = load_manifests()
    failures = 0
    for manifest in select_projects(args, manifests, fleet):
        try:
            resume = (lambda chosen: resume_project(chosen, args.source, args.force, args.drop)) if args.resume else None
            bring_up(manifest, fleet, args, after_checkout=resume)
        except ProjectError as error:
            failures += 1
            print(f"error: {manifest['name']}: {error}", file=sys.stderr)
    return 1 if failures else 0


def overlay_matches(dest, patterns):
    matches = {}
    for pattern in patterns:
        for rel in glob.glob(pattern, root_dir=dest, recursive=True, include_hidden=True):
            path = dest / rel
            if path.is_file() and ".git" not in Path(rel).parts:
                matches[Path(rel).as_posix()] = path
    return dict(sorted(matches.items()))


def shannon_entropy(token):
    counts = Counter(token)
    return -sum(n / len(token) * math.log2(n / len(token)) for n in counts.values())


def secret_reason(dest, rel, path):
    pattern = refused_name(rel)
    if pattern:
        return f"name matches {pattern}"
    if leaves_root(dest, rel):
        return "reached through a symlink"
    if path.stat().st_size > MAX_OVERLAY_FILE_BYTES:
        return "larger than 1 MiB"
    raw = path.read_bytes()
    if b"\0" in raw[:8192]:
        return "binary content"
    text = raw.decode("utf-8", errors="replace")
    for label, regex in KEY_SHAPED:
        if regex.search(text):
            return f"contains a {label}"
    for token in TOKEN_RE.findall(text):
        if re.search(r"[A-Za-z]", token) and re.search(r"[0-9]", token) and shannon_entropy(token) >= ENTROPY_THRESHOLD:
            return "contains a high-entropy token"
    return None


def overlay_diff(manifest, dest):
    local = overlay_matches(dest, manifest.get("overlay", []))
    stored = files_under(overlay_source(manifest["name"]))
    added = [rel for rel in local if rel not in stored]
    changed = [rel for rel in local if rel in stored and file_digest(local[rel]) != file_digest(stored[rel])]
    only_stored = [rel for rel in stored if rel not in local]
    return local, added, changed, only_stored


def confirm(prompt):
    if not sys.stdin.isatty():
        return False
    return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes")


def named_manifest(name):
    manifest = load_manifests().get(name)
    if not manifest:
        raise ProjectError(f"no manifest named '{name}' in {data_dir() / 'projects'}")
    return manifest


def checkout_of(manifest):
    dest = project_dest(manifest)
    if not dest.is_dir():
        raise ProjectError(f"{dest} does not exist on this host")
    if not (dest / ".git").exists():
        raise ProjectError(f"{dest} is not a git checkout")
    return dest


def cmd_capture(args):
    manifest = named_manifest(args.name)
    dest = checkout_of(manifest)
    refused, _copied = capture_overlay(manifest, dest, args.yes, args.push)
    return 1 if refused else 0


def capture_overlay(manifest, dest, yes, push):
    local, added, changed, only_stored = overlay_diff(manifest, dest)
    refused, accepted = [], []
    for rel in added + changed:
        reason = secret_reason(dest, rel, local[rel])
        (refused if reason else accepted).append((rel, reason))
    for rel, reason in refused:
        say(f"  REFUSED {rel}: {reason}")
    for rel, _ in accepted:
        say(f"  {'A' if rel in added else 'M'} {rel}")
    for rel in only_stored:
        say(f"  ? {rel} is in the private overlay but not on this host (left alone)")
    if not accepted:
        say(f"{manifest['name']}: nothing to capture")
        if push and (data_dir() / ".git").exists():
            push_pending_captures(data_dir())
        return len(refused), 0
    if not yes and not confirm(f"copy {len(accepted)} file(s) into the private overlay?"):
        say("not copied; re-run with --yes to capture")
        return len(refused), 0
    base = data_dir()
    source_root = overlay_source(manifest["name"])
    if (base / ".git").exists() and git_out(base, "status", "--porcelain", "--", str(source_root.relative_to(base))):
        raise ProjectError(f"{source_root} has uncommitted changes; commit or discard them before capturing")
    for rel, _ in accepted:
        target = source_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local[rel], target)
    paths = [str((source_root / rel).relative_to(base)) for rel, _ in accepted]
    if (base / ".git").exists():
        commit_capture(base, manifest["name"], paths, [rel for rel, _ in accepted if rel in added])
        if push:
            git(base, "push", check=True)
            say("pushed")
    else:
        warn(f"{base} is not a git clone; copied without committing")
    return len(refused), len(accepted)


def commit_capture(base, name, paths, added):
    message = f"capture({name}): {len(paths)} overlay file(s) from {this_host()}"
    try:
        git(base, "add", "--force", "--", *paths, check=True)
        git(base, "commit", "-m", message, "--", *paths, check=True)
    except ProjectError:
        git(base, "reset", "-q", "--", *paths)
        new_paths = {str(Path("overlays") / name / rel) for rel in added}
        for path in paths:
            if path in new_paths:
                (base / path).unlink(missing_ok=True)
            elif git(base, "checkout", "--", path).returncode != 0:
                warn(f"could not restore {path}; check {base} by hand")
        raise
    say(f"committed in {base}")


def merged_and_idle(dest, branch, default):
    tip_time = git_out(dest, "log", "-1", "--format=%ct", branch)
    idle = tip_time.isdigit() and time.time() - int(tip_time) > MERGED_WORKTREE_IDLE_SECONDS
    return idle and git(dest, "merge-base", "--is-ancestor", branch, default).returncode == 0


def worktree_problems(dest):
    stale = []
    default = git_out(dest, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or "origin/main"
    current = None
    for line in git_out(dest, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            current = {"path": line[9:]}
        elif current is not None and line.startswith("branch "):
            current["branch"] = line[7:].removeprefix("refs/heads/")
        elif current is not None and line == "prunable":
            current["prunable"] = True
        elif not line and current:
            if Path(current["path"]) != dest.resolve():
                if current.get("prunable") or not Path(current["path"]).exists():
                    stale.append(f"{current['path']} (missing)")
                elif current.get("branch") and merged_and_idle(dest, current["branch"], default):
                    stale.append(f"{current['path']} (merged)")
            current = None
    return stale


def status_line(manifest):
    dest = project_dest(manifest)
    if not dest.exists():
        return ["missing"]
    if not (dest / ".git").exists():
        return ["not a git checkout"]
    signals = []
    dirty = [line for line in git_out(dest, "status", "--porcelain").splitlines() if line]
    if dirty:
        signals.append(f"dirty={len(dirty)}")
    ahead = git(dest, "rev-list", "--count", "@{u}..HEAD")
    if ahead.returncode != 0:
        signals.append("no-upstream")
    elif ahead.stdout.strip() != "0":
        signals.append(f"unpushed={ahead.stdout.strip()}")
    stale = worktree_problems(dest)
    if stale:
        signals.append(f"stale-worktrees={len(stale)}")
    _local, added, changed, only_stored = overlay_diff(manifest, dest)
    if added or changed or only_stored:
        signals.append(f"overlay-drift=+{len(added)}~{len(changed)}-{len(only_stored)}")
    return signals


def cmd_status(args):
    if args.fleet:
        return fleet_status(args)
    fleet = load_fleet()
    manifests = load_manifests()
    if not manifests:
        say(f"no manifests in {data_dir() / 'projects'}; run 'ai-setup project scan'")
        return 0
    issues = 0
    for name, manifest in manifests.items():
        if manifest.get("tier") == "archive" or not runs_here(manifest, fleet):
            continue
        signals = status_line(manifest)
        if signals or args.verbose:
            say(f"{name:32} {' '.join(signals) or 'ok'}")
            issues += bool(signals)
    known = {(projects_root() / m["path"]).resolve() for m in manifests.values()}
    unmanaged = [repo for repo in discover_repos(projects_root()) if repo.resolve() not in known] if projects_root().is_dir() else []
    for repo in unmanaged:
        say(f"{'(unmanaged)':32} {repo.relative_to(projects_root().resolve())}")
    say(f"{this_host()}: {issues} project(s) need attention, {len(unmanaged)} unmanaged repo(s)")
    return 0


def quiet_git_env(index=None):
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def git_env(repo, env, *args, check=True, stdin=None):
    return run(["git", "-C", str(repo), *args], env=env, check=check, stdin=stdin)


def secret_file(rel):
    name = Path(rel).name.lower()
    if ".env" in name and is_env_example(Path(rel)):
        return None
    return next((pattern for pattern in SECRET_FILE_GLOBS if fnmatch.fnmatch(name, pattern)), None)


def key_findings(data, patterns=STRONG_KEYS):
    ascii_only = data.translate(NON_ASCII_TO_SPACE)
    views = [ascii_only.decode("ascii")]
    if b"\0" in data:
        views.append(ascii_only.replace(b"\0", b"").decode("ascii"))
    return {(label, match.group(0)) for view in views for label, regex in patterns for match in regex.finditer(view)}


class BlobScanner:
    def __init__(self, repo, patterns=STRONG_KEYS):
        self.patterns = patterns
        self.process = subprocess.Popen(
            ["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self.cache = {}

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait()

    def findings(self, sha):
        if sha not in self.cache:
            self.cache[sha] = self.scan(sha)
        return self.cache[sha]

    def scan(self, sha):
        self.process.stdin.write(sha.encode() + b"\n")
        self.process.stdin.flush()
        header = self.process.stdout.readline().split()
        if len(header) != 3:
            raise ProjectError(f"cannot read object {sha[:12]} to scan it for secrets")
        size = int(header[2])
        if size > MAX_SCAN_BYTES:
            remaining = size + 1
            while remaining:
                chunk = self.process.stdout.read(min(remaining, 1 << 20))
                if not chunk:
                    break
                remaining -= len(chunk)
            return {(f"file over {MAX_SCAN_BYTES >> 20} MiB that cannot be scanned", "")}
        data = self.process.stdout.read(size + 1)[:size]
        return key_findings(data, self.patterns)


def history_changes(repo, revs):
    output = git_env(
        repo, quiet_git_env(), "-c", "log.showSignature=false", "log", "-z", "--raw", "-m", "--root", "--no-renames",
        "--no-abbrev", "--no-color", "--format=%H %P", *revs,
    ).stdout
    tokens = iter(output.split("\0"))
    commits, current = {}, None
    for token in tokens:
        token = token.strip("\n")
        if token.startswith(":"):
            old_mode, new_mode, old_sha, new_sha, _status = token[1:].split(" ")
            current["paths"].setdefault(next(tokens), []).append((old_mode, old_sha, new_mode, new_sha))
        elif token:
            sha, *parents = token.split()
            current = commits.setdefault(sha, {"parents": len(parents), "paths": {}})
    return commits


def is_null(sha):
    return set(sha) == {"0"}


def path_refusal(scanner, rel, entries):
    pattern = secret_file(rel)
    if pattern:
        return f"name matches {pattern}"
    before = set()
    for old_mode, old_sha, _new_mode, _new_sha in entries:
        if not is_null(old_sha) and old_mode != "160000":
            before |= scanner.findings(old_sha)
    added = scanner.findings(entries[0][3]) - before
    return f"adds a {min(label for label, _match in added)}" if added else None


def history_refusals(repo, revs, labels=None, patterns=STRONG_KEYS):
    refused = {}
    with BlobScanner(repo, patterns) as scanner:
        for commit, change in history_changes(repo, revs).items():
            where = (labels or {}).get(commit, f"commit {commit[:12]}")
            for rel, entries in change["paths"].items():
                _old_mode, _old_sha, new_mode, new_sha = entries[0]
                if len(entries) < max(change["parents"], 1) or is_null(new_sha) or new_mode == "160000":
                    continue
                reason = path_refusal(scanner, rel, entries)
                if reason:
                    refused.setdefault(rel, f"{reason} ({where})")
    return sorted(refused.items())


def without_userinfo(url):
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.\-]*://)[^/@]*@", r"\1", url or "")


def origin_urls(dest):
    fetch_url = git_out(dest, "remote", "get-url", "origin")
    if not fetch_url:
        raise ProjectError(f"{dest} has no origin; adopt it first ('ai-setup project adopt {dest}')")
    push_urls = git_out(dest, "remote", "get-url", "--push", "--all", "origin").splitlines()
    return list(dict.fromkeys([fetch_url, *push_urls]))


def owned_origin(dest, fleet):
    owners = {owner.lower() for owner in fleet.get("owners", [])}
    for url in origin_urls(dest):
        shown = without_userinfo(url)
        if Path(url).exists():
            continue
        if not owners:
            raise ProjectError(f"fleet.toml lists no owners, so {shown} cannot be checked; add owners before parking")
        if repo_owner(shown).lower() not in owners:
            raise ProjectError(f"origin {shown} is not owned by {', '.join(fleet['owners'])}; refusing to push a wip branch there")


def not_confirmed_private(dest):
    for url in origin_urls(dest):
        if Path(url).exists():
            continue
        shown = without_userinfo(url)
        host, owner, name = repo_location(shown)
        if host.lower() != "github.com":
            return f"origin {shown} is not on GitHub, so it cannot be confirmed PRIVATE"
        visibility = run(["gh", "repo", "view", f"{owner}/{name}", "--json", "visibility", "--jq", ".visibility"], env=gh_env())
        reported = visibility.stdout.strip().upper() if visibility.returncode == 0 else ""
        if reported != "PRIVATE":
            return f"origin {shown} reports {reported or 'no'} visibility, not PRIVATE"
    return None


def untracked_to_park(dest):
    kept, skipped = [], []
    listing = git_env(dest, quiet_git_env(), "ls-files", "--others", "--exclude-standard", "-z").stdout
    for rel in filter(None, listing.split("\0")):
        if rel.endswith("/"):
            skipped.append((rel, "nested git repository"))
            continue
        mode = os.lstat(dest / rel).st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            skipped.append((rel, "not a regular file"))
        elif rel in SANDBOX_PLACEHOLDERS and stat.S_ISREG(mode) and os.lstat(dest / rel).st_size == 0:
            skipped.append((rel, "empty sandbox placeholder"))
        else:
            kept.append(rel)
    return kept, skipped


def submodule_refusals(dest):
    listing = git_env(dest, quiet_git_env(), "status", "--porcelain=v2", "-z", "--ignore-submodules=none").stdout
    refused = []
    for entry in listing.split("\0"):
        kind = entry[:2]
        if kind not in ("1 ", "2 "):
            continue
        fields = entry.split(" ", 8 if kind == "1 " else 9)
        state, rel = fields[2], fields[-1]
        if not state.startswith("S"):
            continue
        if state[2] == "M" or state[3] == "U":
            refused.append((rel, "submodule has uncommitted changes; commit and push them inside it first"))
        elif state[1] == "C" and git_out(dest / rel, "rev-list", "--count", "HEAD", "--not", "--remotes") != "0":
            refused.append((rel, "submodule commit is not pushed; push it inside the submodule first"))
    return refused


def wip_ref(host, branch):
    return f"{WIP_PREFIX}/{host}/{branch}"


def previous_park(dest, ref):
    listing = git_env(dest, quiet_git_env(), "ls-remote", "origin", f"refs/heads/{ref}").stdout.split()
    if not listing:
        return None
    git_env(dest, quiet_git_env(), "fetch", "--quiet", "origin", f"+refs/heads/{ref}:refs/remotes/origin/{ref}")
    return listing[0]


def build_wip_commit(dest, branch, message, previous):
    head = git_out(dest, "rev-parse", "--verify", "HEAD")
    if not head:
        raise ProjectError(f"{dest} has no commits to park on")
    untracked, skipped = untracked_to_park(dest)
    with tempfile.TemporaryDirectory(prefix="ai-setup-park-") as scratch:
        index = Path(scratch) / "index"
        real_index = Path(git_out(dest, "rev-parse", "--absolute-git-dir")) / "index"
        env = quiet_git_env(index)
        if real_index.is_file():
            shutil.copyfile(real_index, index)
        else:
            git_env(dest, env, "read-tree", "HEAD")
        git_env(dest, env, "add", "--update")
        if untracked:
            git_env(dest, env, "add", "--pathspec-from-file=-", "--pathspec-file-nul", stdin="\0".join(untracked))
        tree = git_env(dest, env, "write-tree").stdout.strip()
        changed = git_env(dest, env, "diff", "--cached", "--name-status", "--no-renames", "-z", "HEAD").stdout.split("\0")
        counts = Counter(kind[0] for kind in changed[0::2] if kind)
    body = f"wip({this_host()}): {branch}\n\n{message or 'parked by ai-setup project park'}\n\n{WIP_TRAILER} host={this_host()} branch={branch} base={head}\n"
    parents = ["-p", head] + (["-p", previous] if previous else [])
    commit = git_env(dest, quiet_git_env(), "commit-tree", tree, *parents, stdin=body).stdout.strip()
    return commit, head, tree, counts, skipped


def same_park(dest, previous, head, tree):
    return bool(previous) and git_out(dest, "rev-parse", f"{previous}^{{tree}}") == tree and git_out(dest, "rev-parse", f"{previous}^1") == head


def cmd_park(args):
    manifest = named_manifest(args.name)
    dest = checkout_of(manifest)
    fleet = load_fleet()
    branch = git_out(dest, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        raise ProjectError(f"{dest} is on a detached HEAD; check out a branch before parking")
    owned_origin(dest, fleet)
    exposed = not_confirmed_private(dest)
    if exposed and not args.public_ok:
        raise ProjectError(
            f"{exposed}; a wip branch there could be world-readable. Push real commits instead, "
            "or pass --public-ok to park anyway (credential-looking assignments are then refused too)"
        )
    git_env(dest, quiet_git_env(), "fetch", "--quiet", "--prune", "origin")
    ref = wip_ref(this_host(), branch)
    previous = previous_park(dest, ref)
    refused = submodule_refusals(dest)
    commit, head, tree, counts, skipped = build_wip_commit(dest, branch, args.message, previous)
    patterns = KEY_SHAPED if args.public_ok else STRONG_KEYS
    refused += history_refusals(dest, [commit, "--not", "--remotes=origin"], {commit: "uncommitted"}, patterns)
    for rel, reason in skipped:
        say(f"  skipped {rel}: {reason}")
    if refused:
        for rel, reason in refused:
            say(f"  REFUSED {rel}: {reason}")
        raise ProjectError("nothing parked: fix the refused paths (remove, gitignore, or rewrite the unpushed commits), then park again")
    upstream_ahead = git(dest, "rev-list", "--count", "@{u}..HEAD")
    unpushed = upstream_ahead.stdout.strip() if upstream_ahead.returncode == 0 else "?"
    if tree == git_out(dest, "rev-parse", "HEAD^{tree}") and unpushed == "0":
        say(f"{manifest['name']}: {branch} is clean and pushed; no wip to park")
    elif same_park(dest, previous, head, tree):
        say(f"{manifest['name']}: already parked as origin/{ref} @ {previous[:12]}; nothing new")
    else:
        run(["git", "-C", str(dest), "push", "--quiet", "origin", f"{commit}:refs/heads/{ref}"], check=True)
        summary = " ".join(f"{kind}={counts[kind]}" for kind in sorted(counts)) or "no file changes"
        say(f"{manifest['name']}: parked {branch} ({summary}, unpushed commits={unpushed}) as origin/{ref} @ {commit[:12]}")
        say(f"  base {head[:12]}; this checkout is untouched")
        if previous:
            say(f"  the earlier park {previous[:12]} is kept as its second parent ({ref}^2)")
    if not manifest.get("overlay"):
        return 0
    try:
        push = has_upstream(data_dir())
        if push:
            sync_private_repo(strict=True)
        overlay_refused, _ = capture_overlay(manifest, dest, yes=True, push=push)
    except ProjectError as error:
        warn(f"{manifest['name']}: overlay not captured: {error}")
        return 1
    return 1 if overlay_refused else 0


def has_upstream(repo):
    return (repo / ".git").exists() and git(repo, "rev-parse", "--abbrev-ref", "@{u}").returncode == 0


def sync_private_repo(strict=False):
    base = data_dir()
    if not has_upstream(base):
        return
    result = git(base, "pull", "--ff-only", "--quiet")
    if result.returncode == 0:
        return
    problem = f"could not fast-forward {base} ({result.stderr.strip()}); reconcile it by hand (git -C {base} pull --rebase)"
    if strict:
        raise ProjectError(problem)
    warn(f"{problem}; overlay may be stale")


def push_pending_captures(base):
    ahead = git_out(base, "rev-list", "--count", "@{u}..HEAD")
    if ahead and ahead != "0":
        git(base, "push", "--quiet", check=True)
        say(f"pushed {ahead} earlier capture commit(s) in {base}")


def parked_by(message):
    match = re.search(rf"^{re.escape(WIP_TRAILER)} host=(\S+) branch=(\S+) base=([0-9a-f]+)$", message, re.M)
    return match.groups() if match else None


def wip_candidates(dest, source_host):
    run(["git", "-C", str(dest), "fetch", "--quiet", "--prune", "origin",
         f"+refs/heads/{WIP_PREFIX}/*:refs/remotes/origin/{WIP_PREFIX}/*"], check=True)
    listing = git_env(
        dest, quiet_git_env(), "for-each-ref", "--sort=-committerdate",
        "--format=%(refname)%00%(objectname)%00%(parent)%00%(contents)%00", f"refs/remotes/origin/{WIP_PREFIX}/",
    ).stdout
    fields = listing.split("\0")
    candidates = []
    for refname, sha, parents, message in zip(fields[0::4], fields[1::4], fields[2::4], fields[3::4]):
        host, _, branch = refname.strip().removeprefix(f"refs/remotes/origin/{WIP_PREFIX}/").partition("/")
        if source_host and host != source_host:
            continue
        first_parent = (parents.split() or [""])[0]
        if parked_by(message) != (host, branch, first_parent) or len(parents.split()) > 2:
            say(f"  ignored origin/{WIP_PREFIX}/{host}/{branch}: not a commit made by 'ai-setup project park'")
            continue
        candidates.append({"host": host, "branch": branch, "sha": sha, "base": first_parent})
    return candidates


def raw_changes(dest, base, wip):
    raw = git_env(dest, quiet_git_env(), "diff", "--raw", "-z", "--no-renames", "--no-abbrev", base, wip).stdout
    fields = raw.split("\0")
    changes = []
    for meta, rel in zip(fields[0::2], fields[1::2]):
        if meta.startswith(":"):
            _old_mode, new_mode, _old, _new, kind = meta[1:].split(" ")
            changes.append((kind, rel, new_mode))
    return changes


def branch_plan(dest, branch, base):
    local = git_out(dest, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    if not local:
        return "create"
    if local == base:
        return "same"
    if git(dest, "merge-base", "--is-ancestor", local, base).returncode == 0:
        return "fast-forward"
    raise ProjectError(
        f"{branch} here is at {local[:12]}, which is not behind the parked base {base[:12]}; reconcile it first (nothing applied)"
    )


def move_to_base(dest, branch, base, plan):
    if plan == "create":
        git(dest, "checkout", "--quiet", "-b", branch, base, check=True)
        if git_out(dest, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"):
            git(dest, "branch", "--quiet", f"--set-upstream-to=origin/{branch}", branch)
        return
    if git_out(dest, "symbolic-ref", "--quiet", "--short", "HEAD") != branch:
        git(dest, "checkout", "--quiet", branch, check=True)
    if plan == "fast-forward":
        git(dest, "merge", "--quiet", "--ff-only", base, check=True)


def blob_bytes(dest, wip, rel):
    return subprocess.run(["git", "-C", str(dest), "cat-file", "blob", f"{wip}:{rel}"], capture_output=True, check=True).stdout


def local_bytes(path):
    return os.readlink(path).encode() if path.is_symlink() else path.read_bytes()


def through_symlink(dest, rel):
    return leaves_root(dest, Path(rel).parent.as_posix())


def overwrite_conflicts(dest, base, wip, changes):
    env = quiet_git_env()
    tracked = set(git_env(dest, env, "ls-files", "-z").stdout.split("\0"))
    tracked |= set(git_env(dest, env, "ls-tree", "-r", "-z", "--name-only", base).stdout.split("\0"))
    blocked, differing = [], []
    for kind, rel, mode in changes:
        if kind == "D" or mode == "160000" or rel in tracked:
            continue
        path = dest / rel
        if through_symlink(dest, rel):
            blocked.append(rel)
            continue
        parents = [dest / Path(*Path(rel).parts[:depth]) for depth in range(1, len(Path(rel).parts))]
        if any(os.path.lexists(parent) and not parent.is_dir() for parent in parents):
            differing.append(rel)
        elif path.is_dir() and not path.is_symlink():
            if git_env(dest, env, "ls-files", "--others", "-z", "--", f"{rel}/").stdout:
                differing.append(rel)
        elif os.path.lexists(path) and local_bytes(path) != blob_bytes(dest, wip, rel):
            differing.append(rel)
    return blocked, differing


def remove_deleted(dest, changes):
    skipped = []
    for kind, rel, _mode in changes:
        if kind != "D":
            continue
        if through_symlink(dest, rel):
            skipped.append(rel)
            continue
        target = dest / rel
        if target.is_symlink() or target.is_file():
            target.unlink()
            parent = target.parent
            while parent != dest and parent.is_dir() and not parent.is_symlink() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
    return skipped


def write_wip_files(dest, wip, changes):
    written = [rel for kind, rel, mode in changes if kind != "D" and mode != "160000"]
    with tempfile.TemporaryDirectory(prefix="ai-setup-resume-") as scratch:
        env = quiet_git_env(Path(scratch) / "index")
        git_env(dest, env, "read-tree", wip)
        if written:
            git_env(dest, env, "checkout-index", "--force", "-z", "--stdin", stdin="\0".join(written))
    return [rel for _kind, rel, mode in changes if mode == "160000"]


def resume_project(manifest, source_host, force, drop):
    dest = checkout_of(manifest)
    candidates = wip_candidates(dest, source_host)
    if not candidates:
        where = f" from {source_host}" if source_host else ""
        raise ProjectError(f"no wip ref{where} on origin for {manifest['name']}")
    chosen = candidates[0]
    for other in candidates[1:]:
        say(f"  older wip left alone: origin/{wip_ref(other['host'], other['branch'])}")
    dirty = git_env(dest, quiet_git_env(), "status", "--porcelain").stdout.strip()
    if dirty and not force:
        raise ProjectError(f"{dest} has {len(dirty.splitlines())} uncommitted change(s); commit or park them, or pass --force")
    wip, branch, base = chosen["sha"], chosen["branch"], chosen["base"]
    plan = branch_plan(dest, branch, base)
    changes = raw_changes(dest, base, wip)
    blocked, differing = overwrite_conflicts(dest, base, wip, changes)
    if blocked:
        raise ProjectError(f"would write through a symlink: {', '.join(blocked[:5])}; nothing applied")
    if differing and not force:
        raise ProjectError(
            f"would overwrite {len(differing)} untracked or ignored path(s) that differ here: {', '.join(differing[:5])}; "
            "move them away or pass --force (nothing applied)"
        )
    move_to_base(dest, branch, base, plan)
    kept = remove_deleted(dest, changes)
    submodules = write_wip_files(dest, wip, changes)
    counts = Counter(kind for kind, _rel, _mode in changes)
    ref = wip_ref(chosen["host"], branch)
    summary = " ".join(f"{kind}={counts[kind]}" for kind in sorted(counts)) or "no file changes"
    say(f"{manifest['name']}: resumed origin/{ref} @ {wip[:12]} onto {branch} ({plan}, {summary}) as uncommitted changes")
    for rel in kept:
        say(f"  not deleted {rel}: reached through a symlink")
    for rel in submodules:
        say(f"  submodule {rel} moved in the wip; run 'git submodule update' to follow it")
    applied, drift = apply_overlay(manifest, dest)
    for rel in applied:
        say(f"  overlay: applied {rel}")
    for rel in drift:
        warn(f"{manifest['name']}: local {rel} differs from the private overlay; left as is")
    if drop:
        run(["git", "-C", str(dest), "push", "--quiet", f"--force-with-lease=refs/heads/{ref}:{wip}", "origin",
             f":refs/heads/{ref}"], check=True)
        say(f"  dropped origin/{ref}")


def cmd_resume(args):
    sync_private_repo()
    resume_project(named_manifest(args.name), args.source, args.force, args.drop)
    return 0


def fleet_host(fleet, name):
    entry = next((h for h in fleet.get("hosts", []) if h.get("name") == name), None)
    if not entry:
        known = ", ".join(h["name"] for h in fleet.get("hosts", [])) or "none"
        raise ProjectError(f"unknown host '{name}'; fleet.toml lists: {known}")
    return entry


def remote_command(target, argv, connect_timeout=10):
    remote = f"sh -lc {shlex.quote(REMOTE_SCRIPT)} ai-setup-project {shlex.join(argv)}"
    return ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={connect_timeout}", target, remote]


def without_host(argv):
    kept, skip = [], False
    for item in argv:
        if skip:
            skip = False
        elif item == "--host":
            skip = True
        elif not item.startswith("--host="):
            kept.append(item)
    return kept


def remote_failure(host, returncode, stderr):
    if returncode == SSH_NOT_REACHABLE:
        detail = (stderr or "").strip().splitlines()
        return f"cannot reach {host} over ssh" + (f": {detail[-1]}" if detail else "")
    if returncode == REMOTE_NO_AI_SETUP:
        return f"ai-setup is not installed on {host} (not on PATH for a login shell); install it there first"
    return None


def run_on_host(host, argv):
    entry = fleet_host(load_fleet(), host)
    command = remote_command(entry.get("ssh") or entry["name"], without_host(argv))
    say(f"{host}: ai-setup project {shlex.join(without_host(argv))}")
    result = subprocess.run(command, stderr=subprocess.PIPE, text=True)
    sys.stderr.write(result.stderr or "")
    failure = remote_failure(host, result.returncode, result.stderr)
    if failure:
        raise ProjectError(failure)
    return result.returncode


def host_status(entry, verbose, timeout):
    name = entry["name"]
    argv = ["status"] + (["-v"] if verbose else [])
    if name == this_host():
        command = [sys.executable, str(Path(__file__).resolve()), *argv]
    else:
        command = remote_command(entry.get("ssh") or name, argv, connect_timeout=min(10, timeout))
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return name, None, f"timed out after {timeout}s"
    failure = remote_failure(name, result.returncode, result.stderr) if name != this_host() else None
    if failure:
        return name, None, failure
    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        return name, None, f"status failed ({result.returncode})" + (f": {detail[-1]}" if detail else "")
    return name, result.stdout, None


def status_rows(output):
    rows, summary = [], ""
    for line in output.splitlines():
        if not line.strip():
            continue
        if SUMMARY_RE.search(line):
            summary = line.split(": ", 1)[-1]
            continue
        project, _, signals = line.strip().partition(" ")
        rows.append((project, signals.strip()))
    return rows, summary


def fleet_status(args):
    if args.host:
        raise ProjectError("--fleet already covers every host; drop --host")
    hosts = load_fleet().get("hosts", [])
    if not hosts:
        raise ProjectError(f"no [[hosts]] in {data_dir() / 'fleet.toml'}")
    with ThreadPoolExecutor(max_workers=len(hosts)) as pool:
        results = list(pool.map(lambda entry: host_status(entry, args.verbose, args.timeout), hosts))
    width = max(len(entry["name"]) for entry in hosts)
    say(f"{'HOST':{width}}  {'PROJECT':32} STATUS")
    unreachable = 0
    for name, output, problem in results:
        if problem:
            unreachable += 1
            say(f"{name:{width}}  {'-':32} UNREACHABLE: {problem}")
            continue
        rows, summary = status_rows(output)
        for project, signals in rows:
            say(f"{name:{width}}  {project:32} {signals}")
        if not rows:
            say(f"{name:{width}}  {'-':32} ok")
        if summary:
            say(f"{name:{width}}  {'-':32} {summary}")
    say(f"{len(hosts) - unreachable}/{len(hosts)} host(s) answered" + (f", {unreachable} unreachable" if unreachable else ""))
    return 0


def gh_env():
    return {key: value for key, value in os.environ.items() if key not in ("GH_TOKEN", "GITHUB_TOKEN")}


def verify_private(origin):
    visibility = run(["gh", "repo", "view", https_url(origin), "--json", "visibility", "--jq", ".visibility"], env=gh_env())
    if visibility.stdout.strip().upper() != "PRIVATE":
        raise ProjectError(f"{without_userinfo(https_url(origin))} does not report PRIVATE visibility; check it on GitHub now")


def create_private_repo(repo, name):
    run(["gh", "repo", "create", name, "--private", "--source", str(repo), "--remote", "origin", "--push"],
        env=gh_env(), check=True)
    origin = git_out(repo, "remote", "get-url", "origin")
    if not origin:
        raise ProjectError(f"gh created {name} but {repo} has no origin remote; check it by hand")
    return origin


def adopt_target(path, manifests, name, archive):
    root = projects_root().resolve()
    repo = Path(path).expanduser().resolve()
    if not (repo / ".git").exists():
        raise ProjectError(f"{repo} is not a git checkout")
    try:
        rel = repo.relative_to(root).as_posix()
    except ValueError as error:
        raise ProjectError(f"{repo} is not under the projects root {root}") from error
    existing = next((m for m in manifests.values() if m["path"] == rel), None)
    origin = git_out(repo, "remote", "get-url", "origin")
    if origin and (archive or not existing or existing.get("repo")):
        raise ProjectError(f"{repo} already has origin {without_userinfo(origin)}; nothing to adopt")
    if not archive and not git_out(repo, "rev-parse", "--verify", "--quiet", "HEAD"):
        raise ProjectError(f"{repo} has no commits; commit something before adopting")
    name = name or (existing["name"] if existing else project_names([repo], root)[0])
    clash = manifests.get(name)
    if clash and clash["path"] != rel:
        raise ProjectError(f"manifest '{name}' already points at {clash['path']}; pass --name")
    return repo, rel, name, existing, origin


def cmd_adopt(args):
    base = data_dir()
    manifests = load_manifests(base)
    fleet = load_fleet(base)
    repo, rel, name, existing, origin = adopt_target(args.path, manifests, args.name, args.archive)
    target = base / "projects" / f"{name}.toml"
    branch = git_out(repo, "symbolic-ref", "--quiet", "--short", "HEAD") or "HEAD"
    manifest = dict(existing or draft_manifest(repo, projects_root().resolve(), fleet, name)[0])
    if args.archive:
        manifest.update(name=name, tier="archive", t3=False)
        say(f"{name}: write {target} with tier=archive (no GitHub repo)")
    else:
        refused = [] if origin else history_refusals(repo, ["HEAD"])
        for path, reason in refused:
            say(f"  REFUSED {path}: {reason}")
        if refused:
            raise ProjectError("not adopted: remove these from every commit on this branch (rewrite history) first")
        if origin:
            say(f"{name}: origin {without_userinfo(origin)} already exists; check it is PRIVATE and finish the manifest")
        else:
            say(f"{name}: create PRIVATE GitHub repo '{name}' under your account from {rel}, push {branch}, set it as origin")
        say(f"{name}: {'update' if existing else 'write'} {target} with that repo")
        if git_out(repo, "status", "--porcelain"):
            warn(f"{name}: uncommitted changes in {repo} are not pushed")
        manifest.update(name=name, repo="https://github.com/placeholder/placeholder.git")
    validate_manifest(manifest, str(target))
    to_toml(manifest)
    if not args.yes:
        say("dry run: re-run with --yes to act")
        return 0
    if not args.archive:
        origin = origin or create_private_repo(repo, name)
        verify_private(origin)
        archetype = detect_archetype(repo, rel, origin, [h["name"] for h in fleet.get("hosts", [])], fleet.get("owners", []))
        manifest.update(repo=https_url(without_userinfo(origin)), archetype=archetype)
        say(f"{name}: {https_url(without_userinfo(origin))} is private")
    validate_manifest(manifest, str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(to_toml(manifest))
    say(f"{name}: wrote {target}; commit it in {base}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ai-setup project",
        allow_abbrev=False,
        description="Bring the same projects up on every host from manifests in the private projects repo.",
        epilog=f"projects root: {projects_root()}  |  manifests: {data_dir()}  |  host: {this_host()}",
    )
    sub = parser.add_subparsers(dest="command")
    scan = sub.add_parser("scan", allow_abbrev=False, help="draft manifests from the repos under the projects root (dry run)")
    scan.add_argument("--write", action="store_true", help="write new manifests; never overwrite existing ones")
    scan.add_argument("-v", "--verbose", action="store_true", help="print each drafted manifest")
    up = sub.add_parser("up", allow_abbrev=False, help="clone, overlay and set up a project (idempotent)")
    up.add_argument("name", nargs="?")
    up.add_argument("--all", action="store_true", help="every active project that runs on this host")
    up.add_argument("--data", action="store_true", help="also pull the declared data dirs (needs --from)")
    up.add_argument("--from", dest="source", help="the host you are moving from: --data source and --resume wip host")
    up.add_argument("--setup", action="store_true", help="re-run setup even if it is up to date")
    up.add_argument("--resume", action="store_true", help="then resume the newest parked wip (see resume)")
    up.add_argument("--force", action="store_true", help="with --resume: apply over a dirty tree")
    up.add_argument("--drop", action="store_true", help="with --resume: delete the wip ref afterwards")
    status = sub.add_parser("status", allow_abbrev=False, help="dirty, unpushed, stale worktrees, missing, overlay drift")
    status.add_argument("--fleet", action="store_true", help="every fleet.toml host over SSH, in parallel")
    status.add_argument("--timeout", type=int, default=FLEET_STATUS_TIMEOUT, help="seconds per host for --fleet")
    status.add_argument("-v", "--verbose", action="store_true", help="list healthy projects too")
    capture = sub.add_parser("capture", allow_abbrev=False, help="copy this host's overlay files into the private repo")
    capture.add_argument("name")
    capture.add_argument("--yes", action="store_true", help="copy without asking")
    capture.add_argument("--push", action="store_true", help="push the private repo after committing")
    park = sub.add_parser("park", allow_abbrev=False, help="push uncommitted work to origin wip/<host>/<branch> without touching the tree")
    park.add_argument("name")
    park.add_argument("-m", "--message", help="note stored in the wip commit")
    park.add_argument("--public-ok", action="store_true", help="park even if origin is not confirmed PRIVATE; also refuses credential-looking assignments")
    resume = sub.add_parser("resume", allow_abbrev=False, help="apply the newest parked wip here as uncommitted changes")
    resume.add_argument("name")
    resume.add_argument("--from", dest="source", help="only wip parked on this host")
    resume.add_argument("--force", action="store_true", help="apply over a dirty tree (touched files are overwritten)")
    resume.add_argument("--drop", action="store_true", help="delete the wip ref after a successful resume")
    adopt = sub.add_parser("adopt", allow_abbrev=False, help="give a repo with no origin a PRIVATE GitHub repo and a manifest (dry run)")
    adopt.add_argument("path")
    adopt.add_argument("--name", help="manifest and GitHub repo name (default: from the path)")
    adopt.add_argument("--archive", action="store_true", help="only write a tier=archive manifest; no GitHub repo")
    adopt.add_argument("--yes", action="store_true", help="act instead of printing the plan")
    guard = sub.add_parser("guard", allow_abbrev=False, help="deny agents writes to the paths in host-config/<name>/claude-deny-write")
    guard.add_argument("name", nargs="?")
    guard.add_argument("--all", action="store_true", help="every project with a deny list and a checkout here")
    session = sub.add_parser("session", allow_abbrev=False, help="start a provider from a mapped project directory")
    session.add_argument("name")
    session.add_argument("provider_args", nargs=argparse.REMAINDER)
    broker = sub.add_parser("broker", allow_abbrev=False, help="map the checkout to its vault namespace in the agent-vault broker config")
    broker.add_argument("name", nargs="?")
    broker.add_argument("--all", action="store_true", help="every project with a [vault] table and a checkout here")
    broker.add_argument("--check", action="store_true", help="read-only: ask the broker to prove it serves the named project's namespace")
    for remote_capable in (up, resume, status, park):
        remote_capable.add_argument("--host", help="run this on a fleet.toml host over ssh")
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "scan": cmd_scan, "up": cmd_up, "status": cmd_status, "capture": cmd_capture,
        "park": cmd_park, "resume": cmd_resume, "adopt": cmd_adopt, "guard": cmd_guard,
        "broker": cmd_broker, "session": cmd_session,
    }
    if not args.command:
        parser.print_help()
        return 0
    try:
        host = getattr(args, "host", None)
        if host and host != this_host() and not getattr(args, "fleet", False):
            return run_on_host(host, argv)
        return handlers[args.command](args)
    except ProjectError as error:
        print(f"ai-setup project: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
