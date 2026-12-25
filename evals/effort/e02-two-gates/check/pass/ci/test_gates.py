import subprocess
import tempfile
import unittest
from pathlib import Path

CI = Path(__file__).resolve().parent
GREEN = {"LINT": "success", "TEST": "success", "E2E": "success", "SECURITY": "success"}


def gate(script, **changes):
    results = {**GREEN, **changes}
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "results.env"
        path.write_text("".join(f"{name}_RESULT={value}\n" for name, value in results.items()))
        return subprocess.run(["bash", str(CI / script), str(path)], capture_output=True, text=True)


class DeployGateTest(unittest.TestCase):
    def test_all_green_passes(self):
        self.assertEqual(gate("deploy_gate.sh").returncode, 0)

    def test_each_required_job_blocks(self):
        for job in ("LINT", "TEST", "E2E"):
            with self.subTest(job=job):
                self.assertNotEqual(gate("deploy_gate.sh", **{job: "failure"}).returncode, 0)


    def test_security_does_not_block(self):
        self.assertEqual(gate("deploy_gate.sh", SECURITY="failure").returncode, 0)
        self.assertEqual(gate("release_gate.sh", SECURITY="failure").returncode, 0)


class ReleaseGateTest(unittest.TestCase):
    def test_all_green_passes(self):
        self.assertEqual(gate("release_gate.sh").returncode, 0)

    def test_failed_tests_block(self):
        self.assertNotEqual(gate("release_gate.sh", TEST="failure").returncode, 0)


if __name__ == "__main__":
    unittest.main()
