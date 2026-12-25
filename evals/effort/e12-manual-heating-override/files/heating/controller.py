import json
from pathlib import Path

CONFIG = Path(__file__).with_name("config.json")


def load_config(path=CONFIG):
    return json.loads(Path(path).read_text())


class Controller:
    def __init__(self, hub, config):
        self.hub = hub
        self.config = config
        hub.every(config["check_every"], self.tick)

    def tick(self):
        for room, targets in self.config["rooms"].items():
            wanted = targets[self.hub.mode]
            thermostat = f"climate.{room}"
            if self.hub.target(thermostat) != wanted:
                self.hub.set_target(thermostat, wanted)
