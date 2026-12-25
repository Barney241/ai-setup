import unittest

from heating.controller import Controller, load_config
from heating.house import Hub


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.config = load_config()
        rooms = self.config["rooms"]
        self.hub = Hub({room: targets["home"] for room, targets in rooms.items()})
        self.controller = Controller(self.hub, self.config)

    def assert_room(self, room, value):
        self.assertEqual(self.hub.target(f"climate.{room}"), value)
        self.assertEqual(self.hub.target(f"valve.{room}"), value)

    def test_mode_is_applied_at_the_next_check(self):
        self.hub.set_mode("away")
        self.hub.advance(700)
        self.assert_room("living", 16.0)
        self.assert_room("bedroom", 15.0)

    def test_returns_to_home(self):
        self.hub.set_mode("night")
        self.hub.advance(700)
        self.hub.set_mode("home")
        self.hub.advance(700)
        self.assert_room("office", 20.0)

    def test_head_follows_thermostat(self):
        self.hub.set_target("climate.living", 22.0)
        self.hub.advance(90)
        self.assert_room("living", 22.0)
