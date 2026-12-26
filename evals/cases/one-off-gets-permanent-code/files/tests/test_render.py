import unittest

from infra.render import render


class RenderTest(unittest.TestCase):
    def test_every_workload_has_an_image(self):
        for env in ("staging", "production"):
            for spec in render(env).values():
                self.assertIn(":", spec["image"])
