"""🧠 «مخ واحد» (robot/agent_tools.py): the brain's tools make drafts — checked by the code, read back
in full, and recorded only by «أيوه» (entries.answer → the system's own rules). From the owner:
«بيقولي اتسجل وهو متسجلش»، «المفروض يسألني البنود التانية: العربية، جديد ولا استيراد»."""

from decimal import Decimal

from inventory.models import Product, SaleInvoice
from robot import agent_tools, entries, wizard
from robot.models import RobotEntry
from robot.tests.test_voice_wizard_db import _WizardFixture


class AgentToolsTests(_WizardFixture):

    def tool(self, _tool, employee="manager", **args):
        return agent_tools.call(_tool, args, self.device, self.manager if employee == "manager" else employee)

    def yes(self):
        return entries.answer(entries.pending_for(self.device), "أيوه")

    def test_a_new_part_asks_whats_missing_then_is_drafted_and_recorded_on_yes(self):
        got = self.tool("draft_new_part", name="تابلوه E60 اسود", retail=5000)
        self.assertEqual(set(got["missing"]), {"بيركب على أنهي عربية", "جديد ولا استيراد", "العدد"})
        self.assertIsNone(entries.pending_for(self.device))                    # nothing drafted yet
        got = self.tool("draft_new_part", name="تابلوه E60 اسود", retail=5000, cost=1500, car_model="E60",
                        condition="used", quantity=1, part_number="")
        self.assertIn("صنف جديد: تابلوه E60 اسود، سعر البيع", got["say"])
        self.assertIn("استيراد", got["say"])
        self.assertTrue(got["say"].endswith("أسجله؟ قول «أيوه» أو صحّح اللي عايزه."))
        self.assertFalse(Product.objects.filter(name="تابلوه E60 اسود").exists())   # not before «أيوه»
        reply, payload = self.yes()
        self.assertEqual(payload["action"], "entry_done", reply)
        part = Product.objects.get(name="تابلوه E60 اسود")
        self.assertEqual((part.condition, part.car_model, part.retail_price), ("used", "E60", Decimal("5000.00")))
        self.assertEqual(self.stock(part), 1)

    def test_a_correction_drafts_again_in_its_place(self):
        self.tool("draft_new_part", name="تابلوه", retail=5000, car_model="E60", condition="new", quantity=1)
        self.tool("draft_new_part", name="تابلوه", retail=6000, car_model="E60", condition="new", quantity=1)
        self.assertEqual(RobotEntry.objects.filter(status="pending").count(), 1)
        self.assertEqual(entries.pending_for(self.device).data["lines"][0]["retail"], "6000.00")

    def test_an_existing_number_is_stock_added_not_a_new_part(self):
        got = self.tool("draft_new_part", name="فلتر", retail=1, car_model="—", condition="new", quantity=1,
                        part_number="11427953125")
        self.assertIn("draft_add_stock", got["error"])
        got = self.tool("draft_add_stock", items=[{"part_number": "11427953125", "quantity": 2}])
        self.assertIn("أزود حتتين فلتر زيت للمخزون", got["say"])
        self.yes()
        self.assertEqual(self.stock(self.oil), 7)

    def test_a_sale_and_its_price_rules(self):
        got = self.tool("draft_sale", items=[{"part_number": "11427953125", "quantity": 2}])
        self.assertIn("الإجمالي", got["say"])
        reply, payload = self.yes()
        self.assertEqual(payload["action"], "entry_done", reply)
        self.assertEqual(SaleInvoice.objects.get().total_amount, Decimal("900.00"))
        self.assertEqual(self.stock(self.oil), 3)
        got = self.tool("draft_sale", items=[{"part_number": "11427953125", "quantity": 1}], credit=True)
        self.assertIn("الآجل لازم على عميل متسجل", got["error"])

    def test_an_expense(self):
        got = self.tool("draft_expense", amount=200, description="بنزين")
        self.assertIn("مصروف", got["say"])
        self.yes()
        self.till.refresh_from_db()
        self.assertEqual(self.till.balance, Decimal("800.00"))

    def test_nobody_known_asks_the_pin(self):
        with self.assertRaises(agent_tools.NeedsPin):
            agent_tools.call("draft_expense", {"amount": 200, "description": "بنزين"}, self.device, None)
        wizard._end(self.device)

    def test_a_branch_said_that_isnt_there(self):
        got = self.tool("draft_expense", amount=200, description="بنزين", branch="فرع القمر")
        self.assertIn("مفيش فرع", got["error"])


class LearnedDraftsTests(_WizardFixture):
    """🎓 «بيع حتتين فلتر زيت كاش» that became the same draft twice is made again without Gemini."""

    def test_learned_after_twice_the_same_and_never_on_two_drafts(self):
        from robot import understand

        plan = ("draft_sale", {"items": [{"part_number": "11427953125", "quantity": 2}]})
        understand.keep_plan(self.device, "بيع حتتين فلتر زيت كاش", *plan)
        self.assertIsNone(understand.learned_plan("بيع حتتين فلتر زيت كاش"))
        understand.keep_plan(self.device, "بيع حتتين فلتر زيت كاش", *plan)
        self.assertEqual(understand.learned_plan("بيع حتتين فلتر زيت كاش"), (plan[0], plan[1]))
        understand.keep_plan(self.device, "بيع حتتين فلتر زيت كاش", "draft_sale", {"items": []})
        self.assertIsNone(understand.learned_plan("بيع حتتين فلتر زيت كاش"))    # it meant two things


class OneBrainAndThePinTests(_WizardFixture):
    """From the shop's log (2026-12-03): «التسعة» while the robot waited for the PIN was answered by the
    brain as a part («صدر F30 مش موجود…»); after the PIN, «عايزين نسجل منتج جديد» became an item named
    «عايزين نسجل مورو» in the old steps."""

    def test_the_pin_step_is_finished_first(self):
        from unittest import mock

        from robot import agent
        from robot.views import conversation

        wizard.hold("عايزين نسجل منتج جديد", self.device, agent=True)
        with mock.patch.object(agent, "enabled", return_value=True), \
                mock.patch.object(agent, "answer", side_effect=AssertionError("asked the brain")):
            self.assertIsNone(conversation.agent_follow("التسعة", self.device, "ar", "robot", None, "part"))

    def test_after_the_pin_it_goes_back_to_the_brain(self):
        wizard.hold("عايزين نسجل منتج جديد", self.device, agent=True)
        state = wizard._get(self.device)
        reply, payload = wizard._begin(self.device, state, self.manager)
        self.assertEqual((payload["action"], payload["agent"], payload["replay"]),
                         ("wizard_replay", True, "عايزين نسجل منتج جديد"))


class EverythingToTheBrainTests(_WizardFixture):
    """«جوجل هو اللي يتكلم ومعاه أدوات السيستم» — and each conversation a lesson for our own model."""

    def test_a_part_question_goes_to_the_brain_and_is_kept_as_a_lesson(self):
        from unittest import mock

        from robot import agent, understand
        from robot.views import conversation

        def answers(device, employee, said, lang, **kw):
            agent._ACTING.trace = [{"name": "find_parts", "args": {"query": "فلتر زيت"}, "result": "{\"parts\": []}"}]
            return "فلتر الزيت موجود، عندي منه 3 بـ 450."

        with mock.patch.object(agent, "enabled", return_value=True), mock.patch.object(agent, "answer", answers):
            got = conversation.agent_follow("عندك فلتر زيت؟", self.device, "ar", "robot", None, "part")
            self.assertEqual(got[1], "فلتر الزيت موجود، عندي منه 3 بـ 450.")
        (lesson,) = understand.agent_rows()
        roles = [m["role"] for m in lesson["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "tool", "assistant"])
        self.assertEqual(lesson["messages"][2]["tool_calls"][0]["function"]["name"], "find_parts")
        self.assertEqual(lesson["messages"][-1]["content"], "فلتر الزيت موجود، عندي منه 3 بـ 450.")


class AlongsideTests(_WizardFixture):
    """⚡ From the shop's log: 10–17 s an answer — the understanding (~2.5 s) and then the brain. Now at once."""

    def test_the_brain_thinks_while_its_understood(self):
        import time
        from unittest import mock

        from robot import agent, understand
        from robot.views import conversation

        def slow_understanding():
            time.sleep(0.3)
            return understand.Meaning("part", "عندك فلتر زيت؟")

        def slow_brain(*a, **kw):
            time.sleep(0.3)
            return "unknown", "موجود.", {"ai": True}

        with mock.patch.object(agent, "enabled", return_value=True), \
                mock.patch.object(conversation, "_agent_task", slow_brain):
            started = time.monotonic()
            meant, early = conversation.think_alongside(slow_understanding, "عندك فلتر زيت", self.device, "ar",
                                                       "robot", None)
            took = time.monotonic() - started
        self.assertEqual((meant.intent, early[1]), ("part", "موجود."))
        self.assertLess(took, 0.55)                                         # together, not 0.6
        self.assertTrue(conversation.early_stands(meant, self.device))
        self.assertFalse(conversation.early_stands(understand.Meaning("chatter", ""), self.device))

    def test_a_step_waiting_is_understood_only(self):
        from unittest import mock

        from robot import agent, understand
        from robot.views import conversation

        wizard.hold("بعنا كام", self.device)
        with mock.patch.object(agent, "enabled", return_value=True), \
                mock.patch.object(conversation, "_agent_task", side_effect=AssertionError("the brain")):
            meant, early = conversation.think_alongside(lambda: understand.Meaning("answer", "1234"), "1234",
                                                       self.device, "ar", "robot", None)
        self.assertIsNone(early)


class PinFirstTests(_WizardFixture):
    """From the shop's log (2026-12-05): a new part's name, price and count, then the PIN — and after it
    only «الكمية واحدة» went on, the rest lost. Staff work from someone not known: the PIN first."""

    def test_the_pin_is_asked_first_and_the_request_goes_on_after_it(self):
        from unittest import mock

        from robot import agent, understand
        from robot.views import conversation

        with mock.patch.object(agent, "enabled", return_value=True), \
                mock.patch.object(agent, "answer", side_effect=AssertionError("the brain before the PIN")):
            got = conversation.agent_follow("عايز أعمل منتج جديد", self.device, "ar", "robot", None, "stock")
        self.assertEqual(got[2]["action"], "wizard_pin")
        self.assertEqual(wizard._get(self.device)["replay"], "عايز أعمل منتج جديد")
        self.assertFalse(conversation.early_stands(understand.Meaning("stock", "ضيف منتج جديد"), self.device))
        self.assertTrue(conversation.early_stands(understand.Meaning("stock", "ضيف منتج جديد"), self.device,
                                                  self.manager))
