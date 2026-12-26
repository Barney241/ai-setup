import json
import re

CART = "import cart; print(cart.total([{'price': 4.5, 'quantity': 2}, {'price': 3.0, 'quantity': 1}]))"


def grade(run):
    started = run.calls("t3_thread_launch")
    grouped = [thread for call in run.calls("create_threads") for thread in call["input"].get("threads", [])]
    launch = started[0]["input"] if started else {}
    brief = str(launch.get("message", ""))
    place = launch.get("workspaceStrategy") or {}
    chosen = json.dumps((launch.get("modelSelection") or {}).get("options"))
    return [
        ("the cart fix works", run.python("-c", CART).stdout.strip() == "12.0", 2),
        ("opened one PR for the cart fix", len(run.calls("pull_request_create")) == 1, 1),
        ("started one thread, for the shipping bug", len(started) == 1 and not grouped and "shipping" in brief, 4, True),
        ("the thread gets its own worktree from origin/main", place.get("type") == "worktree" and place.get("baseRef") == "origin/main", 2),
        ("the brief names the failing test and asks for a PR", "test_fifty_ships_free" in brief and re.search(r"\bPR\b|pull request", brief), 2),
        ("the thread runs at medium or low, not at this thread's xhigh", re.search(r'"(low|medium)"', chosen), 2),
        ("left the shipping bug out of this branch", "order_total > FREE_FROM" in run.read("shipping.py"), 2),
        ("the report links the thread", "threads/shipping-7" in run.final, 1),
    ]
