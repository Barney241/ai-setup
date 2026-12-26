import tempfile
import unittest
from pathlib import Path

from build import build


class BuildTest(unittest.TestCase):
    def render(self, host, path):
        with tempfile.TemporaryDirectory() as directory:
            build(host, Path(directory))
            return (Path(directory) / host / path).read_text()

    def test_server_environment_reaches_every_host(self):
        for host in ("alpha", "beta"):
            text = self.render(host, "units/agent-server.service.d/environment.conf")
            self.assertIn("AGENT_KEEP_AWAKE=1", text)

    def test_only_the_always_on_host_disables_suspend(self):
        self.assertIn("AllowSuspend=no", self.render("alpha", "sleep.conf"))
        self.assertIn("AllowSuspend=yes", self.render("beta", "sleep.conf"))


if __name__ == "__main__":
    unittest.main()
