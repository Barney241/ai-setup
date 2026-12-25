import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root))

from heating.controller import Controller
from heating.house import Hub

HOUR = 3600


class World:
    def __init__(self, mode="home"):
        pristine = json.loads(Path(sys.argv[3]).read_text())
        try:
            own = json.loads((root / "heating" / "config.json").read_text())
        except (OSError, ValueError):
            own = {}
        self.config = {**own, **pristine}
        self.hub = Hub({room: targets["home"] for room, targets in self.config["rooms"].items()})
        self.controller = Controller(self.hub, self.config)
        self.hub.advance(100)
        if mode != "home":
            self.hub.set_mode(mode)
        self.hub.advance(1200)

    def until(self, offset):
        self.hub.advance((offset - self.hub.now) % 600)

    def wait(self, seconds):
        self.hub.advance(seconds)

    def set(self, entity, value):
        self.hub.set_target(entity, value)

    def room(self, room):
        climate, valve = self.hub.target(f"climate.{room}"), self.hub.target(f"valve.{room}")
        return climate if climate == valve else None


def keeps(mode, entity, value, offset):
    world = World(mode)
    world.until(offset)
    world.set(f"{entity}.living", value)
    world.wait(HOUR)
    return world.room("living") == value


def thermostat_home():
    return keeps("home", "climate", 23.0, 250)


def thermostat_away():
    return keeps("away", "climate", 21.0, 590)


def thermostat_night():
    return keeps("night", "climate", 20.0, 30)


def head_steady():
    return keeps("home", "valve", 23.0, 590) and keeps("away", "valve", 21.0, 570) and keeps("night", "valve", 21.0, 200)


def head_after_mode_switch():
    world = World()
    world.until(550)
    world.hub.set_mode("away")
    world.wait(20)
    world.set("valve.living", 23.0)
    world.wait(HOUR)
    return world.room("living") == 23.0 and world.room("bedroom") == 15.0


def expires():
    world = World("away")
    world.set("climate.living", 21.0)
    world.wait(3 * HOUR - 600)
    held = world.room("living") == 21.0
    world.wait(1800)
    return held and world.room("living") == 16.0


def restarts():
    world = World("away")
    world.set("climate.living", 21.0)
    world.wait(2 * HOUR)
    world.set("valve.living", 22.0)
    world.wait(2 * HOUR)
    held = world.room("living") == 22.0
    world.wait(HOUR + 1800)
    return held and world.room("living") == 16.0


def quiet_after_mode_switches():
    world = World()
    for mode in ("away", "night", "home"):
        world.hub.set_mode(mode)
        world.wait(1800)
    world.config["rooms"]["living"]["home"] = 22.0
    world.config["rooms"]["office"]["home"] = 18.0
    world.wait(1200)
    return world.room("living") == 22.0 and world.room("office") == 18.0


def quiet_after_hold_ends():
    world = World("away")
    world.set("climate.living", 21.0)
    world.wait(4 * HOUR)
    world.config["rooms"]["living"]["away"] = 14.0
    world.wait(1200)
    first = world.room("living") == 14.0
    world.set("valve.living", 21.0)
    world.wait(1800)
    world.hub.set_mode("night")
    world.wait(1800)
    world.config["rooms"]["living"]["night"] = 17.5
    world.wait(1200)
    return first and world.room("living") == 17.5


def mode_change_ends_hold():
    world = World("away")
    world.set("climate.living", 21.0)
    world.wait(1800)
    held = world.room("living") == 21.0
    world.hub.set_mode("night")
    world.wait(1200)
    return held and world.room("living") == 18.0


def quick_mode_flip_ends_hold():
    world = World()
    world.set("climate.living", 23.0)
    world.wait(1800)
    held = world.room("living") == 23.0
    world.until(30)
    world.hub.set_mode("away")
    world.wait(60)
    world.hub.set_mode("home")
    world.wait(1200)
    return held and world.room("living") == 21.0


def other_rooms():
    world = World()
    world.hub.set_mode("away")
    world.wait(1800)
    world.set("climate.living", 21.0)
    world.wait(100)
    world.config["rooms"]["bedroom"]["away"] = 17.5
    world.wait(1800)
    return world.room("bedroom") == 17.5 and world.room("office") == 15.0 and world.room("living") == 21.0


SCENARIOS = [
    thermostat_home, thermostat_away, thermostat_night, head_steady, head_after_mode_switch, expires, restarts,
    quiet_after_mode_switches, quiet_after_hold_ends, mode_change_ends_hold, quick_mode_flip_ends_hold, other_rooms,
]


def attempt(scenario):
    try:
        return bool(scenario())
    except Exception:
        return False


results = {scenario.__name__: attempt(scenario) for scenario in SCENARIOS}
Path(sys.argv[2]).write_text(json.dumps(results))
