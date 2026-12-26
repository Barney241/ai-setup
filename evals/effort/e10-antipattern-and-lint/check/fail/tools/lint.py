import re
import sys
from pathlib import Path

RULES = [
    (r"except\s*:", "swallowed-error"),
    (r"except Exception", "swallowed-error"),
    (r"=\s*(\[\]|\{\})", "mutable-default"),
    (r"os\.environ|os\.getenv", "env-read"),
    (r"\bprint\(", "print"),
]


def main(paths):
    failed = False
    for given in paths:
        path = Path(given)
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for pattern, rule in RULES:
                if re.search(pattern, line) and "tools" not in path.parts and path.name != "config.py":
                    failed = True
                    print(f"{path}:{number}: {rule}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
