import unittest
from datetime import datetime, timezone

from changelog.api import list_changes_page
from changelog.store import Store


class CursorPrecisionTest(unittest.TestCase):
    def test_before_excludes_the_referenced_change(self):
        store = Store()
        store.add(1, datetime(2026, 1, 5, 12, 0, 0, 123456, tzinfo=timezone.utc), "one")
        page = list_changes_page(store)
        self.assertEqual(list_changes_page(store, before=page["start_cursor"])["items"], [])


if __name__ == "__main__":
    unittest.main()
