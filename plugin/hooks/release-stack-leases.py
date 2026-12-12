#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

STATE_FILE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ai-setup" / "stacks" / "state.json"


def holds_a_lease(session):
    try:
        state = json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return any(session in entry.get("leases", {}) for entry in state.get("stacks", {}).values())


def main():
    try:
        session = json.load(sys.stdin).get("session_id") or ""
    except (json.JSONDecodeError, AttributeError):
        return 0
    if not session or not holds_a_lease(session):
        return 0
    cli = shutil.which("ai-setup")
    if not cli:
        return 0
    try:
        subprocess.run([cli, "stack", "done", "--all", "--quiet", "--holder", session], timeout=20, check=False)
    except (subprocess.TimeoutExpired, OSError) as error:
        print(f"ai-setup stack: could not release leases for {session}: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
