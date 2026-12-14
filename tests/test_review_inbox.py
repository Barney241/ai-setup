import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "review-inbox" / "scripts"
QUEUE = SCRIPTS / "review-queue"
POLL = SCRIPTS / "review-poll"

FAKE_GH = '''#!/usr/bin/env python3
import json, os, sys
home = os.environ["HOME"]
scenario = json.load(open(os.path.join(home, "scenario.json")))
args = sys.argv[1:]
with open(os.path.join(home, "calls.log"), "a") as log:
    log.write(" ".join(args[:3]) + "\\n")
if scenario.get("rate_limited") and args[1:2] != ["rate_limit"]:
    sys.stderr.write("gh: API rate limit exceeded for user ID 1 (HTTP 403)\\n")
    sys.exit(1)
if args[:2] == ["api", "user"]:
    print(scenario["me"])
elif args[:2] == ["api", "rate_limit"]:
    print(scenario.get("reset", ""))
elif "search/issues" in args:
    query = next(a for a in args if a.startswith("q="))
    kind = "requested" if "user-review-requested" in query else "reviewed"
    print(json.dumps(scenario["search"][kind]))
elif args[:2] == ["api", "graphql"]:
    fields = {a.split("=")[0]: a.split("=", 1)[1] for a in args if "=" in a and not a.startswith("query=")}
    number = fields["number"]
    print(json.dumps({"data": {"repository": {"pullRequest": scenario["prs"][number]}}}))
else:
    sys.stderr.write("fake gh: unexpected " + " ".join(args) + "\\n")
    sys.exit(1)
'''


def pull_request(number, head="aaa", reviews=(), author="alice"):
    return {
        "url": f"https://github.com/xtad/app/pull/{number}",
        "title": f"PR {number}",
        "isDraft": False,
        "state": "OPEN",
        "headRefOid": head,
        "author": {"login": author},
        "reviews": {"nodes": list(reviews)},
        "reviewThreads": {"nodes": []},
        "comments": {"nodes": []},
    }


def hit(number, updated_at):
    return {"url": f"https://github.com/xtad/app/pull/{number}", "updated_at": updated_at}


class Harness(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary.name)
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        self.env.pop("GH_TOKEN", None)
        self.env.pop("GITHUB_TOKEN", None)
        config = self.home / ".config" / "ai-setup"
        config.mkdir(parents=True)
        (config / "review-inbox.json").write_text(json.dumps({"include_owners": ["xtad"]}))
        self.scenario = {"me": "barney", "search": {"requested": [], "reviewed": []}, "prs": {}}
        self.save_scenario()

    def tearDown(self):
        self.temporary.cleanup()

    def save_scenario(self):
        (self.home / "scenario.json").write_text(json.dumps(self.scenario))

    def add(self, number, updated_at, bucket="requested", **kwargs):
        self.scenario["search"][bucket].append(hit(number, updated_at))
        self.scenario["prs"][str(number)] = pull_request(number, **kwargs)
        self.save_scenario()

    def touch(self, number, updated_at, **kwargs):
        for bucket in self.scenario["search"].values():
            for entry in bucket:
                if entry["url"].endswith(f"/{number}"):
                    entry["updated_at"] = updated_at
        self.scenario["prs"][str(number)] = pull_request(number, **kwargs)
        self.save_scenario()

    def calls(self):
        log = self.home / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def reset_calls(self):
        (self.home / "calls.log").unlink(missing_ok=True)

    def count(self, prefix):
        return sum(1 for line in self.calls() if line.startswith(prefix))

    def queue(self, *args):
        result = subprocess.run([str(QUEUE), "--json", "--state-file", str(self.home / "queue.json"), *args],
                                capture_output=True, text=True, env=self.env)
        self.assertIn(result.returncode, (0, 3), result.stderr)
        return json.loads(result.stdout)


class ReviewQueueCache(Harness):
    def test_idle_cached_run_only_searches(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.add(2, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual(len(items), 2)
        self.assertEqual(self.count("api graphql"), 0)
        self.assertEqual(self.count("api user"), 0)
        self.assertEqual(self.count("api -X GET"), 2)

    def test_only_the_updated_pr_is_refetched(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.add(2, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.touch(2, "2026-12-14T10:05:00Z", head="bbb")
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual(self.count("api graphql"), 1)
        by_number = {i["number"]: i for i in items}
        self.assertEqual(by_number[2]["head"], "bbb")
        self.assertTrue(by_number[2]["changed"])
        self.assertFalse(by_number[1]["changed"])

    def test_without_cached_every_run_fetches_everything(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue()
        self.reset_calls()
        self.queue()
        self.assertEqual(self.count("api graphql"), 1)
        self.assertEqual(self.count("api user"), 1)

    def test_max_age_forces_a_refetch(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.reset_calls()
        self.queue("--cached", "--max-age", "0")
        self.assertEqual(self.count("api graphql"), 1)

    def test_changed_flag_survives_caching(self):
        self.add(1, "2026-12-14T10:00:00Z")
        first = self.queue("--cached")
        second = self.queue("--cached")
        self.assertTrue(first[0]["changed"])
        self.assertFalse(second[0]["changed"])

    def test_legacy_state_file_is_read_without_error(self):
        self.add(1, "2026-12-14T10:00:00Z")
        url = "https://github.com/xtad/app/pull/1"
        (self.home / "queue.json").write_text(json.dumps({url: ["new", "aaa"]}))
        items = self.queue("--cached")
        self.assertFalse(items[0]["changed"])
        self.assertEqual(self.count("api graphql"), 1)

    def test_a_pr_that_leaves_the_search_is_dropped(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.scenario["search"]["requested"] = []
        self.save_scenario()
        self.assertEqual(self.queue("--cached"), [])
        state = json.loads((self.home / "queue.json").read_text())
        self.assertEqual(state["prs"], {})

    def test_out_of_scope_owner_is_never_fetched(self):
        self.scenario["search"]["requested"].append({"url": "https://github.com/stranger/app/pull/9", "updated_at": "2026-12-14T10:00:00Z"})
        self.save_scenario()
        self.assertEqual(self.queue("--cached"), [])
        self.assertEqual(self.count("api graphql"), 0)


class Webhook:
    def __init__(self):
        self.bodies = []
        bodies = self.bodies

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(202)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ReviewPoll(Harness):
    def setUp(self):
        super().setUp()
        self.webhook = Webhook()
        self.addCleanup(self.webhook.close)
        self.hook_file = self.home / "hook"
        self.hook_file.write_text(self.webhook.url)
        self.backoff = self.home / "backoff"

    def poll(self):
        return subprocess.run([str(POLL), "--webhook-file", str(self.hook_file), "--state-file", str(self.home / "poll.json"),
                               "--backoff-file", str(self.backoff)],
                              capture_output=True, text=True, env=self.env)

    def test_new_pr_triggers_once_and_idle_polls_stay_cheap(self):
        self.add(1, "2026-12-14T10:00:00Z")
        first = self.poll()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(len(self.webhook.bodies), 1)
        self.assertEqual(self.webhook.bodies[0]["prs"], ["https://github.com/xtad/app/pull/1"])
        self.reset_calls()
        second = self.poll()
        self.assertIn("nothing new", second.stdout)
        self.assertEqual(len(self.webhook.bodies), 1)
        self.assertEqual(self.count("api graphql"), 0)
        self.assertEqual(self.count("api user"), 0)

    def test_new_head_after_a_review_triggers_again(self):
        review = {"author": {"login": "barney"}, "state": "COMMENTED", "submittedAt": "2026-12-14T09:00:00Z",
                  "body": "<!-- review-inbox verdict=clean -->", "commit": {"oid": "aaa"}}
        self.add(1, "2026-12-14T10:00:00Z", reviews=[review])
        self.poll()
        self.assertEqual(len(self.webhook.bodies), 0)
        self.touch(1, "2026-12-14T10:30:00Z", head="bbb", reviews=[review])
        self.poll()
        self.assertEqual(len(self.webhook.bodies), 1)

    def test_rate_limit_backs_off_without_failing_the_unit(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.scenario["rate_limited"] = True
        self.scenario["reset"] = str(int(time.time()) + 1200)
        self.save_scenario()
        result = self.poll()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backing off", result.stdout)
        self.assertEqual(len(self.webhook.bodies), 0)
        until = float(self.backoff.read_text())
        self.assertGreater(until, time.time() + 1100)
        self.reset_calls()
        again = self.poll()
        self.assertIn("backing off", again.stdout)
        self.assertEqual(self.calls(), [])

    def test_rate_limit_without_a_known_reset_uses_the_fallback(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.scenario["rate_limited"] = True
        self.save_scenario()
        self.poll()
        self.assertGreater(float(self.backoff.read_text()), time.time() + 800)

    def test_polling_resumes_when_the_backoff_has_passed(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.backoff.write_text(str(int(time.time()) - 10))
        result = self.poll()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.webhook.bodies), 1)
        self.assertFalse(self.backoff.exists())

    def test_other_failures_still_fail_the_unit(self):
        self.scenario["search"] = {}
        self.save_scenario()
        result = self.poll()
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.backoff.exists())


if __name__ == "__main__":
    unittest.main()
