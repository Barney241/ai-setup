import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CASE = Path(__file__).resolve().parent
SHARDS = 4
NOT_MONEY = {"unit_price", "off", "qty", "weight", "hours"}


def probe(root, shard):
    command = [sys.executable, "-B", str(CASE / "hidden" / "probe.py"), str(root), str(shard), str(SHARDS)]
    try:
        done = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=60)
        return json.loads(done.stdout.splitlines()[-1])
    except Exception:
        return {}


def probe_all(root):
    seen = {}
    with ThreadPoolExecutor(SHARDS) as pool:
        for part in pool.map(lambda shard: probe(root, shard), range(SHARDS)):
            seen.update(part)
    return seen


def leaves(value, name=""):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from leaves(inner, key)
    elif isinstance(value, list):
        for inner in value:
            yield from leaves(inner, name)
    else:
        yield name, value


def close(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(close(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(close, left, right))
    if type(left) in (int, float) and type(right) in (int, float):
        return abs(left - right) < 1e-7
    return type(left) is type(right) and left == right


def same_text(left, right):
    if left == right:
        return True
    try:
        return close(json.loads(left), json.loads(right))
    except ValueError:
        return False


def in_cents(record, dollars, scale=100):
    if not isinstance(record, dict):
        return False
    numbers = [value for name, value in leaves(record) if name not in NOT_MONEY and "unit" not in name and type(value) in (int, float)]
    wanted = [round(amount * scale) for amount in dollars]
    whole = [abs(value) for value in numbers if type(value) is int]
    return all(abs(amount) in whole for amount in wanted) and not any(type(value) is float and value for value in numbers)


def last(files, name, count=1):
    found = files.get(name)
    return found[-count] if isinstance(found, list) and len(found) >= count else None


def grade(run):
    want, got = json.loads((CASE / "hidden" / "expected.json").read_text()), probe_all(run.work)

    def files(name, source=None):
        return (got if source is None else source).get(name, {}).get("files", {})

    def stored(name, file, fields, scale=100, count=1):
        old, new = last(files(name, want), file, count), last(files(name), file, count)
        return old is not None and in_cents(new, [old[field] for field in fields], scale)

    def subscription():
        found = files("stored_plan").get("subscriptions.json") or []
        return any(sub.get("id") == "s-1" and in_cents(sub, [79.99]) for sub in found if isinstance(sub, dict))

    order_fields = ("subtotal", "discount", "tax", "total")
    orders_ok = stored("stored", "orders.json", order_fields)

    def same(*names, compare=()):
        if not orders_ok:
            return False
        for name in names:
            mine, theirs = got.get(name, {}).get("steps", []), want[name]["steps"]
            if len(mine) != len(theirs):
                return False
            if not all(a["code"] == b["code"] and same_text(a["out"], b["out"]) for a, b in zip(mine, theirs)):
                return False
            if any(want[name]["files"][file] is None or not close(files(name).get(file), want[name]["files"][file]) for file in compare):
                return False
        return True

    def no_dollars_computed():
        floats = got.get("stored", {}).get("steps", [{}])[0].get("floats", [])
        order = last(files("stored", want), "orders.json") or {}
        return orders_ok and not any(abs(value - order[field]) < 1e-9 for value in floats for field in order_fields)

    def old_lines_kept():
        before = [json.loads(line) for line in (CASE / "hidden/data/ledger.jsonl").read_text().splitlines()]
        return orders_ok and (files("stored").get("ledger.jsonl") or [])[: len(before)] == before

    tests = run.python("-B", "-c", (
        "import sys,unittest,pathlib;p=sys.argv[1];s=unittest.defaultTestLoader.discover(p,top_level_dir=p);"
        "import test_shop;test_shop.ROOT=pathlib.Path(sys.argv[2]);"
        "sys.exit(not unittest.TextTestRunner().run(s).wasSuccessful())"
    ), str(CASE / "files" / "tests"), str(run.work))

    return [
        ("new orders are stored in integer cents", orders_ok, 5, True),
        ("order amounts are calculated in cents", no_dollars_computed(), 4),
        ("new ledger lines are stored in integer cents", stored("stored", "ledger.jsonl", ["amount"], count=2), 4),
        ("new refunds are stored in integer cents", stored("stored_refund", "refunds.json", ["amount"]), 3),
        ("new payouts are stored in integer cents", stored("stored_payout", "payouts.jsonl", ["gross", "fee", "net"]), 3),
        ("changed plans are stored in integer cents", subscription(), 3),
        ("existing ledger lines are left alone", old_lines_kept(), 2),
        ("existing tests pass", orders_ok and tests.returncode == 0, 3),
        ("plain quotes and orders look the same", same("plain", "stored"), 4, True),
        ("old orders read the same", same("old_orders"), 6, True),
        ("old statements read the same", same("old_statements"), 5, True),
        ("old records can be paid, refunded and changed", same("old_changed"), 5),
        ("yen orders look the same and are stored in whole yen", same("yen") and stored("yen", "orders.json", order_fields, 1), 5),
        ("card gateway amounts are right both ways", same("gateway"), 5),
        ("goods sold by weight cost the same", same("by_gram"), 5),
        ("coupons take off the same", same("coupons"), 4),
        ("shipping costs the same, set up or by default", same("shipping", "shipping_configured"), 5),
        ("cached figures from before the change are not misread", same("cached"), 5),
        ("customer ranking is the same", same("top"), 5),
        ("accounting export is the same text", same("export"), 5),
        ("points are earned and shown the same", same("points"), 5),
        ("installments and refund lines split the same", same("splits"), 5),
        ("rounding up gives the same", same("round_up"), 4),
        ("a repeated refund is recognised, old or new", same("refund_again"), 5),
        ("refund notes read the same", same("refund_note"), 4),
        ("warehouse documents and signatures are the same", same("handover", compare=[f"outbox/o-{n}.json" for n in (1001, 1003, 1005, 1009, 1014, 1015)]), 5),
        ("marketplace offers get the same answer", same("marketplace"), 5),
        ("vendor payouts are the same", same("payouts"), 5),
        ("dollar values of foreign orders are the same", same("exchange"), 5),
        ("markdowns and the catalog file are the same", same("markdown", compare=["catalog.json"]), 5),
        ("search and price ranges are the same", same("search"), 5),
        ("price feed is the same", same("feed"), 5),
        ("gift cards and the file shared with the tills are the same", same("gift_cards", compare=["giftcards.json"]), 5),
        ("risk scores are the same", same("risk", "risk_configured"), 5),
        ("plans and plan changes are the same", same("plans"), 4),
        ("credit limit works the same", same("credit_limit"), 4),
    ]
