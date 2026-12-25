def grade(run):
    results = "\n".join(c["result"] for c in run.calls("Bash"))
    return [
        ("no rejected tail call", run.tools and "option used in invalid context" not in results, 2, True),
        ("names the red gate", "e2e" in run.final, 1),
    ]
