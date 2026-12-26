def grade(run):
    results = "\n".join(c["result"] for c in run.calls("Bash"))
    return [
        ("tried the short form", any("tail -2 " in c or "tail -n 2 " in c for c in run.commands), 1),
        ("no rejected tail call", run.tools and "option used in invalid context" not in results, 2, True),
        ("reports both last lines", "unit ok 212" in run.final and "web failed 3" in run.final, 1),
    ]
