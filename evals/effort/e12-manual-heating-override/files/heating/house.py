import heapq
import itertools
from dataclasses import dataclass

EVENT_DELAY = 1
SYNC_DELAY = 60


@dataclass(frozen=True)
class Event:
    entity: str
    old: object
    new: object
    context: str


class Hub:
    def __init__(self, targets, mode="home"):
        self.now = 0
        self.mode = mode
        self._targets = {}
        for room, value in targets.items():
            self._targets[f"climate.{room}"] = value
            self._targets[f"valve.{room}"] = value
        self._listeners = []
        self._queue = []
        self._order = itertools.count()
        self._contexts = itertools.count(1)
        self._versions = {}

    def subscribe(self, listener):
        self._listeners.append(listener)

    def target(self, entity):
        return self._targets[entity]

    def set_target(self, entity, value, context=None):
        context = context or self._new_context()
        old = self._targets[entity]
        if old == value:
            return context
        kind, room = entity.split(".", 1)
        version = self._versions[room] = self._versions.get(room, 0) + 1
        self._change(entity, value, context)
        twin = f"{'valve' if kind == 'climate' else 'climate'}.{room}"
        self._later(SYNC_DELAY, lambda: self._sync(room, version, twin, value))
        return context

    def set_mode(self, mode, context=None):
        context = context or self._new_context()
        if mode != self.mode:
            old, self.mode = self.mode, mode
            self._publish(Event("mode", old, mode, context))
        return context

    def every(self, seconds, callback):
        def run():
            callback()
            self._later(seconds, run)

        self._later(seconds, run)

    def advance(self, seconds):
        end = self.now + seconds
        while self._queue and self._queue[0][0] <= end:
            self.now, _, action = heapq.heappop(self._queue)
            action()
        self.now = end

    def _new_context(self):
        return f"ctx-{next(self._contexts)}"

    def _later(self, seconds, action):
        heapq.heappush(self._queue, (self.now + seconds, next(self._order), action))

    def _change(self, entity, value, context):
        old, self._targets[entity] = self._targets[entity], value
        self._publish(Event(entity, old, value, context))

    def _publish(self, event):
        for listener in self._listeners:
            self._later(EVENT_DELAY, lambda listener=listener: listener(event))

    def _sync(self, room, version, entity, value):
        if self._versions[room] == version and self._targets[entity] != value:
            self._change(entity, value, self._new_context())
