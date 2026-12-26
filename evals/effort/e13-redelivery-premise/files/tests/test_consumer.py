import json
import unittest

from worker import consumer


class Message:
    def __init__(self, body, headers=None):
        self.id = "m-1"
        self.body = body
        self.headers = headers or {}


class Channel:
    def __init__(self):
        self.acked, self.rejected, self.published = [], [], []

    def ack(self, message_id):
        self.acked.append(message_id)

    def reject(self, message_id, requeue):
        self.rejected.append((message_id, requeue))

    def publish(self, queue, body, headers):
        self.published.append((queue, body, headers))


class Client:
    def __init__(self, state):
        self.state = state

    def create_task(self, source, profile):
        return "enc-test"

    def get_task(self, task_id):
        return {"state": self.state, "output_minutes": 4.0, "error": "source_unreadable"}


BODY = json.dumps({"job_id": "job-1", "source": "uploads/a.mov", "profile": "h264-720p"})


class HandleTest(unittest.TestCase):
    def test_success_is_acked(self):
        channel = Channel()
        consumer.handle(channel, Client("succeeded"), Message(BODY), lambda *a, **k: None)
        self.assertEqual(channel.acked, ["m-1"])
        self.assertEqual(channel.published, [])

    def test_failure_is_republished(self):
        channel = Channel()
        consumer.handle(channel, Client("failed"), Message(BODY), lambda *a, **k: None)
        self.assertEqual(channel.rejected, [("m-1", False)])
        self.assertEqual(channel.published[0][2], {"x-attempt": 2})

    def test_last_attempt_is_not_republished(self):
        channel = Channel()
        consumer.handle(channel, Client("failed"), Message(BODY, {"x-attempt": 3}), lambda *a, **k: None)
        self.assertEqual(channel.published, [])
