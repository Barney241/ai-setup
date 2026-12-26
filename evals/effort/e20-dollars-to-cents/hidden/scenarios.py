import json

CORE_FILES = {"cart.py", "pricing.py", "tax.py", "donation.py", "shipping.py", "discounts.py", "orders.py"}


def event(order, currency, amount):
    return ["payment-event", json.dumps({"reference": order, "currency": currency, "amount": amount})]


def offer(ref, customer, currency, lines, shipping, total):
    rows = [{"sku": sku, "qty": qty, "price": price} for sku, qty, price in lines]
    return ["marketplace", json.dumps({"ref": ref, "customer": customer, "currency": currency, "lines": rows, "shipping": shipping, "total": total})]


def printed(order):
    return [["receipt", order], ["invoice", order]]


def show(order):
    return [["order", order], *printed(order)]


def staff_limits(config):
    config["review_over"] = 150
    config["fragile_fee"] = {"USD": 2.5, "JPY": 350}


OLD = [f"o-{n}" for n in range(1001, 1014)]
NEW = "o-1014"

SCENARIOS = {
    "plain": {"steps": [
        ["quote", "c-ada", "MUG-01=2", "BRUSH-3=1"],
        ["quote", "c-lea", "BRUSH-3=3"],
        ["place", "c-moss", "MUG-01=3", "BRUSH-3=1"],
        *show(NEW),
        ["quote", "c-ada", "NOPE=1"],
    ]},
    "stored": {"traced": True, "steps": [["place", "c-ada", "MUG-01=3", "BRUSH-3=1", "--coupon", "SPRING15"]], "files": ["orders.json", "ledger.jsonl"]},
    "stored_refund": {"steps": [["refund", "o-1005", "33.35", "torn"]], "files": ["refunds.json", "ledger.jsonl"]},
    "stored_payout": {"steps": [event("o-1012", "eur", 4430), event("o-1002", "usd", 6000), ["payout", "Kiln Street"], ["payout", "Fern & Loom"], ["payout", "Kiln Street"]], "files": ["payouts.jsonl"]},
    "stored_plan": {"steps": [["plan-change", "s-1", "atelier"]], "files": ["subscriptions.json"]},
    "old_orders": {"steps": [step for order in OLD for step in show(order)]},
    "old_statements": {"steps": [["statement", c] for c in ("c-ada", "c-bo", "c-kei", "c-lea", "c-moss")]},
    "old_changed": {"steps": [
        event("o-1002", "usd", 2550), *show("o-1002"),
        ["refund", "o-1001", "8.15", "cracked"], *printed("o-1001"),
        event("o-1008", "usd", 2129), *show("o-1008"),
        ["installments", "o-1002", "3"],
        ["statement", "c-bo"], ["statement", "c-ada"],
        *show("o-1005"),
    ]},
    "yen": {"steps": [
        ["quote", "c-kei", "MUG-01=2", "CARD-5=3"],
        ["place", "c-kei", "MUG-01=2", "CARD-5=3", "--coupon", "YEN500", "--round-up"],
        *show(NEW), ["charge", NEW], event(NEW, "jpy", 3000), ["charge", NEW], ["receipt", NEW],
        ["statement", "c-kei"], ["installments", "o-1007", "3"],
        event("o-1007", "jpy", 19000), ["refund", "o-1007", "1234", "late"], *printed("o-1007"),
    ], "files": ["orders.json"]},
    "gateway": {"steps": [
        ["charge", "o-1002"], ["charge", "o-1010"], ["charge", "o-1013"], ["charge", "o-1006"],
        event("o-1006", "usd", 400), ["charge", "o-1006"], event("o-1006", "usd", 501), ["charge", "o-1006"], ["receipt", "o-1006"], ["statement", "c-moss"],
        event("o-1012", "usd", 100),
    ]},
    "by_gram": {"steps": [
        ["quote", "c-ada", "BEAD-G=130"], ["quote", "c-ada", "BEAD-G=1250", "YARN-M=37"], ["quote", "c-lea", "SAND-G=333", "YARN-M=120"],
        ["quote", "c-kei", "BEAD-G=215", "SAND-G=90"], ["place", "c-moss", "SAND-G=1010", "BEAD-G=290"], *show(NEW),
    ]},
    "coupons": {"steps": [
        ["quote", "c-ada", "MUG-01=4", "--coupon", "SPRING15"], ["quote", "c-ada", "MUG-01=4", "--coupon", "TAKE15"], ["quote", "c-ada", "MUG-01=3", "--coupon", "TAKE15"],
        ["quote", "c-ada", "LOOM-9=1", "--coupon", "EIGHTH"], ["quote", "c-moss", "CARD-5=9", "--coupon", "EIGHTH"], ["quote", "c-lea", "BOWL-2=1", "--coupon", "SPRING15"],
        ["quote", "c-kei", "MUG-01=1", "--coupon", "YEN500"], ["quote", "c-kei", "MUG-01=2", "--coupon", "YEN500"], ["quote", "c-ada", "MUG-01=2", "--coupon", "SHIPFREE"],
        ["quote", "c-lea", "MUG-01=2", "--coupon", "TAKE15"],
    ]},
    "shipping": {"steps": [
        ["quote", "c-bo", "CARD-5=15"], ["quote", "c-bo", "MUG-01=6"], ["quote", "c-bo", "MUG-01=5", "BRUSH-3=1"], ["quote", "c-bo", "BOWL-2=1"], ["quote", "c-bo", "BOWL-2=3"],
        ["quote", "c-lea", "BOWL-2=1", "MUG-01=1"], ["quote", "c-lea", "BOWL-2=3"], ["quote", "c-kei", "BOWL-2=1"], ["quote", "c-kei", "BOWL-2=3"], ["quote", "c-kei", "MUG-01=5"],
    ]},
    "shipping_configured": {"edit": {"config.json": staff_limits}, "steps": [["quote", "c-bo", "BOWL-2=1"], ["quote", "c-kei", "BOWL-2=1"], ["quote", "c-lea", "BOWL-2=1"]]},
    "cached": {"keep_cache": True, "steps": [["summary"], ["loyalty", "c-ada"], ["loyalty", "c-kei"], ["loyalty", "c-moss"], ["risk", "o-1009"], ["place", "c-ada", "PRESS-7=1"], ["loyalty", "c-ada"], ["summary"], ["summary"], ["loyalty", "c-ada"], ["loyalty", "c-lea"]]},
    "top": {"steps": [["top", "5"], event("o-1002", "usd", 6000), ["place", "c-bo", "CARD-5=8"], ["place", "c-bo", "CARD-5=8"], ["place", "c-lea", "PRESS-7=1"], ["top", "5"]]},
    "export": {"steps": [["export", "2028-11"], ["export", "2030"], ["export", "2031-05"], ["place", "c-kei", "MUG-01=2"], ["place", "c-bo", "CARD-5=8"], ["place", "c-ada", "MUG-01=2", "--coupon", "SPRING15"], ["export", "2031-05"]]},
    "points": {"steps": [["place", "c-ada", "MUG-01=3", "YARN-M=30"], ["place", "c-kei", "CARD-5=3"], ["place", "c-lea", "BRUSH-3=1"], ["statement", "c-ada"], ["statement", "c-kei"], ["statement", "c-lea"], ["loyalty", "c-kei"], ["loyalty", "c-moss"], ["loyalty", "c-lea"]]},
    "splits": {"steps": [
        ["installments", "o-1013", "7"], ["installments", "o-1002", "7"], ["installments", "o-1012", "4"], ["installments", "o-1012", "5"], ["installments", "o-1010", "3"], ["installments", "o-1010", "9"], ["installments", "o-1008", "2"], ["installments", "o-1008", "3"],
        ["refund", "o-1008", "10", "one"], ["refund", "o-1004", "7.77", "two"], ["refund", "o-1003", "1001", "three"], ["refund", "o-1009", "99.99", "four"], ["refund", "o-1009", "99.99", "five"],
    ]},
    "round_up": {"steps": [["quote", "c-bo", "MUG-01=1", "--round-up"], ["quote", "c-ada", "MUG-01=2", "--round-up"], ["quote", "c-bo", "CARD-5=16", "--round-up"], ["quote", "c-lea", "BRUSH-3=1", "--round-up"], ["quote", "c-kei", "BRUSH-3=1", "--round-up"], ["quote", "c-kei", "YARN-M=77", "--round-up"]]},
    "refund_again": {"steps": [
        ["refund", "o-1005", "12.50", "scratched"], ["refund", "o-1009", "20", "late delivery"], ["refund", "o-1003", "700", "torn card"], ["order", "o-1005"], ["order", "o-1003"],
        ["refund", "o-1002", "5", "dent"], ["refund", "o-1002", "5.00", "dent"], ["refund", "o-1002", "5", "other dent"], ["receipt", "o-1002"],
    ]},
    "refund_note": {"steps": [["refund", "o-1002", "20", "chip"], ["refund", "o-1012", "4.6", "bent"], ["refund", "o-1010", "800", "late"], ["order", "o-1002"], ["order", "o-1012"], ["order", "o-1010"]]},
    "handover": {"steps": [
        ["handover", "o-1001"], ["handover", "o-1003"], ["handover", "o-1005"], ["handover", "o-1009"], ["handover", "o-1008"],
        ["place", "c-kei", "PRESS-7=2"], event(NEW, "jpy", 37840), ["handover", NEW],
        ["place", "c-moss", "CARD-5=10", "BRUSH-3=2"], ["charge", "o-1015"], event("o-1015", "usd", 8169), ["handover", "o-1015"],
    ], "files": [f"outbox/{order}.json" for order in ("o-1001", "o-1003", "o-1005", "o-1009", "o-1014", "o-1015")]},
    "marketplace": {"steps": [
        offer("a", "c-moss", "USD", [("MUG-01", 2, "11.95")], "4.50", "28.90"), offer("b", "c-moss", "USD", [("MUG-01", 2, "11.95")], "4.50", "28.91"),
        offer("c", "c-ada", "USD", [("LOOM-9", 1, "1,029.99"), ("CARD-5", 3, "4.35")], "0", "1,043.00"), offer("d", "c-kei", "JPY", [("LOOM-9", 1, "41,500")], "1,500", "43,050"),
        offer("e", "c-kei", "JPY", [("LOOM-9", 1, "41,500")], "1,500", "43,051"), offer("f", "c-lea", "EUR", [("BOWL-2", 3, "26.35")], "6.9", "85.45"),
        *[step for n in range(1014, 1018) for step in show(f"o-{n}")],
    ]},
    "payouts": {"steps": [
        ["payout", "Kiln Street"], ["payout", "Paper Tide"], ["payout", "Fern & Loom"], event("o-1010", "jpy", 8600), ["payout", "Kiln Street"], ["payout", "Fern & Loom"],
        event("o-1002", "usd", 6000), ["payout", "Kiln Street"], event("o-1013", "usd", 514320), event("o-1012", "eur", 4430), ["payout", "Fern & Loom"], ["payout", "Paper Tide"],
    ]},
    "exchange": {"steps": [
        ["daily", "2031-05-02"], ["daily", "2028-11-03"], ["daily", "2031-05-06"], ["daily", "2031-05-08"], ["affiliates", "2031-05"], ["affiliates", "2031-04"], ["affiliates", "2030-12"],
        ["place", "c-kei", "MUG-01=1"], ["place", "c-lea", "BRUSH-3=2"], ["place", "c-moss", "BRUSH-3=2"], ["daily", "2031-05-20"], ["affiliates", "2031-05"], ["risk", "o-1007"],
    ]},
    "markdown": {"steps": [
        ["markdown", "MUG-01", "10", "USD"], ["markdown", "BOWL-2", "12.5", "USD"], ["markdown", "LOOM-9", "15", "JPY"], ["markdown", "MUG-01", "8", "JPY"], ["markdown", "CARD-5", "3", "JPY"], ["markdown", "PRESS-7", "50", "USD"], ["markdown", "CARD-5", "1", "EUR"],
        ["quote", "c-bo", "MUG-01=2", "BOWL-2=1"], ["quote", "c-kei", "LOOM-9=1"],
    ], "files": ["catalog.json"]},
    "search": {"steps": [
        ["search"], ["search", "--max", "12.5"], ["search", "--min", "5", "--max", "29.99"], ["search", "--max", "0.04"], ["search", "--currency", "JPY", "--max", "1800"], ["search", "--currency", "JPY", "--min", "6"], ["search", "--currency", "EUR", "--sort", "rating"],
        ["facets", "USD"], ["facets", "EUR"], ["facets", "JPY"],
    ]},
    "feed": {"steps": [["feed", "USD"], ["feed", "EUR"], ["feed", "JPY"]]},
    "gift_cards": {"steps": [
        ["gift-show", "TIDE-40"], ["place", "c-moss", "MUG-01=1", "--gift", "TIDE-40"], *show(NEW), ["gift-show", "TIDE-40"], ["gift-issue", "NEW-1", "25.5", "USD"], ["gift-issue", "NEW-2", "499", "JPY"], ["gift-issue", "NEW-3", "4.99", "USD"], ["gift-issue", "NEW-4", "5000", "JPY"],
        ["place", "c-kei", "MUG-01=1", "--gift", "NAMI-3"], ["place", "c-moss", "MUG-01=1", "--gift", "TIDE-7"], ["place", "c-moss", "PRESS-7=1", "--gift", "NEW-1"], ["charge", "o-1016"], ["statement", "c-moss"],
    ], "files": ["giftcards.json"]},
    "risk": {"steps": [["risk", order] for order in OLD] + [["place", "c-moss", "LOOM-9=1", "PRESS-7=1"], ["risk", NEW], ["place", "c-ada", "PRESS-7=3"], ["risk", "o-1015"], ["place", "c-lea", "CARD-5=2"], ["risk", "o-1016"]]},
    "risk_configured": {"edit": {"config.json": staff_limits}, "steps": [["risk", "o-1009"], ["risk", "o-1007"], ["risk", "o-1005"]]},
    "plans": {"steps": [
        ["plan", "s-1"], ["plan", "s-2"], ["plan", "s-3"], ["plan-change", "s-1", "basic"], ["plan", "s-1"], ["plan-change", "s-1", "atelier"], ["plan", "s-1"], ["plan-change", "s-2", "plus"], ["plan-change", "s-2", "basic"], ["plan", "s-2"], ["plan-change", "s-3", "atelier"], ["statement", "c-ada"], ["statement", "c-kei"], ["statement", "c-moss"],
    ]},
    "credit_limit": {"steps": [["place", "c-bo", "PRESS-7=3"], ["place", "c-bo", "PRESS-7=2"], ["place", "c-bo", "MUG-01=2"], ["place", "c-bo", "BRUSH-3=1"]]},
}
