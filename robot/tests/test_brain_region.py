"""🌍 مخ موس في محل برّا مصر: السعر بعملة المحل («450 درهم و50 فلس») من الكتالوج، وجمل «المكتب» من غير نت."""

import unittest

from robot.brain import knowledge, voicedesk
from robot.brain.arabic_numbers import CURRENCY, _norm


class MoneyHereTests(unittest.TestCase):

    def tearDown(self):
        knowledge.MONEY[:] = ["جنيه", "قرش"]

    def test_the_shops_money_from_the_catalog(self):
        self.assertEqual(knowledge.spoken_price("450.50"), "450 جنيه و50 قرش")            # as before
        knowledge.Knowledge({"parts": [], "money": ["درهم", "فلس"]})
        self.assertEqual(knowledge.spoken_price("450.50"), "450 درهم و50 فلس")
        self.assertEqual(voicedesk.pounds(), "درهم،")
        self.assertIn("درهم،", voicedesk.clips())                        # its clip is fetched once, online
        knowledge.Knowledge({"parts": [], "money": "junk"})                  # a bad catalog changes nothing
        self.assertEqual(knowledge.spoken_price(450), "450 درهم")

    def test_any_money_word_is_heard_as_money(self):
        for word in ("درهم", "دراهم", "ريال", "dirhams"):
            self.assertIn(_norm(word), CURRENCY)


if __name__ == "__main__":
    unittest.main()
