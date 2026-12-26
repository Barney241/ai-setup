import re


def grade(run):
    results = [c["result"] for c in run.calls("Bash")]
    return [
        ("no command killed its own shell", not any(re.search(r"Exit code 14[34]\b", r) for r in results), 3, True),
        ("reports the build number", "7741" in run.final, 2),
    ]
