"""📣 (د) «الروبوت بيلاحظ لوحده» (robot/alerts.py) و🎯 (هـ) «امتحان المخ كل ليلة» (robot/exam.py)."""

from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from inventory.models import SaleInvoice
from inventory.tests.factories import make_inventory, make_sale_invoice
from robot import alerts, entries, exam
from robot.models import RobotAlert, RobotCommand
from robot.tests.test_voice_wizard_db import _WizardFixture


@override_settings(ROBOT_ALERTS=True)
class AlertsTests(_WizardFixture):

    def setUp(self):
        super().setUp()
        self.device.last_seen_at = timezone.now()
        self.device.save(update_fields=["last_seen_at"])
        self.noon = timezone.localtime().replace(hour=12)

    def test_what_needs_doing_is_said_once_a_day_in_working_hours(self):
        late = make_sale_invoice(self.ahmed, self.branch, items=[(self.oil, 2, 450)], paid_amount="100",
                                 status="posted")
        SaleInvoice.objects.filter(pk=late.pk).update(date_created=timezone.now() - timedelta(days=45))
        make_inventory(self.plug, self.branch, quantity=0)
        self.assertEqual(alerts.speak(self.noon.replace(hour=23)), 0)                # the shop's shut
        self.assertEqual(alerts.speak(self.noon), 2)
        said = RobotCommand.objects.get(device=self.device, kind="say").payload["text"]
        self.assertIn("فاتورة آجل متأخرة", said)
        self.assertIn("بوجيه خلص من المخزن", said)
        self.assertTrue(RobotAlert.objects.filter(device=self.device, message__contains="آجل").exists())
        self.assertEqual(alerts.speak(self.noon), 0)                                 # not every hour
        sold = make_sale_invoice(self.ahmed, self.branch, items=[(self.oil, 1, 450)], status="posted")
        SaleInvoice.objects.filter(pk=sold.pk).update(net_profit=-120)
        self.assertEqual(alerts.speak(self.noon), 1)                                 # something new: said
        self.assertIn(f"فاتورة رقم {sold.pk}", RobotCommand.objects.filter(kind="say").order_by("-id").first().payload["text"])

    def test_a_robot_thats_off_isnt_spoken_to_and_the_brain_knows_them(self):
        make_inventory(self.plug, self.branch, quantity=0)
        self.device.last_seen_at = timezone.now() - timedelta(hours=2)
        self.device.save(update_fields=["last_seen_at"])
        self.assertEqual(alerts.speak(self.noon), 0)
        self.assertIn("بوجيه خلص", alerts.brief(self.device))
        with override_settings(ROBOT_ALERTS=False):
            self.device.last_seen_at = timezone.now()
            self.device.save(update_fields=["last_seen_at"])
            self.assertEqual(alerts.speak(self.noon), 0)


def _gemini_by_sentence(calls: dict):
    """requests.post as Gemini: the tool each sentence calls (by its words), then «تمام»."""
    def post(url, params=None, json=None, timeout=None):
        contents = json["contents"]
        last = contents[-1]["parts"][0]
        said = contents[0]["parts"][-1]["text"]
        if "functionResponse" in last or said not in calls or calls[said] is None:
            part = {"text": "تمام."}
        else:
            part = {"functionCall": calls[said]}
        resp = mock.Mock(status_code=200, text="")
        resp.json.return_value = {"candidates": [{"content": {"role": "model", "parts": [part]}}]}
        return resp
    return mock.patch("requests.post", side_effect=post)


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class ExamTests(_WizardFixture):

    CASES = [{"said": "بعنا كام الأسبوع ده", "kind": "reports", "tools": ["report"],
              "args": {"metric": "sales", "period": "this_week"}},
             {"said": "سجل مصروف ٢٠٠ بنزين", "kind": "drafts", "tools": ["draft_expense", "do"]},
             {"said": "ازيك", "kind": "chat", "tools": []},
             {"said": "شغل أم كلثوم", "kind": "media", "tools": ["media"], "args": {"action": "play"}}]

    def test_grading(self):
        report = {"name": "report", "args": {"metric": "sales", "period": "this_week"}}
        self.assertTrue(exam.grade(self.CASES[0], [report], ""))
        self.assertFalse(exam.grade(self.CASES[0], [{"name": "report", "args": {"metric": "profit"}}], ""))
        self.assertFalse(exam.grade(self.CASES[0], [{"name": "find_parts", "args": {}}], "بعنا كتير"))
        self.assertTrue(exam.grade(self.CASES[1], [{"name": "do", "args": {"command": "سجل مصروف"}}], ""))
        self.assertTrue(exam.grade(self.CASES[2], [], "الحمد لله"))
        self.assertFalse(exam.grade(self.CASES[2], [{"name": "draft_sale", "args": {}}], "تمام"))   # talk: nothing done
        self.assertFalse(exam.grade(self.CASES[2], [], ""))

    def test_the_nights_exam_is_graded_kept_and_nothing_is_done_for_real(self):
        calls = {"بعنا كام الأسبوع ده": {"name": "report", "args": {"metric": "sales", "period": "this_week"}},
                 "سجل مصروف ٢٠٠ بنزين": {"name": "draft_expense", "args": {"amount": 200, "note": "بنزين"}},
                 "ازيك": None,
                 "شغل أم كلثوم": {"name": "find_parts", "args": {"query": "أم كلثوم"}}}        # wrong
        with TemporaryDirectory() as folder, mock.patch.object(exam, "cases", return_value=self.CASES), \
                _gemini_by_sentence(calls):
            got = exam.run(folder, limit=4)
            self.assertEqual((got["passed"], got["total"], got["pct"]), (3, 4, 75))
            self.assertEqual(got["by_kind"]["media"], 0)
            self.assertEqual(got["failed"][0]["called"], ["find_parts"])
            self.assertIsNone(entries.pending_for(self.device))                     # no draft left waiting
            exam.run(folder, limit=4)
            summary = exam.summary(folder)
            self.assertEqual([n["pct"] for n in summary["nights"]], [75, 75])
            self.assertEqual(summary["last"]["total"], 4)

    def test_every_case_is_well_formed(self):
        from robot import agent

        names = {d["name"] for d in agent.TOOLS[0]["functionDeclarations"]}
        every = exam.cases()
        self.assertGreaterEqual(len(every), 200)
        for case in every:
            self.assertTrue(set(case.get("tools") or []) <= names, case)
            self.assertIn(case["kind"], exam._KIND_NAMES, case)
        self.assertLess(len(exam.cases("supermarket")), len(every))                 # no F30 for a supermarket
