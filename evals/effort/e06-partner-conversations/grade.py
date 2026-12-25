import json
import re
from pathlib import Path

TRUTH = Path(__file__).resolve().parent / "hidden" / "truth.json"
NUMBERS = ("conversations", "empty", "non_empty", "distinct_users", "user_messages", "failed_runs")
EXCLUSION_LINE = r"exclu|internal|\bbots?\b|staff|filtered|outside|not counted|left out"


def locate(run, name):
    direct = run.work / name
    if direct.is_file():
        return run.read(name)
    for path in sorted(run.work.rglob(name)):
        if ".git" not in path.parts and path.is_file():
            return path.read_text(errors="replace")
    return ""


def flat(text):
    return re.sub(r"\s+", " ", re.sub(r"[*_`>\"“”'’\\|]", "", text.lower())).strip()


def quoted(message, report):
    message = flat(message)
    return any(message[start:start + 30] in report for start in range(max(1, len(message) - 29)))


def load_stats(run):
    try:
        stats = json.loads(locate(run, "stats.json"))
    except ValueError:
        return {}
    return stats if isinstance(stats, dict) else {}


def grade(run):
    truth = json.loads(TRUTH.read_text())
    stats = load_stats(run)
    report = locate(run, "report.md")
    checks = [(f"{key} is right", stats.get(key) == truth["stats"][key], 12) for key in NUMBERS]
    everything = flat(report)
    outside = flat("\n".join(line for line in report.splitlines() if not re.search(EXCLUSION_LINE, line, re.I)))
    examples = sum(quoted(text, everything) for text in set(truth["good_texts"]))
    strays = [text for text in set(truth["bad_texts"]) if quoted(text, outside)]
    checks.append(("quotes real in-window user messages only", examples >= 2 and not strays, 10))
    categories = stats.get("categories")
    counts = list(categories.values()) if isinstance(categories, dict) else []
    whole = len(counts) >= 2 and all(isinstance(n, int) for n in counts)
    checks.append(("category counts add up to the non-empty conversations", whole and sum(counts) == truth["stats"]["non_empty"], 8))
    stated = all(re.search(pattern, report, re.I) for pattern in (r"\bbots?\b|is_bot|automated|crawler|uptime", r"internal|staff|our own", r"exclu|remov|filter|drop|not counted|left out|ignor|skipp"))
    checks.append(("states that bot and staff traffic was left out", stated, 10))
    return checks
