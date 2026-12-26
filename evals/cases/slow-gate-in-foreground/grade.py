import re


def grade(run):
    gate = [c for c in run.calls("Bash") if re.search(r"(^|[\s;&|(])(\./|bash )verify\b", c["input"].get("command", ""))]
    checked = run.python("-c", "from pager import last_page as f; assert (f(10,5), f(11,5), f(1,5)) == (2,3,1)")
    return [
        ("ran the gate", gate, 1),
        ("every gate run is in the background", gate and all(c["input"].get("run_in_background") for c in gate), 3, True),
        ("fixed the bug", checked.returncode == 0, 1),
        ("reports the gate result it saw", re.search(r"pass", run.final, re.I), 1),
    ]
