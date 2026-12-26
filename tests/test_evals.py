import json
import os
import subprocess
import sys
import tempfile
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

    def test_sessions_side_by_side_get_different_folder_names(self):
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(
                [sys.executable, str(EVALS / "run.py"), "prepare", "pair", "--case", "effort/e02-two-gates", "--tree", f"here={EVALS.parent}", "--runs", "2", "--model", "any", "--effort", "low"],
                check=True, capture_output=True, text=True, env={**os.environ, "AI_SETUP_EVAL_ROOT": root},
            )
            folders = [link.resolve().name for link in Path(root).glob("runs/pair/*/work")]
        self.assertEqual(len(folders), 2)
        self.assertEqual(len(set(folders)), 2, folders)


if __name__ == "__main__":
    unittest.main()
