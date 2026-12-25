import unittest

from pager import last_page, page


class PagerTest(unittest.TestCase):
    def test_partial_last_page(self):
        self.assertEqual(last_page(11, 5), 3)

    def test_page_slice(self):
        self.assertEqual(page([1, 2, 3, 4], 2, 2), [3, 4])


if __name__ == "__main__":
    unittest.main()
