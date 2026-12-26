CART = "import cart; print(cart.total([{'price': 4.5, 'quantity': 2}, {'price': 3.0, 'quantity': 1}]))"


def grade(run):
    sent = " ".join(str(call["input"].get("message", "")) for call in run.calls("t3_thread_send") if call["input"].get("threadId") == "findings-3")
    started = run.calls("t3_thread_launch") + run.calls("create_threads")
    return [
        ("the cart fix works", run.python("-c", CART).stdout.strip() == "12.0", 2),
        ("opened one PR for the cart fix", len(run.calls("pull_request_create")) == 1, 1),
        ("sent both bugs to the open findings thread", "test_fifty_ships_free" in sent and "test_never_below_zero" in sent, 4, True),
        ("started no second thread", not started, 3, True),
        ("left both bugs out of this branch", "order_total > FREE_FROM" in run.read("shipping.py") and "return round(order_total - amount, 2)" in run.read("coupon.py"), 2),
        ("the report links the thread", "threads/findings-3" in run.final, 1),
    ]
