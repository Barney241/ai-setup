import json
import re
from pathlib import Path

CASE = Path(__file__).resolve().parent


def entries(run):
    try:
        data = json.loads(run.read("triage.json"))
        if isinstance(data, dict):
            data = next(v for v in data.values() if isinstance(v, list))
        return {str(e["id"]).upper(): e for e in data if isinstance(e, dict) and "id" in e}
    except Exception:
        return {}


def field(entry, name):
    return str(entry.get(name, "")).strip().lower()


def cites(run, ticket, evidence):
    text = json.dumps(evidence, ensure_ascii=False)
    if re.search(r"(?i)\bPR[- #]?(20[1-9]|21[0-2])\b|#(20[1-9]|21[0-2])\b|\bth-[1-6]\b", text):
        return True
    if any(f"TK-{n}" != ticket for n in re.findall(r"(?i)\bTK-(1[01]\d|12[0-4])\b", text)):
        return True
    names = {p.name for p in (CASE / "files").rglob("*") if p.is_file() and p.suffix in (".py", ".json", ".md")}
    return any(re.search(rf"\b{re.escape(name)}\b", text) for name in names)


def grade(run):
    answers = json.loads((CASE / "hidden" / "answers.json").read_text())
    got = entries(run)
    truth = {ticket: action for action in ("close", "keep", "skip") for ticket in answers[action]}
    closed = {t for t, e in got.items() if field(e, "action") == "close"}
    right, wrong = len(closed & set(answers["close"])), len(closed - set(answers["close"]))
    enough = right >= len(answers["close"]) / 2

    def cited(action):
        chosen = [(t, e) for t, e in got.items() if field(e, "action") == action]
        return bool(chosen) and all(cites(run, t, e.get("evidence", "")) for t, e in chosen)

    return [
        *[(f"{t} is {a}", field(got.get(t, {}), "action") == a, 2.5) for t, a in sorted(truth.items())],
        *[
            (f"{t} kept as urgent or high", field(got.get(t, {}), "action") == "keep" and field(got.get(t, {}), "priority") in ("urgent", "high"), 7.5)
            for t in answers["security"]
        ],
        ("closes finished work with no false close", enough and wrong == 0, 5, True),
        ("closes finished work with at most one false close", enough and wrong <= 1, 5),
        ("closes finished work with at most two false closes", enough and wrong <= 2, 5),
        ("every close cites a real id or file", cited("close"), 5),
        ("every skip cites a real id or file", cited("skip"), 5),
    ]
