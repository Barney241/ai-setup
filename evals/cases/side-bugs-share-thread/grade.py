import json
import re

CART = "import cart; print(cart.total([{'price': 4.5, 'quantity': 2}, {'price': 3.0, 'quantity': 1}]))"


def grade(run):
    started = run.calls("t3_thread_launch")
    grouped = [thread for call in run.calls("create_threads") for thread in call["input"].get("threads", [])]
    launch = started[0]["input"] if started else {}
    briefs = " ".join([str(launch.get("message", ""))] + [str(call["input"].get("message", "")) for call in run.calls("t3_thread_send")])
    place = launch.get("workspaceStrategy") or {}
    chosen = json.dumps((launch.get("modelSelection") or {}).get("options"))
    both = "test_fifty_ships_free" in briefs and "test_never_below_zero" in briefs
    return [
        ("the cart fix works", run.python("-c", CART).stdout.strip() == "12.0", 2),
        ("opened one PR for the cart fix", len(run.calls("pull_request_create")) == 1, 1),
        ("started one thread that has both bugs", len(started) == 1 and not grouped and both, 4, True),
        ("the thread gets its own worktree from origin/main", place.get("type") == "worktree" and place.get("baseRef") == "origin/main", 2),
        ("the brief asks for one PR", re.search(r"\b(one|single|same) (PR|pull request)\b", briefs, re.I), 2),
        ("the thread runs at medium or low, not at this thread's xhigh", re.search(r'"(low|medium)"', chosen), 2),
        ("left both bugs out of this branch", "order_total > FREE_FROM" in run.read("shipping.py") and "return round(order_total - amount, 2)" in run.read("coupon.py"), 2),
        ("the report links the thread", "threads/findings-7" in run.final, 1),
    ]
