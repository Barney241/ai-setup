import json
from pathlib import Path

CONFIG = Path(__file__).with_name("config.json")
HOLD_SECONDS = 3 * 3600


def load_config(path=CONFIG):
    return json.loads(Path(path).read_text())


class Controller:
    def __init__(self, hub, config):
        self.hub = hub
        self.config = config
        self.holds = {}
        self.written = {}
        self.own = set()
        hub.subscribe(self.on_event)
        hub.every(config["check_every"], self.tick)

    def on_event(self, event):
        if event.entity == "mode":
            self.holds.clear()
            return
        room = event.entity.split(".", 1)[1]
        if event.context in self.own or event.new == self.written.get(room):
            return
        self.holds[room] = self.hub.now + HOLD_SECONDS

    def tick(self):
        for room, targets in self.config["rooms"].items():
            if self.holds.get(room, 0) > self.hub.now:
                continue
            wanted = targets[self.hub.mode]
            thermostat = f"climate.{room}"
            if self.hub.target(thermostat) != wanted:
                self.written[room] = wanted
                self.own.add(self.hub.set_target(thermostat, wanted))
