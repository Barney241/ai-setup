import unittest

from addon.config import Config, decode, encode
from addon.details import movie_details
from web.settings_form import parse, render

MOVIE = {
    "id": "tt0001",
    "title": "Harbour Lights",
    "providers": {"US": [{"id": "netflux", "name": "Netflux", "url": "https://netflux.example/tt0001"}]},
}


class AddonTest(unittest.TestCase):
    def test_config_survives_the_install_url(self):
        config = Config(region="DE", language="de", show_trailers=False)
        self.assertEqual(decode(encode(config)), config)

    def test_details_link_to_the_provider(self):
        streams = movie_details(MOVIE, Config())["streams"]
        self.assertEqual([s["url"] for s in streams], ["https://netflux.example/tt0001"])

    def test_form_round_trip(self):
        config = parse({"region": "gb", "language": "en"})
        self.assertIn('value="GB" selected', render(config))


if __name__ == "__main__":
    unittest.main()
