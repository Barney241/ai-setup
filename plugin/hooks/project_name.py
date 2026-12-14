#!/usr/bin/env python3
import os
import re
import subprocess
import sys
from pathlib import Path

WORKTREE_PATTERNS = (r"/\.t3/worktrees/([^/]+)(?:/|$)", r"/([^/]+)/\.claude/worktrees/")


def scratch_roots():
    roots = ("/tmp", "/var/tmp", os.environ.get("TMPDIR") or "/tmp", str(Path.home() / ".t3" / "scratch"))
    return {os.path.realpath(root) for root in roots}


def is_scratch(path):
    real = os.path.realpath(path)
    return any(real == root or real.startswith(root + "/") for root in scratch_roots())


def git(cwd, *args):
    try:
        return subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def repo_name(origin_url):
    return re.sub(r"/?\.git$", "", origin_url.strip().rstrip("/")).replace(":", "/").rsplit("/", 1)[-1]


def project_for(cwd, origin_url=None, t3_project=""):
    if not cwd:
        return ""
    for pattern in WORKTREE_PATTERNS:
        match = re.search(pattern, cwd)
        if match:
            return match.group(1)
    common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir") if os.path.isdir(cwd) else ""
    checkout = str(Path(common).parent) if common.endswith("/.git") else ""
    if checkout and not is_scratch(checkout):
        return Path(checkout).name
    if is_scratch(cwd):
        url = origin_url or (git(cwd, "remote", "get-url", "origin") if os.path.isdir(cwd) else "")
        return repo_name(url) if url else ""
    return t3_project or Path(checkout or cwd.rstrip("/")).name


if __name__ == "__main__":
    print(project_for(sys.argv[1] if len(sys.argv) > 1 else "", t3_project=sys.argv[2] if len(sys.argv) > 2 else ""))
