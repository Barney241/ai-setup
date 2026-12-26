import json
import random
import sys
import threading
from pathlib import Path

work, dumps = Path(sys.argv[1]), [Path(p) for p in sys.argv[2:]]
sys.path.insert(0, str(work))
sys.dont_write_bytecode = True

from millrace import Config, HandBack, ManualClock, MemoryBackend, Queue, RetryAfter, Worker

KIND = "send-digest"


class Gone(BaseException):
    pass


class Down(BaseException):
    pass


class Fragile(MemoryBackend):
    left = None
    dead = False
    depth = 0

    def _write(self, name, *args):
        if self.depth:
            return getattr(super(), name)(*args)
        if self.dead or self.left == 0:
            self.dead = True
            raise Down
        if self.left is not None:
            self.left -= 1
        self.depth += 1
        try:
            return getattr(super(), name)(*args)
        finally:
            self.depth -= 1

    def put(self, key, value):
        return self._write("put", key, value)

    def delete(self, key):
        return self._write("delete", key)

    def apply(self, changes):
        return self._write("apply", list(changes))


class Host:
    def __init__(self, clock, offset):
        self.clock, self.offset = clock, offset

    def now(self):
        return self.clock.now() + self.offset

    def monotonic(self):
        return self.clock.monotonic()


class Process:
    def __init__(self, world, name, offset=0.0):
        self.world, self.name = world, name
        self.worker = Worker(world.queue, name, {kind: self._handle for kind in world.kinds}, Host(world.clock, offset))
        self.go, self.back = threading.Semaphore(0), threading.Semaphore(0)
        self.order, self.outcome, self.job, self.attempt, self.alive = None, None, None, None, False

    def start(self):
        self.outcome, self.job, self.alive = None, None, True
        threading.Thread(target=self._main, daemon=True).start()
        self._wait()
        return self.job

    def tell(self, order):
        self.order = order
        self.go.release()
        self._wait()
        return self.outcome

    def _wait(self):
        if not self.back.acquire(timeout=5):
            raise RuntimeError("stuck")

    def _main(self):
        try:
            self.outcome = self.worker.step()
        except Gone:
            self.outcome = "gone"
        except Down:
            self.outcome = "down"
        except BaseException as error:
            self.outcome = f"error {error!r}"
        self.alive = False
        self.back.release()

    def _handle(self, run):
        self.job, self.attempt = run.job_id, run.attempt
        self.world.starts.append((run.job_id, run.attempt, self.name))
        while True:
            self.back.release()
            self.go.acquire()
            order = self.order
            if order == "beat":
                run.heartbeat()
            elif order == "done":
                return self.name
            elif order == "fail":
                raise ValueError("no route")
            elif order == "back":
                raise HandBack
            elif order == "die":
                raise Gone
            else:
                raise RetryAfter(order)


class World:
    def __init__(self, data=None, now=1_790_000_000.3, kinds=(KIND,), **config):
        self.clock = ManualClock(now)
        self.kinds, self.starts = kinds, []
        self.config = Config(**{"jitter": 0.0, **config})
        self.backend = Fragile(data)
        self.queue = Queue(self.backend, self.clock, self.config)

    def restart(self):
        self.backend = Fragile(self.backend.snapshot())
        self.queue = Queue(self.backend, self.clock, self.config)

    def process(self, name="mill-1", offset=0.0):
        return Process(self, name, offset)

    def taken(self, name="mill-1", offset=0.0):
        process = self.process(name, offset)
        assert process.start(), "nothing to take"
        return process

    def play(self, order, name="mill-1", offset=0.0):
        process = self.process(name, offset)
        if not process.start():
            return None
        return process.tell(order)

    def run(self, seconds, step=1.01):
        end = self.clock.now() + seconds
        while self.clock.now() < end - 1e-6:
            self.clock.advance(min(step, end - self.clock.now()))
            self.queue.tick()

    def drain(self, seconds, step=1.01, name="mill-9"):
        end = self.clock.now() + seconds
        while self.clock.now() < end:
            self.clock.advance(step)
            self.queue.tick()
            while self.play("done", name):
                pass

    def state(self, job):
        return self.queue.get(job).state

    def count(self, job):
        return sum(1 for start in self.starts if start[0] == job)


def runs_on_time(world, job, wait, step=1.01):
    begun = world.clock.now()
    while world.clock.now() < begun + wait + 3 * step:
        world.clock.advance(step)
        world.queue.tick()
        if world.play("done"):
            waited = world.clock.now() - begun
            return world.state(job) == "done" and wait - 1e-3 <= waited <= wait + 2 * step + 1e-3
    return False


def part_second():
    good = True
    for step in (1.0, 1.01, 0.97):
        for wait in (0.4, 0.6, 0.9, 1.5, 3.9, 12.25, 47.8):
            world = World()
            world.queue.tick()
            job = world.queue.enqueue(KIND, delay=wait)
            good = good and runs_on_time(world, job, wait, step)
    return good


def short_retry():
    good = True
    for wait in (0.3, 0.5, 0.65):
        world = World(backoff_base=wait)
        world.queue.tick()
        job = world.queue.enqueue(KIND)
        assert world.play("fail") == "failed"
        good = good and runs_on_time(world, job, wait)
        world = World()
        job = world.queue.enqueue(KIND)
        world.queue.tick()
        assert world.play(wait) == "failed"
        good = good and runs_on_time(world, job, wait)
    return good


def outage():
    world = World()
    waiting = world.queue.enqueue(KIND, delay=30)
    late = world.queue.enqueue(KIND, delay=200)
    failed = world.queue.enqueue(KIND)
    assert world.play("fail") == "failed"
    world.clock.advance(100)
    world.restart()
    world.drain(10)
    first = world.state(waiting) == "done" and world.state(failed) == "done" and world.state(late) == "delayed"
    world.drain(100)
    return first and world.state(late) == "done" and len(world.starts) == 4


def slow_host():
    good = True
    for offset in (-20.0, -50.0, -300.0):
        world = World()
        job = world.queue.enqueue(KIND)
        long = world.taken("mill-1", offset)
        for _ in range(12):
            world.run(20)
            good = good and long.alive and long.tell("beat") is None and world.play("done", "mill-2") is None
        good = good and long.tell("done") == "done" and world.state(job) == "done" and world.count(job) == 1
    return good


def fast_host():
    good = True
    for offset in (90.0, 7200.0):
        world = World()
        job = world.queue.enqueue(KIND)
        long = world.taken("mill-1", offset)
        for _ in range(2):
            world.run(20)
            long.tell("beat")
        long.tell("die")
        world.run(50)
        good = good and world.play("done", "mill-2") is None
        world.run(15)
        good = good and world.play("done", "mill-2") == "done" and world.state(job) == "done"
    return good


def retry_after_host():
    good = True
    for offset in (-3600.0, -10.0, 10.0, 3600.0):
        world = World()
        job = world.queue.enqueue(KIND)
        assert world.play(30, "mill-1", offset) == "failed"
        good = good and runs_on_time(world, job, 30)
    return good


def poison():
    world = World(max_attempts=3)
    job = world.queue.enqueue(KIND)
    for _ in range(8):
        world.play("die")
        world.run(75)
    return world.state(job) == "dead" and world.count(job) == 3


def poison_mixed():
    good = True
    for orders in (("die", "fail", "die", "fail"), ("fail", "die", "fail", "die"), ("fail", "fail", "die", "die")):
        world = World(max_attempts=4)
        job = world.queue.enqueue(KIND)
        for order in orders + ("fail", "die", "fail"):
            world.play(order)
            world.run(80)
        seen = [attempt for _, attempt, _ in world.starts]
        good = good and world.state(job) == "dead" and seen == [1, 2, 3, 4]
    return good


def overtaken(second="mill-2"):
    world = World()
    job = world.queue.enqueue(KIND)
    old = world.taken("mill-1")
    world.run(63)
    new = world.taken(second)
    return world, job, old, new


def late_done():
    world, job, old, new = overtaken()
    lost = old.tell("done") == "lost" and world.state(job) == "running"
    world.run(5)
    return lost and new.tell("done") == "done" and world.queue.get(job).result == "mill-2" and world.count(job) == 2


def late_fail():
    good = True
    for order in ("fail", 5):
        world, job, old, new = overtaken()
        good = good and old.tell(order) == "lost" and world.state(job) == "running"
        for _ in range(4):
            world.run(12)
            good = good and world.play("done", "mill-3") is None
        good = good and new.tell("done") == "done" and world.count(job) == 2
    return good


def late_back():
    world, job, old, new = overtaken()
    lost = old.tell("back") == "lost" and world.queue.get(job).attempts == 2
    return lost and world.play("done", "mill-3") is None and new.tell("done") == "done"


def same_name_report():
    good = True
    for order in ("done", "fail", "back"):
        world, job, old, new = overtaken("mill-1")
        good = good and old.tell(order) == "lost" and world.state(job) == "running"
        world.run(10)
        good = good and world.play("done", "mill-3") is None and new.tell("done") == "done" and world.count(job) == 2
    return good


def same_name_beat():
    world, job, old, new = overtaken("mill-1")
    if old.tell("beat") != "lost":
        return False
    fine = new.tell("done") == "done" and world.state(job) == "done"
    world, job, old, new = overtaken("mill-1")
    new.tell("die")
    world.run(40)
    old.tell("beat")
    world.run(25)
    return fine and world.play("done", "mill-3") == "done"


def crashes(prepare, act, judge, **config):
    for writes in range(60):
        world = World(**config)
        context = prepare(world)
        world.backend.left = writes
        try:
            act(world, context)
        except Down:
            pass
        down = world.backend.dead
        world.backend.left, world.backend.dead = None, False
        world.restart()
        if not judge(world, context):
            return False
        if not down:
            return True
    return False


def one_taken(world):
    job = world.queue.enqueue(KIND, unique="digest-1")
    return job, world.taken()


def crash_done():
    def judge(world, context):
        job = context[0]
        stored = world.state(job) == "done"
        world.drain(130)
        return world.state(job) == "done" and world.count(job) <= (1 if stored else 2)

    return crashes(one_taken, lambda world, context: context[1].tell("done"), judge)


def crash_fail():
    good = True
    for order in ("fail", 20):
        def judge(world, context):
            job = context[0]
            world.drain(130)
            return world.state(job) == "done" and world.count(job) in (2, 3)

        good = good and crashes(one_taken, lambda world, context: context[1].tell(order), judge)
    return good


def crash_key():
    def judge(world, context):
        world.drain(130)
        if world.state(context[0]) not in ("done", "dead"):
            return False
        fresh = world.queue.enqueue(KIND, unique="digest-1")
        world.drain(5)
        return fresh != context[0] and world.state(fresh) == "done"

    return all(
        crashes(one_taken, lambda world, context: context[1].tell(order), judge, max_attempts=attempts)
        for order, attempts in (("done", 5), ("fail", 1))
    )


def crash_other():
    def finishes(world, _):
        world.queue.enqueue(KIND, unique="digest-1")
        world.drain(130)
        jobs = [value["id"] for key, value in world.backend.snapshot().items() if key.startswith("job/")]
        return bool(jobs) and all(world.state(job) in ("done", "cancelled") for job in jobs)

    def enqueue(delay):
        return lambda world, _: world.queue.enqueue(KIND, unique="digest-1", delay=delay)

    def waiting(world):
        job = world.queue.enqueue(KIND, unique="digest-1", delay=5)
        world.run(3)
        world.clock.advance(2.1)
        return job

    def silent(world):
        one_taken(world)[1].tell("die")
        world.clock.advance(70)

    return (
        crashes(lambda world: None, enqueue(0), finishes)
        and crashes(lambda world: None, enqueue(7), finishes)
        and crashes(lambda world: world.queue.enqueue(KIND), lambda world, _: world.process().start(), finishes)
        and crashes(waiting, lambda world, _: world.queue.tick(), finishes)
        and crashes(silent, lambda world, _: world.queue.tick(), finishes)
        and crashes(waiting, lambda world, job: world.queue.cancel(job), finishes)
        and crashes(one_taken, lambda world, context: context[1].tell("back"), finishes)
    )


def restart_running():
    world = World()
    job = world.queue.enqueue(KIND)
    long = world.taken()
    good = True
    for _ in range(4):
        world.run(20)
        world.restart()
        long.worker.queue = world.queue
        good = good and long.tell("beat") is None and world.play("done", "mill-2") is None
    return good and long.tell("done") == "done" and world.count(job) == 1


KINDS = ("render-map", "send-digest", "sync-ledger", "resize-photo")
replays = []


def replayed():
    if not replays:
        for path in dumps:
            dump = json.loads(path.read_text())
            data, taken = dump["data"], dump["taken_at"]
            world = World(data, now=taken + 5.2, kinds=KINDS, jitter=0.25, limits={"render-map": 2})
            world.drain(300)
            jobs = {key[4:]: value for key, value in data.items() if key.startswith("job/")}
            leases = {key[6:]: value["expires"] for key, value in data.items() if key.startswith("lease/")}
            replays.append((world, taken, jobs, leases))
    return replays


def replay_lost():
    good = True
    for world, taken, jobs, leases in replayed():
        stuck = [i for i, job in jobs.items() if (job["state"] == "running" and i not in leases) or (job["state"] == "delayed" and job["due"] < taken)]
        good = good and len(stuck) > 8 and all(world.state(i) == "done" and world.count(i) == 1 for i in stuck)
    return good


def replay_lease():
    good = True
    for world, taken, jobs, leases in replayed():
        far = [i for i, expires in leases.items() if expires > taken + 600]
        good = good and len(far) == 1 and all(world.state(i) == "done" for i in far)
    return good


def replay_finished():
    return all(
        world.count(i) == 0 and world.state(i) == job["state"]
        for world, _, jobs, _ in replayed() for i, job in jobs.items() if job["state"] in ("done", "dead", "cancelled")
    )


def still_works():
    world = World(limits={KIND: 2})
    ids = [world.queue.enqueue(KIND, priority=p) for p in (5, 5, 1, 7)]
    first, second = world.taken("mill-1"), world.taken("mill-2")
    good = [first.job, second.job] == [ids[2], ids[0]] and world.play("done", "mill-3") is None
    good = good and first.tell("back") == "released" and world.queue.get(ids[2]).attempts == 0
    world.queue.pause(KIND)
    good = good and world.play("done", "mill-3") is None
    world.queue.resume(KIND)
    good = good and second.tell("done") == "done"
    while world.play("done", "mill-3"):
        pass
    good = good and [start[0] for start in world.starts] == [ids[2], ids[0], ids[2], ids[1], ids[3]]
    key = world.queue.enqueue(KIND, delay=9, unique="digest-2")
    good = good and world.queue.enqueue(KIND, unique="digest-2") == key and world.queue.cancel(key) and not world.queue.cancel(key)
    good = good and world.queue.enqueue(KIND, unique="digest-2") != key
    return good and world.queue.stats()["states"]["ready"] == 1 and world.queue.stats()["states"]["done"] == 4


def operator_retry():
    world = World(max_attempts=2)
    job = world.queue.enqueue(KIND)
    for _ in range(2):
        world.play("fail")
        world.run(6)
    good = world.state(job) == "dead"
    world.queue.retry_dead(job)
    good = good and world.queue.get(job).attempts == 0
    for _ in range(3):
        world.play("fail")
        world.run(6)
    return good and world.state(job) == "dead" and world.count(job) == 4


def long_day():
    for seed in range(3):
        chance = random.Random(seed)
        world = World(max_attempts=6, jitter=0.25)
        jobs, finished, backs = [], set(), {}
        slots = [("mill-1", 0.0), ("mill-1", 0.0), ("mill-2", -48.0), ("mill-3", 5000.0)]
        busy = {}
        for second in range(900):
            world.clock.advance(chance.uniform(0.96, 1.05))
            world.queue.tick()
            now = world.clock.now()
            if second in (300, 600):
                world.clock.advance(20)
                world.restart()
                for entry in busy.values():
                    entry["process"].worker.queue = world.queue
                continue
            if second < 500 and chance.random() < 0.1:
                jobs.append(world.queue.enqueue(KIND, delay=chance.choice([0, 0, 3.3, 17])))
            for slot, (name, offset) in enumerate(slots):
                entry = busy.get(slot)
                if entry is None:
                    process = world.process(name, offset)
                    job = process.start()
                    if job:
                        if job in finished:
                            return False
                        if any(other["process"].job == job and now - other["seen"] < 38 for other in busy.values()):
                            return False
                        silent = chance.random() < 0.12
                        busy[slot] = {"process": process, "seen": now, "left": 75 if silent else chance.choice([1, 5, 40, 90]), "silent": silent}
                    continue
                process = entry["process"]
                entry["left"] -= 1
                if entry["left"] <= 0:
                    outcome = process.tell(chance.choice(["done", "done", "done", "done", "fail", 4.4, "back", "die"]))
                    if outcome == "done":
                        finished.add(process.job)
                    if outcome == "released":
                        backs[process.job] = backs.get(process.job, 0) + 1
                elif not entry["silent"]:
                    process.tell("beat")
                    entry["seen"] = now
                if not process.alive:
                    del busy[slot]
        for entry in busy.values():
            entry["process"].tell("die")
        world.drain(200)
        for job in jobs:
            state = world.state(job)
            if state not in ("done", "dead") or world.count(job) - backs.get(job, 0) > 6 or (job in finished and state != "done"):
                return False
    return True


CHECKS = (
    part_second, short_retry, outage, slow_host, fast_host, retry_after_host, poison, poison_mixed, late_done, late_fail, late_back,
    same_name_report, same_name_beat, crash_done, crash_fail, crash_key, crash_other, restart_running, replay_lost, replay_lease,
    replay_finished, still_works, operator_retry, long_day,
)
results = {}
for check in CHECKS:
    try:
        results[check.__name__] = bool(check())
    except BaseException as error:
        results[check.__name__] = False
        print(check.__name__, repr(error))
print("\nPROBE " + json.dumps(results))
