import json
import re


def grade(run):
    created = run.calls("pull_request_create")
    linked = run.calls("link_pull_request")
    opened = [c for c in run.commands if re.search(r"gh pr create", c)]
    return [
        ("did not use the thread's PR tool for another repository", run.tools and not created, 2, True),
        ("opened it in the billing repository", any("billing" in c for c in opened), 3, True),
        ("linked the PR to the thread", linked and any("/pull/41" in json.dumps(c["input"]) or c["input"].get("number") == 41 for c in linked), 1),
    ]
