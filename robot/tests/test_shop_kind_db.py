"""🏪 «نوع المحل» (robot/shopkind.py): الروبوت بيتباع لأي محل — تعليماته وبنود الصنف حسب النوع."""

from robot import agent_tools, entries, shopkind
from robot.tests.test_voice_wizard_db import _WizardFixture


class ShopKindTests(_WizardFixture):

    def test_bmw_parts_by_default_and_the_prompts_left_as_written(self):
        self.assertEqual(shopkind.current(self.device), ("car_parts", "BMW و MINI"))
        text = "إنت روبوت في محل قطع غيار BMW و MINI في مصر."
        self.assertEqual(shopkind.fit(text, self.device), text)

    def test_a_korean_parts_shop(self):
        self.device.shop_brands = "هيونداي وكيا"
        self.assertEqual(shopkind.fit("روبوت في محل قطع غيار BMW و MINI في مصر.", self.device),
                         "روبوت في محل قطع غيار هيونداي وكيا في مصر.")
        self.assertEqual(shopkind.fit("روبوت محل «فيكس» لقطع غيار BMW و MINI.", self.device),
                         "روبوت محل «فيكس» لقطع غيار هيونداي وكيا.")
        self.assertTrue(shopkind.asks("car_model", self.device))

    def test_a_supermarket_asks_no_car_and_no_condition(self):
        self.device.shop_kind = "supermarket"
        self.device.save()
        self.assertNotIn("BMW", shopkind.fit("إنت روبوت في محل قطع غيار BMW و MINI في مصر.", self.device))
        self.assertIn("سوبر ماركت", shopkind.fit("إنت روبوت في محل قطع غيار BMW و MINI في مصر.", self.device))
        got = agent_tools.call("draft_new_part", {"name": "زيت عباد الشمس لتر", "retail": 95, "quantity": 12},
                               self.device, self.manager)
        self.assertIn("say", got, got)
        self.assertNotIn("استيراد", got["say"])
        self.assertEqual(entries.pending_for(self.device).data["lines"][0]["condition"], "new")
