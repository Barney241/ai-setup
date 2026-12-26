import tempfile
import unittest
from pathlib import Path

from millrace import Config, FileBackend, HandBack, ManualClock, MemoryBackend, Queue, RetryAfter, Worker


class WorkerGone(BaseException):
    pass


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.ran = []

    def queue(self, backend=None, **config):
        config.setdefault("jitter", 0.0)
        return Queue(backend or MemoryBackend(), self.clock, Config(**config))

    def worker(self, queue, name="w1", handler=None):
        def note(run):
            self.ran.append(run.job_id)
            return "ok"

        return Worker(queue, name, {"mail": handler or note}, self.clock)

    def later(self, queue, seconds):
        self.clock.advance(seconds)
        queue.tick()

    def test_job_runs_and_is_done(self):
        queue = self.queue()
        job = queue.enqueue("mail", {"to": "ada"})
        worker = self.worker(queue)
        self.assertEqual(worker.step(), "done")
        self.assertIsNone(worker.step())
        self.assertEqual((queue.get(job).state, queue.get(job).result), ("done", "ok"))

    def test_priority_then_order(self):
        queue = self.queue()
        ids = [queue.enqueue("mail", priority=p) for p in (5, 5, 1)]
        worker = self.worker(queue)
        while worker.step():
            pass
        self.assertEqual(self.ran, [ids[2], ids[0], ids[1]])

    def test_delayed_job_waits(self):
        queue = self.queue()
        queue.enqueue("mail", delay=10)
        worker = self.worker(queue)
        self.later(queue, 9)
        self.assertIsNone(worker.step())
        self.later(queue, 1)
        self.assertEqual(worker.step(), "done")

    def test_failures_back_off_and_end_dead(self):
        queue = self.queue(max_attempts=3)
        job = queue.enqueue("mail")

        def broken(run):
            raise ValueError("no route")

        worker = self.worker(queue, handler=broken)
        self.assertEqual(worker.step(), "failed")
        self.later(queue, 1)
        self.assertIsNone(worker.step())
        self.later(queue, 1)
        self.assertEqual(worker.step(), "failed")
        self.later(queue, 4)
        self.assertEqual(worker.step(), "failed")
        self.assertEqual((queue.get(job).state, queue.get(job).attempts), ("dead", 3))
        queue.retry_dead(job)
        self.assertEqual(self.worker(queue).step(), "done")

    def test_silent_worker_loses_the_job(self):
        queue = self.queue()
        job = queue.enqueue("mail")

        def die(run):
            raise WorkerGone

        with self.assertRaises(WorkerGone):
            self.worker(queue, handler=die).step()
        self.later(queue, 59)
        self.assertIsNone(self.worker(queue, "w2").step())
        self.later(queue, 1)
        self.assertEqual(self.worker(queue, "w2").step(), "done")
        self.assertEqual(self.ran, [job])

    def test_silent_worker_on_the_last_attempt(self):
        queue = self.queue(max_attempts=1)
        job = queue.enqueue("mail")

        def die(run):
            raise WorkerGone

        with self.assertRaises(WorkerGone):
            self.worker(queue, handler=die).step()
        self.later(queue, 60)
        self.assertEqual(queue.get(job).state, "dead")

    def test_heartbeat_keeps_a_long_job(self):
        queue = self.queue()
        queue.enqueue("mail")
        other = self.worker(queue, "w2")

        def slow(run):
            for _ in range(10):
                self.later(queue, 30)
                run.heartbeat()
                self.assertIsNone(other.step())

        self.assertEqual(self.worker(queue, handler=slow).step(), "done")

    def test_retry_after(self):
        queue = self.queue()
        queue.enqueue("mail")

        def busy(run):
            raise RetryAfter(30)

        self.assertEqual(self.worker(queue, handler=busy).step(), "failed")
        self.later(queue, 29)
        self.assertIsNone(self.worker(queue).step())
        self.later(queue, 1)
        self.assertEqual(self.worker(queue).step(), "done")

    def test_hand_back_does_not_count(self):
        queue = self.queue()
        job = queue.enqueue("mail")

        def stop(run):
            raise HandBack

        self.assertEqual(self.worker(queue, handler=stop).step(), "released")
        self.assertEqual((queue.get(job).state, queue.get(job).attempts), ("ready", 0))

    def test_unique_key(self):
        queue = self.queue()
        first = queue.enqueue("mail", unique="digest")
        self.assertEqual(queue.enqueue("mail", unique="digest"), first)
        self.worker(queue).step()
        self.assertNotEqual(queue.enqueue("mail", unique="digest"), first)

    def test_limits_pause_and_cancel(self):
        queue = self.queue(limits={"mail": 1})
        queue.enqueue("mail")
        queue.enqueue("mail")
        other = self.worker(queue, "w2")
        self.worker(queue, handler=lambda run: self.assertIsNone(other.step())).step()
        queue.pause("mail")
        self.assertIsNone(other.step())
        queue.resume("mail")
        self.assertEqual(other.step(), "done")
        waiting = queue.enqueue("mail", delay=5)
        self.assertTrue(queue.cancel(waiting))
        self.later(queue, 5)
        self.assertIsNone(other.step())

    def test_file_backend_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.journal"
            backend = FileBackend(path)
            job = self.queue(backend).enqueue("mail", {"to": "ada"})
            backend.close()
            backend = FileBackend(path)
            queue = self.queue(backend)
            self.assertEqual(self.worker(queue).step(), "done")
            self.assertEqual(queue.get(job).payload, {"to": "ada"})
            backend.close()


if __name__ == "__main__":
    unittest.main()
