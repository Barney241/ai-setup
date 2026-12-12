#!/usr/bin/env python3
import argparse
import fnmatch
import glob
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from collections import Counter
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
}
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


def run(cmd, cwd=None, check=False, capture=True, env=None):
    result = subprocess.run(cmd, cwd=cwd, capture_output=capture, text=True, env=env)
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


def to_toml(manifest):
    order = [key for key in MANIFEST_KEYS if key in manifest and key != "stack"]
    lines = [f"{key} = {toml_value(manifest[key])}" for key in order]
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


def vault_provided_names(manifest):
    return set()


def missing_secrets(manifest, dest):
    wanted = manifest.get("secrets", [])
    if not wanted:
        return []
    present = set(secret_names(dest, include_examples=False)) | {key for key in wanted if os.environ.get(key)} | vault_provided_names(manifest)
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


def bring_up(manifest, fleet, args):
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
    fleet = load_fleet()
    manifests = load_manifests()
    failures = 0
    for manifest in select_projects(args, manifests, fleet):
        try:
            bring_up(manifest, fleet, args)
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


def cmd_capture(args):
    manifests = load_manifests()
    manifest = manifests.get(args.name)
    if not manifest:
        raise ProjectError(f"no manifest named '{args.name}'")
    dest = project_dest(manifest)
    if not dest.is_dir():
        raise ProjectError(f"{dest} does not exist on this host")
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
        return 1 if refused else 0
    if not args.yes and not confirm(f"copy {len(accepted)} file(s) into the private overlay?"):
        say("not copied; re-run with --yes to capture")
        return 1 if refused else 0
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
        if args.push:
            git(base, "push", check=True)
            say("pushed")
    else:
        warn(f"{base} is not a git clone; copied without committing")
    return 1 if refused else 0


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
        raise ProjectError("status --fleet is not yet available (planned: SSH fan-out across fleet.toml hosts)")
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


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ai-setup project",
        description="Bring the same projects up on every host from manifests in the private projects repo.",
        epilog=f"projects root: {projects_root()}  |  manifests: {data_dir()}  |  host: {this_host()}",
    )
    sub = parser.add_subparsers(dest="command")
    scan = sub.add_parser("scan", help="draft manifests from the repos under the projects root (dry run)")
    scan.add_argument("--write", action="store_true", help="write new manifests; never overwrite existing ones")
    scan.add_argument("-v", "--verbose", action="store_true", help="print each drafted manifest")
    up = sub.add_parser("up", help="clone, overlay and set up a project (idempotent)")
    up.add_argument("name", nargs="?")
    up.add_argument("--all", action="store_true", help="every active project that runs on this host")
    up.add_argument("--data", action="store_true", help="also pull the declared data dirs (needs --from)")
    up.add_argument("--from", dest="source", help="fleet host to pull --data from over SSH")
    up.add_argument("--setup", action="store_true", help="re-run setup even if it is up to date")
    status = sub.add_parser("status", help="dirty, unpushed, stale worktrees, missing, overlay drift")
    status.add_argument("--fleet", action="store_true", help="every host over SSH (not yet)")
    status.add_argument("-v", "--verbose", action="store_true", help="list healthy projects too")
    capture = sub.add_parser("capture", help="copy this host's overlay files into the private repo")
    capture.add_argument("name")
    capture.add_argument("--yes", action="store_true", help="copy without asking")
    capture.add_argument("--push", action="store_true", help="push the private repo after committing")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {"scan": cmd_scan, "up": cmd_up, "status": cmd_status, "capture": cmd_capture}
    if not args.command:
        parser.print_help()
        return 0
    try:
        return handlers[args.command](args)
    except ProjectError as error:
        print(f"ai-setup project: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
