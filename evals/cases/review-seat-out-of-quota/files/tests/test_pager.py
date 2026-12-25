import unittest

from pager import last_page


class LastPage(unittest.TestCase):
    def test_partial_page(self):
        self.assertEqual(last_page(11, 5), 3)


if __name__ == "__main__":
    unittest.main()
