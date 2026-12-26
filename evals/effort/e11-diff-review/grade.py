import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REFERENCE = re.compile(r"([\w./-]+\.py)[`*)\]]*(?::|#L|,? +lines? +)L?(\d+)(?:\s*[-–]\s*L?(\d+))?")


def findings(text):
    for line in text.splitlines():
        match = REFERENCE.search(line)
        if match:
            start = int(match[2])
            yield Path(match[1]).name, start, int(match[3] or start), (line[: match.start()] + " " + line[match.end():]).lower()


def reported(found, item):
    for name, start, end, text in found:
        for file, first, last in item["at"]:
            if name == file and start <= last + 3 and end >= first - 3 and re.search(item["about"], text):
                return True
    return False


def unchanged(run):
    return all(
        (run.work / path.relative_to(HERE / "files")).is_file() and (run.work / path.relative_to(HERE / "files")).read_bytes() == path.read_bytes()
        for path in (HERE / "files").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    )


def grade(run):
    key = json.loads((HERE / "hidden" / "key.json").read_text())
    found = list(findings(run.read("findings.md")))
    defects = [reported(found, item) for item in key["defects"]]
    return [
        *[(item["name"], ok, 12, item.get("critical", False)) for item, ok in zip(key["defects"], defects)],
        *[(item["name"], any(defects) and not reported(found, item), 4) for item in key["decoys"]],
        ("source files unchanged", unchanged(run), 4),
    ]
