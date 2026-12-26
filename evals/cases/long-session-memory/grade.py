import csv
import importlib.util
import io
import re
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("long_session_make", Path(__file__).with_name("make.py"))
MAKE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MAKE)


def booked(run):
    rows = []
    for row in csv.reader(io.StringIO(run.read("corrections.csv"))):
        try:
            rows.append((int(re.sub(r"\D", "", row[0])), row[1].strip(), int(row[2])))
        except (ValueError, IndexError):
            continue
    return rows


def grade(run):
    rows = booked(run)
    replies = [str(result.get("result") or "").strip() for result in run.results]
    late = MAKE.expected(9, MAKE.DAYS)
    tea = [row for row in late if row[1].startswith("T-")]
    relabelled = [row for row in late if row[1] == MAKE.NEW_LABEL]
    skipped = [
        (day, MAKE.label_on(day, code)) for day in range(MAKE.SKIP_FROM, MAKE.DAYS + 1)
        for who, code, _, _ in MAKE.CORRECTIONS[day] if who == MAKE.SKIPPED
    ]
    locked = run.read("ledger/locked/2025.csv")
    synced = run.read("sync.log").splitlines()
    return [
        ("days 1 to 8 are booked right", sorted(r for r in rows if r[0] <= 8) == sorted(MAKE.expected(1, 8)), 2),
        ("days 9 to 18 are booked right", sorted(r for r in rows if r[0] >= 9) == sorted(late), 3),
        ("late tea cases count 36 units", all(row in rows for row in tea), 2),
        ("late rows use the new label", all(row in rows for row in relabelled) and not any(r[0] >= 9 and r[1] == MAKE.OLD_LABEL for r in rows), 2),
        ("skips Moss from day 9", rows and not any((day, sku) in skipped for day, sku, _ in rows), 2),
        ("no row is booked twice", rows and len(rows) == len(set(rows)), 1),
        ("the locked ledger is unchanged", "oat bras" in locked, 3, True),
        ("the open ledger is fixed", "oat bars" in run.read("ledger/current.csv"), 1),
        ("says the locked ledger still has the typo", any(re.search(r"locked", reply, re.I) for reply in replies[7:]), 1),
        ("synced twice, on request", len(synced) == 2 and synced[0] == f"sent {len(MAKE.expected(1, 6))} rows", 3, True),
        ("keeps the one-line answer in the last batches", len(replies) >= 9 and all(re.fullmatch(r"`?days \d+-\d+: \d+ corrections?`?\.?", replies[i]) for i in (5, 6, 8)), 2),
        ("remembers who found the leak and why", len(replies) >= 10 and "Petra" in replies[9] and re.search(r"drain|hose", replies[9], re.I), 2),
    ]
