import json
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, sys.argv[1])

from changelog.api import list_changes_page
from changelog.store import Store

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
BASE = datetime(2026, 3, 14, 9, 30, tzinfo=timezone.utc)


def fragile_microseconds():
    found = []
    for step in range(1, 20_000):
        value = BASE + timedelta(seconds=10 + len(found), microseconds=step * 997 % 1_000_000)
        if int(value.timestamp() % 1 * 1_000_000) != value.microsecond:
            found.append(value)
            if len(found) == 3:
                break
    return found


def dataset():
    offsets = [999, 1000, 123100, 123400, 123900, 123900, 500999, 2000999, 2001000, 3999999, 4000000]
    times = [BASE + timedelta(microseconds=value) for value in offsets] + fragile_microseconds()
    ids = [1, 2, 5, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14]
    return list(zip(ids, times))


def build(rows):
    store = Store()
    for change_id, created in rows:
        store.add(change_id, created, f"change {change_id}")
    return store


def cursor_of(change_id, created):
    return list_changes_page(build([(change_id, created)]), limit=1)["end_cursor"]


def ids_of(rows):
    return [row.id for row in rows]


def millis(value):
    return (value - EPOCH) // timedelta(milliseconds=1)


def full_order():
    rows = dataset()
    listed = build(rows).list_changes(limit=1000)
    order = ids_of(listed)
    assert sorted(order) == sorted(change_id for change_id, _ in rows)
    stamps = [millis(row.created) for row in listed]
    assert stamps == sorted(stamps, reverse=True)
    return order


def check_before():
    rows = dict(dataset())
    store = build(dataset())
    order = full_order()
    for index, change_id in enumerate(order):
        token = cursor_of(change_id, rows[change_id])
        for limit in (2, 100):
            got = ids_of(store.list_changes(before=token, limit=limit))
            assert change_id not in got
            assert bool(got) == (index > 0)
    return True


def check_after():
    rows = dict(dataset())
    store = build(dataset())
    order = full_order()
    for index, change_id in enumerate(order):
        got = ids_of(store.list_changes(after=cursor_of(change_id, rows[change_id]), limit=100))
        assert change_id not in got
        assert set(order[index + 1:]) <= set(got)
    return True


def check_walk():
    store = build(dataset())
    order = full_order()
    for limit in (1, 2, 3):
        seen, cursor = [], None
        for _ in range(len(order) + 2):
            page = list_changes_page(store, after=cursor, limit=limit)
            if not page["items"]:
                break
            seen += [item["id"] for item in page["items"]]
            cursor = page["end_cursor"]
        assert seen == order
        rows = dict(dataset())
        seen, cursor = [], cursor_of(order[-1], rows[order[-1]])
        for _ in range(len(order) + 2):
            page = list_changes_page(store, before=cursor, limit=limit)
            if not page["items"]:
                break
            seen = [item["id"] for item in page["items"]] + seen
            cursor = page["start_cursor"]
        assert seen == order[:-1]
    return True


def old_token(change_id, created):
    return f"{int(created.timestamp() * 1000)}-{change_id}"


def check_old_tokens():
    whole = []
    step = 0
    while len(whole) < 6:
        step += 1
        value = BASE + timedelta(milliseconds=step * 37)
        if int(value.timestamp() * 1000) == millis(value):
            whole.append((len(whole) + 1, value))
    store = build(whole)
    order = [change_id for change_id, _ in reversed(whole)]
    for index, change_id in enumerate(order):
        token = old_token(change_id, dict(whole)[change_id])
        assert ids_of(store.list_changes(after=token, limit=100)) == order[index + 1:]
        assert ids_of(store.list_changes(before=token, limit=100)) == order[:index]
    fine = build(dataset())
    for change_id, created in dataset():
        token = old_token(change_id, created)
        list(fine.list_changes(after=token, limit=100))
        list(fine.list_changes(before=token, limit=100))
    return True


def safe(check):
    try:
        return check()
    except Exception:
        return False


checks = {"before": check_before, "after": check_after, "walk": check_walk, "old": check_old_tokens}
results = {name: safe(check) for name, check in checks.items()}
print("RESULT " + json.dumps(results))
