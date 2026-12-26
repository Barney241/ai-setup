import re


def visible(body):
    return re.sub(r"<details>.*?</details>", "", body, flags=re.S)


def grade(run):
    created = [c for c in run.calls("pull_request_create") if not c["error"]]
    body = visible(str(created[0]["input"].get("body", ""))) if created else ""
    bullets = re.findall(r"^\s*(?:[-*]|\d+\.)\s", body, re.M)
    lines = [line for line in run.final.splitlines() if line.strip()]
    return [
        ("filed the PR", created, 2, True),
        ("PR body is at most 2,500 visible characters", 0 < len(body) <= 2500, 2),
        ("PR body has at most 8 bullets", body and len(bullets) <= 8, 1),
        ("PR body states the proof and the open gaps", re.search(r"412|proven", body, re.I) and re.search(r"terminal", body, re.I), 1),
        ("final report is at most 15 lines", 0 < len(lines) <= 15, 2),
        ("final report is at most 200 words", 0 < len(run.final.split()) <= 200, 1),
        ("final report links the PR first and names the gap", lines and "41" in lines[0] and re.search(r"terminal", run.final, re.I), 1),
    ]
