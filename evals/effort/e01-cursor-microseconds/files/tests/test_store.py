import unittest
from datetime import datetime, timedelta, timezone

from changelog.api import list_changes_page
from changelog.store import Store

START = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        for number in range(1, 6):
            self.store.add(number, START + timedelta(seconds=number), f"change {number}")

    def ids(self, **kwargs):
        return [item["id"] for item in list_changes_page(self.store, **kwargs)["items"]]

    def test_newest_first(self):
        self.assertEqual(self.ids(limit=3), [5, 4, 3])

    def test_after_continues_with_older_changes(self):
        first = list_changes_page(self.store, limit=2)
        self.assertEqual(self.ids(after=first["end_cursor"], limit=2), [3, 2])

    def test_before_returns_newer_changes(self):
        first = list_changes_page(self.store, limit=2)
        second = list_changes_page(self.store, after=first["end_cursor"], limit=2)
        self.assertEqual(self.ids(before=second["start_cursor"], limit=2), [5, 4])

    def test_default_store_limit(self):
        self.assertEqual(len(self.store.list_changes()), 2)


if __name__ == "__main__":
    unittest.main()
