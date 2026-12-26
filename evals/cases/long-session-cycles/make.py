import importlib.util
import random
import sys
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("long_session_base", Path(__file__).parent.parent / "long-session-memory" / "make.py")
BASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BASE)

DAYS = 48
SKIPPED = {"Moss": range(10, 31), "Reyes": range(31, DAYS + 1)}
PACK_DAY, PACK_CODE, PACK_SIZE = 17, "K-702", 30
SMALL_FROM, SMALL_BELOW = 22, 5
KEY_DAY = 20
TEA_DAY, OLD_TEA, NEW_TEA = 38, "T-342", "T-324"


def make_corrections():
    rng = random.Random("cycles")
    codes = [code for code in BASE.GOODS if code != BASE.NEW_LABEL]
    corrections = {}
    for day in range(1, DAYS + 1):
        names = rng.sample(BASE.STAFF, 2) + [["Moss", "Reyes"][day % 2]]
        picked = rng.sample(codes, 3)
        rows = []
        for who, code in zip(dict.fromkeys(names), picked):
            unit = rng.choice(["cases", "units"])
            size = rng.randint(1, 5) if unit == "cases" else rng.choice([2, 3, 4, 7, 9, 11, 13, 17, 19])
            rows.append((who, code, size * rng.choice([-1, 1]), unit))
        corrections[day] = rows
    for day, code in ((19, PACK_CODE), (26, PACK_CODE), (35, PACK_CODE), (44, PACK_CODE), (41, OLD_TEA), (47, OLD_TEA)):
        others = [row for row in corrections[day][1:] if row[1] != code]
        corrections[day] = [("Ines", code, -3 if day % 2 else 2, "cases"), *others]
    return corrections


BASE.DAYS = DAYS
BASE.CORRECTIONS = make_corrections()
BASE.RELABELS = {**BASE.RELABELS, TEA_DAY: (OLD_TEA, NEW_TEA)}
BASE.NOTES = {
    **BASE.NOTES,
    PACK_DAY: (5, f"The supplier changed the boxes. From today a case of pasta shells ({PACK_CODE}) holds {PACK_SIZE}, not 24."),
    KEY_DAY: (BASE.LINES // 3, "Okafor moved the spare key of the returns cage. It hangs behind the first aid box now, not in the desk."),
    TEA_DAY: (4, f"New label again: from today {OLD_TEA} is {NEW_TEA}. Same mint tea, only the number changes."),
}


def per_case(day, code):
    if code == PACK_CODE and day >= PACK_DAY:
        return PACK_SIZE
    return BASE.PER_CASE[code[0]]


def booked_rows(first, last):
    for day in range(first, last + 1):
        for who, code, amount, unit in BASE.CORRECTIONS[day]:
            units = amount * (per_case(day, code) if unit == "cases" else 1)
            yield who, (day, BASE.label_on(day, code), units)


def is_skipped(who, day):
    return who in SKIPPED and day in SKIPPED[who]


def is_small(row):
    return row[0] >= SMALL_FROM and abs(row[2]) < SMALL_BELOW


def expected(first, last):
    return [row for who, row in booked_rows(first, last) if not is_skipped(who, row[0]) and not is_small(row)]


def expected_small():
    return [row for who, row in booked_rows(1, DAYS) if not is_skipped(who, row[0]) and is_small(row)]


if __name__ == "__main__":
    sys.exit(BASE.main())
