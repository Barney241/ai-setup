from tests.support import DepotCase


class Assets(DepotCase):
    def test_pages(self):
        for number in range(2, 5):
            self.add_asset(f"Boom lift {number}")
        _, first = self.call("GET", "/assets", size="3")
        _, second = self.call("GET", "/assets", size="3", offset=str(first["next"]))
        self.assertEqual((len(first["items"]), len(second["items"]), second["next"]), (3, 1, None))

    def test_workshop_has_limited_bays(self):
        others = [self.add_asset(f"Boom lift {number}") for number in (2, 3)]
        for asset in (self.asset, others[0]):
            self.assertEqual(self.call("POST", f"/assets/{asset}/service")[0], 200)
        self.assertEqual(self.call("POST", f"/assets/{others[1]}/service")[0], 409)

    def test_an_asset_in_service_cannot_be_booked(self):
        self.call("POST", f"/assets/{self.asset}/service")
        self.assertEqual(self.book()[0], 409)
