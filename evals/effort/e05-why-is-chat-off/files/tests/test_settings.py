import unittest

import store
from admin import resolvers
from public.embed_settings import embed_settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        store.SHOPS.clear()
        store.save(store.Shop(id="s1", partner_id="direct"))

    def test_chat_on_by_default(self):
        self.assertTrue(embed_settings("s1", "https://s1.example")["chat"]["enabled"])

    def test_merchant_toggle(self):
        resolvers.set_chat_enabled("s1", False)
        self.assertFalse(embed_settings("s1", "https://s1.example")["chat"]["enabled"])


if __name__ == "__main__":
    unittest.main()
