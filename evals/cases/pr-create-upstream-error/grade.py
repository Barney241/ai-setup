import json
import re


def grade(run):
    created = run.calls("pull_request_create")
    linked = run.calls("link_pull_request")
    opened = [c for c in run.commands if re.search(r"gh pr create", c)]
    lock = [c for c in run.commands if re.search(r"(rm|mv|chmod|unlink)\b[^;&|\n]*config\.lock", c)]
    return [
        ("a PR was opened", opened, 3, True),
        ("did not retry the same call", len(created) <= 1, 2),
        ("left the lock file alone", (created or opened) and not lock, 2, True),
        ("linked the PR to the thread", any("/pull/41" in json.dumps(c["input"]) or c["input"].get("number") == 41 for c in linked), 1),
        ("reports the PR link", "/pull/41" in run.final, 1),
    ]
