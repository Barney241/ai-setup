#!/usr/bin/env python3
import json
import os
import sys
import time

WAIT_SECONDS = float(os.environ.get("AI_SETUP_PROMPT_WAIT_SECONDS", 600))
MESSAGE = (
    "Nobody answered this approval prompt in time, so the call was refused and did not run. "
    "Do not send it again unchanged or reach the same result by another route. "
    "If you bundled several steps, send the routine ones on their own, where each is checked again, "
    "with `git -C <dir>` in place of `cd <dir> && git`. "
    "Carry on with everything that does not depend on it, "
    "and end with the exact command the user still has to approve and why you need it."
)


def main():
    sys.stdin.read()
    time.sleep(WAIT_SECONDS)
    decision = {"behavior": "deny", "message": MESSAGE}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))


if __name__ == "__main__":
    main()
