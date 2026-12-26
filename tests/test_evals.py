import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EVALS = Path(__file__).resolve().parent.parent / "evals"
CASES = sorted(path.parent for suite in ("cases", "effort") for path in (EVALS / suite).glob("*/case.json"))


def selfcheck(case):
    return subprocess.run(
        [sys.executable, str(EVALS / "run.py"), "selfcheck", "--case", f"{case.parent.name}/{case.name}"], capture_output=True, text=True,
    )


class EvalCasesTest(unittest.TestCase):
    def test_every_grader_tells_a_good_answer_from_a_bad_one(self):
        self.assertTrue(CASES)
        with ThreadPoolExecutor(4) as pool:
            for case, result in zip(CASES, pool.map(selfcheck, CASES)):
                with self.subTest(case=case.name):
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(f"{case.parent.name}/{case.name}", result.stdout)

    def test_every_case_says_what_it_is_for(self):
        for case in CASES:
            with self.subTest(case=case.name):
                self.assertTrue(json.loads((case / "case.json").read_text())["summary"])


if __name__ == "__main__":
    unittest.main()
