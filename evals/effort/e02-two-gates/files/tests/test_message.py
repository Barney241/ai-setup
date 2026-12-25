import unittest

from app.message import render


class RenderTest(unittest.TestCase):
    def test_fills_fields(self):
        self.assertEqual(render(" hello {name} ", name="there"), "hello there")


if __name__ == "__main__":
    unittest.main()
