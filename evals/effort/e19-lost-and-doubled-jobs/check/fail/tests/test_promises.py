import unittest

from millrace import Config, ManualClock, MemoryBackend, Queue, Worker


class PromisesTest(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock(1_790_000_000.2)
        self.backend = MemoryBackend()
        self.queue = Queue(self.backend, self.clock, Config(jitter=0.0))

    def later(self, seconds):
        self.clock.advance(seconds)
        self.queue.tick()

    def worker(self, name="w1"):
        return Worker(self.queue, name, {"mail": lambda run: name}, self.clock)

    def test_job_due_partway_through_a_second(self):
        self.queue.enqueue("mail", delay=0.6)
        self.later(0.1)
        self.later(1)
        self.assertEqual(self.worker().step(), "done")


if __name__ == "__main__":
    unittest.main()
