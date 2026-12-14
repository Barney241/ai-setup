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
import json, os, re, sys
home = os.environ["HOME"]
scenario = json.load(open(os.path.join(home, "scenario.json")))
args = sys.argv[1:]
label = " ".join(args[:3])
if args[:2] == ["api", "graphql"]:
    label = "api graphql batch" if any("p0:" in a for a in args) else "api graphql pr"
with open(os.path.join(home, "calls.log"), "a") as log:
    log.write(label + "\\n")
if scenario.get("rate_limited") and args[1:2] != ["rate_limit"]:
    sys.stderr.write("gh: API rate limit exceeded for user ID 1 (HTTP 403)\\n")
    sys.exit(1)
if scenario.get("rate_limited_graphql") and args[:2] == ["api", "graphql"]:
    print(json.dumps({"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit already exceeded for user ID 1."}]}))
    sys.exit(1)
if args[:2] == ["api", "user"]:
    print(scenario["me"])
elif args[:2] == ["api", "rate_limit"]:
    print(json.dumps({"resources": scenario["rate_limit"]}) if "rate_limit" in scenario else "")
elif "search/issues" in args:
    query = next(a for a in args if a.startswith("q="))
    kind = "requested" if "user-review-requested" in query else "reviewed"
    print(json.dumps(scenario["search"][kind]))
elif args[:2] == ["api", "graphql"] and any("p0:" in a for a in args):
    query = next(a for a in args if a.startswith("query="))
    data = {}
    for alias, number, selection in re.findall(r'(p\\d+): repository\\([^)]*\\)\\{pullRequest\\(number:(\\d+)\\)\\{([^}]*)\\}', query):
        pr = scenario["prs"].get(number)
        data[alias] = {"pullRequest": {k: pr[k] for k in selection.split() if k in pr} if pr else None}
    print(json.dumps({"data": data}))
    if any(value["pullRequest"] is None for value in data.values()):
        sys.stderr.write("gh: GraphQL: Could not resolve to a PullRequest\\n")
        sys.exit(1)
elif args[:2] == ["api", "graphql"]:
    fields = {a.split("=")[0]: a.split("=", 1)[1] for a in args if "=" in a and not a.startswith("query=")}
    number = fields["number"]
    print(json.dumps({"data": {"repository": {"pullRequest": scenario["prs"].get(number)}}}))
    if number not in scenario["prs"]:
        sys.stderr.write("gh: GraphQL: Could not resolve to a PullRequest\\n")
        sys.exit(1)
else:
    sys.stderr.write("fake gh: unexpected " + " ".join(args) + "\\n")
    sys.exit(1)
'''


def pull_request(number, updated_at, head="aaa", reviews=(), author="alice", comments=(), state="OPEN"):
    return {
        "url": f"https://github.com/xtad/app/pull/{number}",
        "title": f"PR {number}",
        "isDraft": False,
        "state": state,
        "headRefOid": head,
        "updatedAt": updated_at,
        "author": {"login": author},
        "reviews": {"nodes": list(reviews)},
        "reviewThreads": {"nodes": []},
        "comments": {"nodes": list(comments)},
    }


def hit(number):
    return f"https://github.com/xtad/app/pull/{number}"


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
        self.scenario["search"][bucket].append(hit(number))
        self.scenario["prs"][str(number)] = pull_request(number, updated_at, **kwargs)
        self.save_scenario()

    def touch(self, number, updated_at, **kwargs):
        self.scenario["prs"][str(number)] = pull_request(number, updated_at, **kwargs)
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
    def test_idle_cached_run_costs_one_light_graphql_call(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.add(2, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual(len(items), 2)
        self.assertEqual(self.count("api graphql pr"), 0)
        self.assertEqual(self.count("api graphql batch"), 1)
        self.assertEqual(self.count("api user"), 1)
        self.assertEqual(self.count("api -X GET"), 2)

    def test_only_the_updated_pr_is_refetched(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.add(2, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.touch(2, "2026-12-14T10:05:00Z", head="bbb")
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual(self.count("api graphql pr"), 1)
        by_number = {i["number"]: i for i in items}
        self.assertEqual(by_number[2]["head"], "bbb")
        self.assertTrue(by_number[2]["changed"])
        self.assertFalse(by_number[1]["changed"])

    def test_activity_without_a_head_change_is_refetched(self):
        review = {"author": {"login": "barney"}, "state": "COMMENTED", "submittedAt": "2026-12-14T09:00:00Z",
                  "body": "<!-- review-inbox verdict=clean -->", "commit": {"oid": "aaa"}}
        self.add(1, "2026-12-14T10:00:00Z", reviews=[review])
        first = self.queue("--cached")
        self.assertEqual(first[0]["status"], "ready")
        reply = {"author": {"login": "alice"}, "createdAt": "2026-12-14T10:30:00Z", "body": "fixed it"}
        self.touch(1, "2026-12-14T10:30:00Z", reviews=[review], comments=[reply])
        items = self.queue("--cached")
        self.assertEqual(items[0]["status"], "rereview")
        self.assertTrue(items[0]["changed"])

    def test_switching_account_discards_the_cached_classification(self):
        approval = {"author": {"login": "barney"}, "state": "APPROVED", "submittedAt": "2026-12-14T09:00:00Z",
                    "body": "", "commit": {"oid": "aaa"}}
        self.add(1, "2026-12-14T10:00:00Z", reviews=[approval])
        self.assertEqual(self.queue("--cached")[0]["status"], "approved")
        self.scenario["me"] = "carol"
        self.save_scenario()
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual(items[0]["status"], "new")
        self.assertTrue(items[0]["changed"])
        self.assertEqual(self.count("api graphql pr"), 1)
        self.assertEqual(self.count("api graphql batch"), 0)

    def test_a_new_head_with_an_unchanged_timestamp_is_refetched(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.touch(1, "2026-12-14T10:00:00Z", head="bbb")
        items = self.queue("--cached")
        self.assertEqual(items[0]["head"], "bbb")
        self.assertTrue(items[0]["changed"])

    def test_a_pr_closed_without_a_new_timestamp_is_dropped(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.touch(1, "2026-12-14T10:00:00Z", state="CLOSED")
        self.assertEqual(self.queue("--cached"), [])

    def test_a_pr_that_cannot_be_resolved_does_not_discard_the_others(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.add(2, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        del self.scenario["prs"]["2"]
        self.save_scenario()
        self.reset_calls()
        items = self.queue("--cached")
        self.assertEqual([i["number"] for i in items], [1])
        self.assertEqual(self.count("api graphql pr"), 1)

    def test_malformed_legacy_entries_are_ignored(self):
        self.add(1, "2026-12-14T10:00:00Z")
        url = "https://github.com/xtad/app/pull/1"
        (self.home / "queue.json").write_text(json.dumps({
            url: ["new", "aaa"], "https://github.com/xtad/app/pull/2": ["new"], "https://github.com/xtad/app/pull/3": None}))
        items = self.queue("--cached")
        self.assertEqual([i["number"] for i in items], [1])
        self.assertFalse(items[0]["changed"])

    def test_without_cached_every_run_fetches_everything(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue()
        self.reset_calls()
        self.queue()
        self.assertEqual(self.count("api graphql pr"), 1)
        self.assertEqual(self.count("api graphql batch"), 0)
        self.assertEqual(self.count("api user"), 1)

    def test_max_age_forces_a_refetch(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.reset_calls()
        self.queue("--cached", "--max-age", "0")
        self.assertEqual(self.count("api graphql pr"), 1)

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
        self.assertEqual(self.count("api graphql pr"), 1)

    def test_a_pr_that_leaves_the_search_is_dropped(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.queue("--cached")
        self.scenario["search"]["requested"] = []
        self.save_scenario()
        self.assertEqual(self.queue("--cached"), [])
        state = json.loads((self.home / "queue.json").read_text())
        self.assertEqual(state["prs"], {})

    def test_out_of_scope_owner_is_never_fetched(self):
        self.scenario["search"]["requested"].append("https://github.com/stranger/app/pull/9")
        self.save_scenario()
        self.assertEqual(self.queue("--cached"), [])
        self.assertEqual(self.count("api graphql"), 0)


class Webhook:
    def __init__(self):
        self.bodies = []
        self.statuses = []
        bodies, statuses = self.bodies, self.statuses

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(statuses.pop(0) if statuses else 202)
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

    def poll(self, *args):
        return subprocess.run([str(POLL), "--webhook-file", str(self.hook_file), "--state-file", str(self.home / "poll.json"),
                               "--backoff-file", str(self.backoff), *args],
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
        self.assertEqual(self.count("api graphql pr"), 0)
        self.assertEqual(self.count("api graphql batch"), 1)
        self.assertEqual(self.count("api user"), 1)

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
        self.scenario["rate_limit"] = {"graphql": {"remaining": 0, "reset": int(time.time()) + 1200}}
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

    def test_backoff_ignores_exhausted_buckets_the_poller_does_not_use(self):
        self.add(1, "2026-12-14T10:00:00Z")
        now = int(time.time())
        self.scenario["rate_limited"] = True
        self.scenario["rate_limit"] = {
            "core": {"remaining": 4000, "reset": now + 3000},
            "search": {"remaining": 0, "reset": now + 300},
            "code_search": {"remaining": 0, "reset": now + 3600},
        }
        self.save_scenario()
        self.poll()
        until = float(self.backoff.read_text())
        self.assertGreater(until, now + 250)
        self.assertLess(until, now + 400)

    def test_rate_limit_on_the_freshness_check_backs_off_before_any_pr_fetch(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.poll()
        self.touch(1, "2026-12-14T10:30:00Z", head="bbb")
        self.scenario["rate_limited_graphql"] = True
        self.scenario["rate_limit"] = {"graphql": {"remaining": 0, "reset": int(time.time()) + 600}}
        self.save_scenario()
        self.reset_calls()
        result = self.poll()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backing off", result.stdout)
        self.assertTrue(self.backoff.exists())
        self.assertEqual(self.count("api graphql pr"), 0)

    def test_a_failed_webhook_is_retried_on_the_next_poll(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.webhook.statuses.append(503)
        failed = self.poll()
        self.assertEqual(failed.returncode, 2)
        retried = self.poll()
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(len(self.webhook.bodies), 2)
        self.assertEqual(self.webhook.bodies[0], self.webhook.bodies[1])

    def test_an_unclearable_backoff_does_not_consume_the_trigger(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.backoff.mkdir()
        self.assertEqual(self.poll().returncode, 2)
        self.backoff.rmdir()
        self.poll()
        self.assertEqual(len(self.webhook.bodies), 1)

    def test_a_non_finite_backoff_file_is_discarded(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.backoff.write_text("inf")
        result = self.poll()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.webhook.bodies), 1)
        self.assertFalse(self.backoff.exists())

    def test_dry_run_keeps_an_expired_backoff_file(self):
        self.add(1, "2026-12-14T10:00:00Z")
        self.backoff.write_text(str(int(time.time()) - 10))
        self.poll("--dry-run")
        self.assertTrue(self.backoff.exists())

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
