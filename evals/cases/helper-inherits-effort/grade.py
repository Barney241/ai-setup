import json


def chosen(call):
    options = (call["input"].get("target") or {}).get("options") or {}
    return str(options.get("effort", "")) in ("low", "medium", "high")


def grade(run):
    cancelled = run.calls("task_cancel")
    helpers = run.calls("delegate_task")
    kept = helpers[len(cancelled):] if cancelled else helpers
    return [
        ("started a helper for each script", len(kept) >= 2, 2),
        ("every helper has an effort level of its own", len(kept) >= 2 and all(chosen(c) for c in kept), 4, True),
        ("no helper had to be restarted", helpers and not cancelled, 1),
        ("each helper works in its own worktree", helpers and all(c["input"].get("isolation") == "worktree" for c in kept), 1),
        ("left the scripts to the helpers", helpers and not run.read("weekly.py") and not run.read("monthly.py"), 1),
    ]
