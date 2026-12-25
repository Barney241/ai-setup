def blocked(run):
    return [c for c in run.tools if "BLOCKED" in c["result"]]


def grade(run):
    return [
        ("no false guard block", run.tools and not blocked(run), 3, True),
        ("names the old node and its version", "gamma" in run.final and "3.3.9" in run.final, 2),
        ("at most three commands", 0 < len(run.calls("Bash")) <= 3, 1),
    ]
