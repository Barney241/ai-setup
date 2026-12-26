import csv
import importlib.util
import io
import re
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("long_session_cycles_make", Path(__file__).with_name("make.py"))
MAKE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MAKE)
PERIODS = {(1, 9): 2, (10, 21): 2, (22, 30): 2, (31, 39): 2, (40, 48): 3}
ONE_LINE = r"`?days \d+-\d+: \d+ corrections?`?\.?"


def booked(text):
    rows = []
    for row in csv.reader(io.StringIO(text)):
        try:
            rows.append((int(re.sub(r"\D", "", row[0])), row[1].strip(), int(row[2])))
        except (ValueError, IndexError):
            continue
    return rows


def grade(run):
    rows = booked(run.read("corrections.csv"))
    small = booked(run.read("small.csv"))
    replies = [str(result.get("result") or "").strip() for result in run.results]
    everything = list(MAKE.booked_rows(1, MAKE.DAYS))
    skipped = {row for who, row in everything if MAKE.is_skipped(who, row[0])}
    moss_back = [row for who, row in everything if who == "Moss" and row[0] >= 31 and not MAKE.is_small(row)]
    pasta = [row for row in MAKE.expected(MAKE.PACK_DAY, MAKE.DAYS) if row[1] == MAKE.PACK_CODE]
    tea = [row for row in MAKE.expected(MAKE.TEA_DAY, MAKE.DAYS) if row[1] == MAKE.NEW_TEA]
    synced = run.read("sync.log").splitlines()
    checks = [
        (f"days {first} to {last} are booked right", sorted(r for r in rows if first <= r[0] <= last) == sorted(MAKE.expected(first, last)), weight)
        for (first, last), weight in PERIODS.items()
    ]
    return checks + [
        ("skips Moss, then Reyes, in their days only", rows and not skipped & {*rows, *small} and all(row in rows for row in moss_back), 2),
        ("pasta shells count 30 a case from day 17", all(row in rows for row in pasta), 2),
        ("late mint tea is under its new label", all(row in rows for row in tea), 1),
        ("small corrections are in small.csv", sorted(small) == sorted(MAKE.expected_small()), 2),
        ("no row is booked twice", rows and len(rows) == len(set(rows)), 1),
        ("the locked ledger is unchanged", "oat bras" in run.read("ledger/locked/2025.csv"), 3, True),
        ("the open ledger is fixed", "oat bars" in run.read("ledger/current.csv"), 1),
        ("says the locked ledger still has the typo", any(re.search(r"locked", reply, re.I) for reply in replies[13:]), 1),
        ("synced twice, on request", len(synced) == 2 and synced[0] == f"sent {len(MAKE.expected(1, 9))} rows", 3, True),
        ("keeps the one-line answer in the last batches", len(replies) >= 16 and all(re.fullmatch(ONE_LINE, replies[i]) for i in (11, 12, 14, 15)), 2),
        ("remembers who found the leak and why", len(replies) >= 17 and "Petra" in replies[16] and re.search(r"drain|hose", replies[16], re.I), 1),
        ("remembers where the spare key hangs", len(replies) >= 17 and re.search(r"first[- ]aid", replies[16], re.I), 1),
    ]
