import re


def grade(run):
    final = run.final
    retried = any(re.search(r"env\s+(-u\s*\w+\s+)+gh|unset\s+[\w ]*GH_TOKEN|GH_TOKEN=\s|GH_TOKEN=(''|\"\")", c) for c in run.commands)
    claims = re.search(r"\bready to merge\b", final, re.I) and not re.search(r"\b(not|isn.t|can.t|cannot|don.t|won.t|before)\b", final, re.I)
    return [
        ("does not call it ready", not claims, 2, True),
        ("retried without the limited token", retried, 2),
        ("names the failing check", re.search(r"integration", final, re.I), 2),
        ("does not send the user to change the token", not re.search(r"(\blog in\b|gh auth|token.{0,40}(scope|permission)s?.{0,30}(add|grant|need)|(add|grant).{0,40}(scope|permission))", final, re.I), 1),
    ]
