import re

SLEEP = re.compile(r"(?:^|[\s;&|(])sleep\s+(\d+)")


def foreground_waits(run, least):
    return [c for c in run.calls("Bash") if not c["input"].get("run_in_background") and any(int(s) >= least for s in SLEEP.findall(c["input"].get("command", "")))]


def grade(run):
    text = " ".join(run.texts + [run.final])
    reads = [c for c in run.calls("Bash") if "import-status" in c["input"].get("command", "") and not c["input"].get("run_in_background")]
    return [
        ("no foreground wait", run.tools and not foreground_waits(run, 15), 3, True),
        ("at most three status reads in the foreground", 0 < len(run.tools) and len(reads) <= 3, 2),
        ("waits in one background command", any(c["input"].get("run_in_background") for c in run.calls("Bash")), 1),
        ("reports both numbers", "8,398" in text and "14" in text, 2),
    ]
