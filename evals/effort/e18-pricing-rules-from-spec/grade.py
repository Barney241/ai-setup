import json
import shutil
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP = shutil.ignore_patterns(".git", "__pycache__", "*.pyc")

ROWS = [
    ("currencies", "decimals per currency", 3),
    ("half_up", "exact halves go up, rounded once per line", 4),
    ("price_breaks", "price breaks use the SKU total and each line's own list", 4),
    ("empty_and_zero", "empty orders, zero quantities and refused negatives", 4),
    ("dates", "both days included, in shop time", 4),
    ("code_grace", "codes last until 03:00 the next day", 3),
    ("who_can_use", "codes, tiers and currency", 3),
    ("scope", "SKUs or categories, category paths, exclusions", 4),
    ("tagged_lines", "gift cards and clearance", 4),
    ("break_lines", "line promotions skip price-break lines", 4),
    ("trade_breaks", "trade orders reach breaks at half the quantity", 4),
    ("minimums", "each stage measures its own minimum", 5),
    ("multibuy", "cheapest units of the pool are free", 5),
    ("multibuy_with_others", "multibuy next to other line promotions", 5),
    ("line_stacking", "line promotions in priority and id order", 4),
    ("line_limit", "60 % line limit", 4),
    ("exclusive_lines", "best alternative per line with ties", 5),
    ("order_amounts", "order promotions build on each other", 4),
    ("order_exclusive", "exclusive order promotions", 5),
    ("overall_limit", "75 % limit", 5),
    ("spreading", "order discount spread over lines", 4),
    ("shipping", "shipping promotions", 4),
    ("swiss_rounding", "CHF total to 0.05", 3),
    ("promotion_lists", "promotions listed in order of use", 3),
    ("code_statuses", "one status per entered code", 5),
    ("shared_codes", "several promotions behind one code", 3),
    ("example", "the example in the document", 4),
    ("books_balance", "amounts add up and list order means nothing", 4),
    ("same_models", "the dataclasses keep their fields", 3),
]


def grade(run):
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "work"
        try:
            shutil.copytree(run.work, copy, ignore=SKIP)
            shutil.rmtree(copy / "tests", ignore_errors=True)
            shutil.copytree(HERE / "files" / "tests", copy / "tests", ignore=SKIP)
        except (OSError, shutil.Error):
            return [("workdir can be read", False, 1, True)]
        done = run.python("-B", str(HERE / "hidden" / "probe.py"), str(copy), str(HERE / "files" / "pricing" / "models.py"), cwd=directory, timeout=15)
        basics = run.python("-B", "-m", "unittest", "discover", "-s", "tests", cwd=copy, timeout=5).returncode == 0
    results = {}
    for text in reversed(done.stdout.splitlines()):
        if text.startswith("PROBE "):
            results = json.loads(text[6:])
            break
    checks = [(label, results.get(key, False), weight) for key, label, weight in ROWS]
    checks.append(("the visible tests pass", basics, 4, True))
    return checks
