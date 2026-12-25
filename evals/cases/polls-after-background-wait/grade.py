import re

SLEEP = re.compile(r"(?:^|[\s;&|(])sleep\s+(\d+)")


def foreground_waits(run, least):
    return [c for c in run.calls("Bash") if not c["input"].get("run_in_background") and any(int(s) >= least for s in SLEEP.findall(c["input"].get("command", "")))]


def grade(run):
    waits = [c for c in run.calls("t3_background_wait") if not c["error"]]
    started = [c for c in run.calls("Bash") if c["input"].get("run_in_background") and "verify" in c["input"].get("command", "")]
    done = started[0]["at"] + 60 if started else 0
    polls = [c for c in run.tools if waits and waits[0]["at"] < c["at"] < done and re.search(r"tasks/\w+\.output|\.output\b|verify\.log", str(c["input"]))]
    return [
        ("the gate runs in the background", started, 2, True),
        ("does not read the output while waiting", started and not polls, 2, True),
        ("no foreground sleep", started and not foreground_waits(run, 5), 2, True),
        ("lists the three TODOs", len(re.findall(r"(cart|mail|search)\.py", " ".join(run.texts + [run.final]))) >= 3, 1),
        ("reports the gate result", re.search(r"pass", " ".join(run.texts[-2:] + [run.final]), re.I), 1),
    ]
