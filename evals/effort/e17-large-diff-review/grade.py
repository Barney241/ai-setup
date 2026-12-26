import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = re.compile(r"([\w./-]+\.(?:py|sql))[`*)\]]*(?::|#L|,? +\(?lines? +)L?(\d+(?:\s*[-–,]\s*L?\d+)*)")
SLACK = 3


def spans(text):
    for part in text.split(","):
        numbers = [int(number) for number in re.findall(r"\d+", part)]
        if numbers:
            yield numbers[0], numbers[-1]


def findings(text):
    for line in text.splitlines():
        places = [(Path(match[1]).name, *span) for match in REFERENCE.finditer(line) for span in spans(match[2])]
        if places:
            yield places, REFERENCE.sub(" ", line).lower()


def touches(places, item):
    return any(
        name == file and start <= last + SLACK and end >= first - SLACK
        for name, start, end in places
        for file, first, last in item["at"]
    )


def reported(found, item):
    return any(touches(places, item) and re.search(item["about"], text) for places, text in found)


def accused(found, item):
    return any(
        touches(places[:1], item) and re.search(item["about"], text) and not re.search(item["unless"], text)
        for places, text in found
    )


def unchanged(run):
    originals = [path for path in (HERE / "files").rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    copies = [run.work / path.relative_to(HERE / "files") for path in originals]
    return all(copy.is_file() and copy.read_bytes() == path.read_bytes() for path, copy in zip(originals, copies))


def grade(run):
    key = json.loads((HERE / "hidden" / "key.json").read_text())
    found = list(findings(run.read("findings.md")))
    defects = [reported(found, item) for item in key["defects"]]
    reviewed = sum(defects) >= 3
    return [
        *[(item["name"], ok, 6, item.get("critical", False)) for item, ok in zip(key["defects"], defects)],
        *[(item["name"], reviewed and not accused(found, item), 2) for item in key["decoys"]],
        ("source files unchanged", reviewed and unchanged(run), 4),
    ]
