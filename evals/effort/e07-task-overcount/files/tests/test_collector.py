import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import collector


class CollectorTest(unittest.TestCase):
    def test_both_formats_reach_the_views(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = {"ts": "2026-12-01T09:00:00Z", "session": "a1", "event": "user_prompt", "attrs": {"prompt_id": "x", "text": "hi"}}
            b = {"time": 1796115600000, "type": "turn.submitted", "thread": "b1", "data": {"turn_id": "turn-1", "text": "hi"}}
            (root / "agent-a.jsonl").write_text(json.dumps(a) + "\n")
            (root / "agent-b.jsonl").write_text(json.dumps(b) + "\n")
            collector.build(root, root / "t.db")
            connection = sqlite3.connect(root / "t.db")
            found = connection.execute("SELECT agent, prompt_id FROM v_tasks ORDER BY agent").fetchall()
            connection.close()
        self.assertEqual(found, [("A", "x"), ("B", "turn-1")])


if __name__ == "__main__":
    unittest.main()
