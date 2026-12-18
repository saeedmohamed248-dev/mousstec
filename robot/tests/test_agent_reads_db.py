"""🧠 (ج) «المخ يشوف السيستم كله» (robot/agent_reads.py): أرقام أي فترة وأي فرع، تفاصيل فاتورة، المشتريات،
العملاء، حركة صنف، النواقص، الآجل المتأخر، البحث على جوجل، والصوت — بنفس حسبة لوحة التحكم وبالصلاحيات.
ومعاه (أ)/(ب): المخ بيسمع الصوت نفسه، بيفكّر على موديل أقوى، ومبيتسألش مرتين على نفس الجملة."""

import base64
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.test import override_settings
from django.utils import timezone, translation

from hr.models import Employee
from inventory.models import InventoryMovement, PurchaseInvoice, SaleInvoice
from inventory.tests.factories import (make_customer, make_employee, make_expense_category, make_financial_transaction,
                                       make_inventory, make_purchase_invoice, make_sale_invoice,
                                       make_vendor)
from robot import agent, agent_reads, services
from robot.tests.test_agent_db import _gemini
from robot.tests.test_voice_wizard_db import _WizardFixture


def _staff(username, role, branch):
    user, _ = make_employee(username=username, role=role, branch=branch)
    return Employee.objects.get_or_create(user=user)[0]


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class ReadsTests(_WizardFixture):

    def setUp(self):
        super().setUp()
        # 🐛 [FIX]: لغة اختبار قبله في نفس الشارد (طلب ?lang=en) كانت بتفضل شغالة فـ «بيع» تطلع «Sale» —
        # الاختبار بيثبّت لغة الموقع الافتراضية بدل ما يعتمد على ترتيب الاختبارات.
        translation.activate(settings.LANGUAGE_CODE)
        self.addCleanup(translation.deactivate)

    def read(self, name, employee="manager", **args):
        return agent.call(name, args, self.device, self.manager if employee == "manager" else employee)

    def test_sales_any_period_any_branch_as_the_dashboard_counts_them(self):
        sold = make_sale_invoice(self.ahmed, self.branch, items=[(self.oil, 2, 450)], paid_amount="300",
                                 status="posted")
        make_sale_invoice(self.ahmed, self.branch, items=[(self.plug, 1, 100)])        # a quotation: not a sale
        sold.refresh_from_db()
        got = self.read("report", metric="sales", period="today")
        self.assertEqual((got["invoices"], got["net_sales"], got["branch"]),
                         (1, services.spoken_price(sold.total_amount), self.branch.name))
        self.assertEqual(got["credit_left_on_them"], services.spoken_price(sold.total_amount - Decimal("300")))
        self.assertEqual(self.read("report", metric="sales", period="this_month", branch="كل الفروع")["invoices"], 1)
        old = timezone.now() - timedelta(days=40)
        SaleInvoice.objects.filter(pk=sold.pk).update(date_created=old)
        self.assertEqual(self.read("report", metric="sales", period="today")["invoices"], 0)
        day = timezone.localtime(old).date().isoformat()
        self.assertEqual(self.read("report", metric="sales", period="custom", date_from=day, date_to=day)["invoices"], 1)
        self.assertIn("مفيش فرع اسمه", self.read("report", metric="sales", period="today", branch="طنطا")["say"])

    def test_the_numbers_keep_their_roles(self):
        self.assertIn("الرقم السري", agent.call("report", {"metric": "sales", "period": "today"}, self.device, None)["say"])
        cashier = _staff("cash1", "cashier", self.branch)
        self.assertFalse(self.read("report", cashier, metric="sales", period="today")["allowed"])
        self.assertIn("customers", self.read("find_customers", cashier, query="أحمد"))          # accounts: theirs
        supervisor = _staff("sup1", "supervisor", self.branch)
        self.assertIn("net_sales", self.read("report", supervisor, metric="sales", period="today"))
        self.assertFalse(self.read("report", supervisor, metric="profit", period="today")["allowed"])   # the profit
        self.assertIn("profit", self.read("report", metric="profit", period="today"))

    def test_expenses_by_kind_and_purchases(self):
        fuel = make_expense_category("بنزين")
        make_financial_transaction(self.till, 150, "out", category=fuel)
        make_financial_transaction(self.till, 50, "out", category=fuel)
        got = self.read("report", metric="expenses", period="today")
        self.assertEqual(got["total"], services.spoken_price(200))
        self.assertEqual((got["by_kind"][0]["kind"], got["by_kind"][0]["count"]), ("بنزين", 2))
        bosch = make_vendor(name="بوش مصر")
        bought = make_purchase_invoice(bosch, self.branch, items=[(self.oil, 3, 200)], paid_amount="100")
        self.assertEqual(self.read("report", metric="purchases", period="this_week")["invoices"], 0)   # a draft
        PurchaseInvoice.objects.filter(pk=bought.pk).update(status="posted")
        bought.refresh_from_db()
        got = self.read("report", metric="purchases", period="this_week")
        self.assertEqual((got["invoices"], got["still_owed"]), (1, services.spoken_price(bought.total_amount - 100)))
        rows = self.read("find_purchases", vendor="بوش")["purchases"]
        self.assertEqual((rows[0]["number"], rows[0]["vendor"]), (bought.pk, "بوش مصر"))
        lines = self.read("invoice_details", number=bought.pk, kind="purchase")["lines"]
        self.assertEqual((lines[0]["part"], lines[0]["qty"]), ("فلتر زيت", 3))

    def test_an_invoice_read_line_by_line(self):
        sold = make_sale_invoice(self.ahmed, self.branch, items=[(self.oil, 2, 450), (self.plug, 4, 100)],
                                 status="posted")
        got = self.read("invoice_details", number=sold.pk)
        self.assertEqual(got["customer"], "أحمد محمود")
        self.assertEqual([(line["part"], line["qty"]) for line in got["lines"]], [("فلتر زيت", 2), ("بوجيه", 4)])
        self.assertIn("error", self.read("invoice_details", number=999999))

    def test_a_parts_moves_low_stock_and_top_sellers(self):
        InventoryMovement.objects.create(product=self.oil, branch=self.branch, reason="sale", quantity_change=-2,
                                         quantity_before=5, quantity_after=3)
        got = self.read("stock_moves", part_number="11427953125")
        self.assertEqual((got["moves"][0]["change"], got["moves"][0]["why"]), (-2, "بيع"))
        self.assertEqual(got["now_in_branches"][self.branch.name], 5)
        make_inventory(self.oil, self.branch, quantity=1)                     # under its alert level (2)
        low = self.read("low_stock")
        self.assertIn("فلتر زيت", [p["part"] for p in low["parts"]])
        make_sale_invoice(self.ahmed, self.branch, items=[(self.plug, 7, 100)], status="posted")
        self.assertEqual(self.read("top_sellers", period="today")["top"][0]["sold"], 7)

    def test_overdue_credit_the_morning_summarys_rule(self):
        late = make_sale_invoice(self.ahmed, self.branch, items=[(self.oil, 2, 450)], paid_amount="100",
                                 status="posted")
        make_sale_invoice(self.ahmed, self.branch, items=[(self.plug, 1, 100)], paid_amount="0", status="posted")
        SaleInvoice.objects.filter(pk=late.pk).update(date_created=timezone.now() - timedelta(days=45))
        got = self.read("overdue_credit", days=30)
        self.assertEqual((got["count"], got["invoices"][0]["number"]), (1, late.pk))

    def test_customers_with_their_credit(self):
        make_customer(name="أحمد سعيد الكنج", phone="01055556666", balance=Decimal("1200"))
        got = self.read("find_customers", query="الكنج")["customers"]
        self.assertEqual((got[0]["name"], got[0]["credit_balance"]), ("أحمد سعيد الكنج", services.spoken_price(1200)))

    def test_periods(self):
        now = timezone.localtime()
        start, end, said = agent_reads.window("this_week")
        self.assertEqual((start.weekday(), end, said), (5, None, "الأسبوع ده"))             # starts Saturday
        self.assertLessEqual(start, now)
        start, end, _said = agent_reads.window("last_month")
        self.assertEqual((start.day, end.day), (1, 1))
        self.assertEqual(agent_reads.window("custom", "bad")[2], "النهارده")             # a date it can't read

    def test_google_for_whats_outside_the_shop(self):
        with mock.patch.object(services, "web_answer", return_value=("المغرب الساعة ٤:٥٨", [{"title": "مواعيد الصلاة"}])):
            got = agent.call("web_search", {"query": "مواعيد الصلاة في القاهرة"}, self.device, None)
        self.assertEqual(got, {"answer": "المغرب الساعة ٤:٥٨", "sources": ["مواعيد الصلاة"]})

    def test_it_plays_and_stops_the_sound_itself(self):
        agent.note_caps(frozenset({"media"}))
        got = agent.call("media", {"action": "play", "what": "أم كلثوم إنت عمري"}, self.device, None)
        intent, reply, payload = agent.take_done()
        self.assertEqual((intent, payload["media"]), ("command", {"do": "play", "what": "song",
                                                                  "query": "أم كلثوم إنت عمري"}))
        self.assertEqual(got["said"], reply)
        agent.call("media", {"action": "play", "what": "قرآن"}, self.device, None)
        self.assertEqual(agent.take_done()[2]["media"], {"do": "play", "what": "quran"})
        agent.call("media", {"action": "play", "what": "مزيكا هادية"}, self.device, None)
        self.assertEqual(agent.take_done()[2]["media"], {"do": "play", "what": "calm"})
        agent.call("media", {"action": "quieter"}, self.device, None)
        self.assertEqual(agent.take_done()[2]["media"], {"do": "volume", "what": "down"})
        agent.note_caps(frozenset())                                       # the ESP32: no speakers
        agent.call("media", {"action": "stop"}, self.device, None)
        self.assertEqual(agent.take_done()[2]["action"], "media_unavailable")


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class SmartBrainTests(_WizardFixture):

    def setUp(self):
        super().setUp()
        agent._THINKS.clear()
        self.addCleanup(agent._THINKS.clear)

    def test_it_hears_the_voice_itself_and_thinks(self):
        wav = b"RIFF" + b"\0" * 40
        with _gemini("أيوه عندنا.") as post:
            self.assertEqual(agent.answer(self.device, None, "عندك فلتر هوا", voice=wav), "أيوه عندنا.")
        body = post.call_args.kwargs["json"]
        last = body["contents"][-1]["parts"]
        self.assertEqual(last[0]["inline_data"], {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode()})
        self.assertIn("عندك فلتر هوا", last[1]["text"])
        self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": "low"})
        self.assertNotIn("lite", post.call_args.args[0])
        self.assertAlmostEqual(post.call_args.kwargs["timeout"], agent.TIMEOUT_S, delta=1)

    def test_a_model_without_thinking_levels_thinks_with_a_budget(self):
        refused = mock.Mock(status_code=400, text="thinking_level is not supported by this model")
        ok = mock.Mock(status_code=200, text="")
        ok.json.return_value = {"candidates": [{"content": {"role": "model", "parts": [{"text": "تمام"}]}}]}
        with mock.patch("requests.post", side_effect=[refused, ok, ok]) as post:
            self.assertEqual(agent.answer(self.device, None, "ازيك"), "تمام")
            self.assertEqual(agent.answer(self.device, None, "ازيك"), "تمام")
        configs = [c.kwargs["json"]["generationConfig"].get("thinkingConfig") for c in post.call_args_list]
        self.assertEqual(configs, [{"thinkingLevel": "low"}, {"thinkingBudget": agent.THINK_BUDGET},
                                   {"thinkingBudget": agent.THINK_BUDGET}])          # kept for that model

    def test_asked_alongside_and_silent_it_isnt_asked_again(self):
        from robot.views import conversation

        with mock.patch.object(agent, "answer", return_value="") as asked:
            meant, early = conversation.think_alongside(lambda: None, "عندك فلتر زيت", self.device, "ar", "robot",
                                                        voice=b"RIFF")
            self.assertIsNone(early)
            self.assertEqual(asked.call_args.kwargs["voice"], b"RIFF")
            self.assertIsNone(conversation.agent_follow("عندك فلتر زيت", self.device, "ar", "robot", intent="part"))
            self.assertEqual(asked.call_count, 1)                        # the rules answer now, not Gemini twice
            conversation.agent_follow("عندك فلتر زيت", self.device, "ar", "robot", intent="part")
            self.assertEqual(asked.call_count, 2)                        # (once: the next sentence asks it)

    def test_its_lesson_has_the_words_said_not_the_ears_mistake(self):
        from robot import understand
        from robot.models import RobotUnderstanding
        from robot.views import conversation

        heard = ("شغل لي أم كلثوم", understand.Meaning("chat", "شغل لي أم كلثوم"))
        with mock.patch.object(agent, "answer", return_value="حاضر."):
            meant, early = conversation.think_alongside(lambda: heard, "شغل الكلثوم", self.device, "ar", "robot",
                                                        voice=b"RIFF")
        self.assertEqual((meant, early[1]), (heard, "حاضر."))
        lesson = RobotUnderstanding.objects.get(device=self.device, step=understand.AGENT_TURN_STEP)
        self.assertEqual((lesson.heard, lesson.fields["said"], lesson.fields["ears"]),
                         ("شغل لي أم كلثوم", "شغل لي أم كلثوم", "شغل الكلثوم"))
        with mock.patch.object(agent, "answer", return_value="تمام."):                # no voice: the words as before
            conversation.think_alongside(lambda: None, "ازيك", self.device, "ar", "robot")
        self.assertTrue(RobotUnderstanding.objects.filter(step=understand.AGENT_TURN_STEP, heard="ازيك").exists())

    def test_the_brain_pc_is_told_to_send_every_sentence(self):
        from robot.services import offline

        self.assertTrue(offline._smart_brain())
        with override_settings(ROBOT_SMART_BRAIN=False):
            self.assertFalse(offline._smart_brain())
