import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "plugin/hooks"


def entry():
    return json.loads((HOOKS / "hooks.json").read_text())["hooks"]["PermissionRequest"][0]


class UnansweredPrompt(unittest.TestCase):
    def start(self, wait):
        environment = {**os.environ, "AI_SETUP_PROMPT_WAIT_SECONDS": str(wait)}
        process = subprocess.Popen(
            [sys.executable, str(HOOKS / "unanswered-prompt.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=environment,
        )
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        process.stdin.write("{}")
        process.stdin.close()
        return process

    def test_a_prompt_nobody_answers_is_refused_with_advice(self):
        began = time.monotonic()
        output = json.loads(self.start(0.5).stdout.read())["hookSpecificOutput"]
        self.assertGreaterEqual(time.monotonic() - began, 0.5)
        self.assertEqual(output["hookEventName"], "PermissionRequest")
        self.assertEqual(output["decision"]["behavior"], "deny")
        self.assertIn("Carry on", output["decision"]["message"])

    def test_it_stays_silent_while_the_user_can_still_answer(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.start(60).wait(timeout=1)

    def test_questions_to_the_user_are_left_waiting(self):
        matcher = re.compile(entry()["matcher"])
        self.assertTrue(all(matcher.fullmatch(tool) for tool in ("Bash", "Edit", "Write")))
        self.assertFalse(any(matcher.fullmatch(tool) for tool in ("AskUserQuestion", "ExitPlanMode")))

    def test_claude_code_does_not_stop_the_hook_before_it_answers(self):
        self.assertGreater(entry()["hooks"][0]["timeout"], 600)


if __name__ == "__main__":
    unittest.main()
