"""🧠 «مخ موس المركزي» (robot/hq.py + robot_store.MoussBrain/TenantBrain): السوبر أدمن بيقفل مخ شركة، بيغيّر
مفاتيحها وتعليماتها والموديل — و🤝 «موس سفيرنا»: روبوت Mouss Tec بيعرّف نفسه وبيعرض الباقات وبياخد المهتمين."""

from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import RequestFactory, override_settings

from robot import agent, ambassador, exam, hq
from robot.models import RobotCommand
from robot.tests.test_agent_db import _gemini
from robot.tests.test_voice_wizard_db import _WizardFixture
from robot_store import brain_admin
from robot_store.models import MoussBrain, RobotTrial, TenantBrain


class _HQ(_WizardFixture):

    def setUp(self):
        super().setUp()
        hq.forget()
        self.addCleanup(self._wipe)

    def _wipe(self):
        # 🐛 [FIX]: ERPTenantTestCase is a TransactionTestCase whose flush only empties the tenant's tables — the
        # shared ones (public: MoussBrain/TenantBrain/RobotTrial/Plan) kept a test's «brain off» for the next test
        # (the console test got «المخ مقفول») and HQ's model/instructions for every class after this one.
        from clients.models import Plan, PlanRevision

        TenantBrain.objects.filter(tenant=connection.tenant).delete()
        MoussBrain.objects.all().delete()
        RobotTrial.objects.filter(details__contains="موس سفيرنا").delete()
        PlanRevision.objects.filter(plan__slug="robot-gulf").delete()             # PROTECT: its price history first
        Plan.objects.filter(slug="robot-gulf").delete()
        hq.forget()

    def company(self, **fields):
        row, _ = TenantBrain.objects.update_or_create(tenant=connection.tenant, defaults=fields)
        hq.forget()
        return row

    def central(self, **fields):
        row = MoussBrain.get()
        for name, value in fields.items():
            setattr(row, name, value)
        row.save()
        hq.forget()
        return row


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class HQBrainTests(_HQ):

    def test_one_companys_brain_switched_off_and_its_switches(self):
        self.assertTrue(agent.enabled())
        self.assertTrue(agent.flag("ROBOT_LIVE"))                                # nobody said: on
        self.company(live=False, alerts=True)
        self.assertFalse(agent.flag("ROBOT_LIVE"))
        self.assertTrue(agent.flag("ROBOT_ALERTS"))
        self.assertTrue(agent.flag("ROBOT_SMART_BRAIN"))                         # left empty: as everyone
        self.company(brain_on=False)
        self.assertFalse(agent.enabled())                                        # the old rules answer there
        with override_settings(ROBOT_LIVE=True):
            self.assertTrue(agent.flag("ROBOT_LIVE"))                            # a test's own word first

    def test_hq_instructions_model_and_exam_reach_the_brain(self):
        self.central(instructions="عرض الشهر: خصم ١٠٪ على الفلاتر.", agent_model="gemini-hq-pick", exam_size=25)
        self.company(instructions="المحل ده مبيبعش بالآجل.")
        system = agent.system_for(self.device, None, None)
        self.assertIn("خصم ١٠٪ على الفلاتر", system)
        self.assertIn("مبيبعش بالآجل", system)
        self.assertEqual(agent._models()[0], "gemini-hq-pick")
        self.assertEqual(exam.size(), 25)
        with _gemini("تمام.") as post:
            agent.answer(self.device, None, "ازيك")
        self.assertIn("gemini-hq-pick", post.call_args.args[0])

    def test_the_super_admins_console_asks_a_companys_brain_and_nothing_is_done(self):
        calls = iter([{"name": "draft_expense", "args": {"amount": 200, "description": "بنزين"}}, None])

        def post(url, params=None, json=None, timeout=None):
            call = next(calls)
            part = {"functionCall": call} if call else {"text": "المصروف ده على البنزين، أسجله؟"}
            resp = mock.Mock(status_code=200, text="")
            resp.json.return_value = {"candidates": [{"content": {"role": "model", "parts": [part]}}]}
            return resp
        with mock.patch("requests.post", side_effect=post):
            got = brain_admin.ask_company(connection.tenant, "سجل مصروف ٢٠٠ بنزين")
        self.assertNotIn("error", got, got)
        self.assertEqual(got["tools"][0]["name"], "draft_expense")
        self.assertIn("أسجله", got["reply"])
        from robot import entries
        self.assertIsNone(entries.pending_for(self.device))                     # graded, never done

    def test_saved_from_the_super_admin_and_said_by_its_robots(self):
        rf = RequestFactory()
        with mock.patch.object(brain_admin, "messages"):
            request = rf.post("/", {"instructions": "متديش مواعيد توصيل", "live": "off", "smart_hearing": ""})
            request.user = mock.Mock(username="saeed")
            brain_admin.company_save.__wrapped__(request, connection.tenant.pk)
            row = TenantBrain.objects.get(tenant=connection.tenant)
            self.assertEqual((row.brain_on, row.live, row.smart_hearing, row.updated_by), (False, False, None, "saeed"))
            self.assertFalse(agent.enabled())                                    # read again at once
            request = rf.post("/", {"company": connection.tenant.pk, "text": "صباح الخير يا شباب"})
            request.user = mock.Mock(username="saeed")
            brain_admin.speak.__wrapped__(request)
        said = RobotCommand.objects.get(device=self.device, kind="say")
        self.assertEqual(said.payload, {"text": "صباح الخير يا شباب", "hq": True})

    def test_how_much_is_understood_without_gemini(self):
        from datetime import timedelta

        from django.utils import timezone

        from robot.models import RobotUnderstanding

        for source in ("gemini", "learned", "learned", "model", "none"):
            RobotUnderstanding.objects.create(device=self.device, step="", heard="فلتر زيت", source=source)
        got = brain_admin._alone(RobotUnderstanding, timezone.now() - timedelta(days=30))
        self.assertEqual(got, {"total": 4, "pct": 75})          # «none» (not understood) isn't counted
        self.assertEqual(brain_admin._alone(RobotUnderstanding, timezone.now() + timedelta(days=1)),
                         {"total": 0, "pct": None})


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class AmbassadorTests(_HQ):

    def setUp(self):
        super().setUp()
        self.central(ambassador=True, ambassador_schema=connection.schema_name,
                     pitch="أول ٥٠ محل في الإمارات الروبوت ببلاش مع باقة ٣٠٠ درهم.")

    def test_hq_robot_is_the_face_of_mouss_tec(self):
        self.assertTrue(ambassador.on())
        system = agent.system_for(self.device, None, None)
        self.assertIn("سفير شركة Mouss Tec", system)
        self.assertIn("أول ٥٠ محل في الإمارات", system)
        names = {d["name"] for d in agent.tools_here()[0]["functionDeclarations"]}
        self.assertTrue({"mousstec_info", "save_lead", "find_parts"} <= names)
        long_intro = "أنا موس " + "وبعمل حاجات كتير " * 40
        with _gemini(long_intro):
            self.assertGreater(len(agent.answer(self.device, None, "ده موس، عرّف نفسك")), agent.LONGEST)
        self.central(ambassador=False)
        self.assertFalse(ambassador.on())
        self.assertNotIn("سفير شركة Mouss Tec", agent.system_for(self.device, None, None))

    def test_only_hqs_own_robot(self):
        self.central(ambassador_schema="someone_else")
        self.assertFalse(ambassador.on())
        self.assertEqual(agent.tools_here(), agent.TOOLS)
        self.assertIn("error", agent.call("save_lead", {"name": "x", "phone": "1"}, self.device, None))

    def test_the_plans_from_the_system_and_a_lead_for_us(self):
        from clients.models import Plan

        Plan.objects.create(slug="robot-gulf", name="باقة الخليج", industry="automotive",
                            monthly_price=Decimal("1500"), monthly_price_aed=Decimal("300"))
        plans = agent.call("mousstec_info", {"topic": "plans"}, self.device, None)["plans"]
        gulf = next(p for p in plans if p["name"] == "باقة الخليج")
        self.assertEqual((gulf["egp_month"], gulf["aed_month"]), ("1500", "300"))
        self.assertIn("system", agent.call("mousstec_info", {"topic": "overview"}, self.device, None))
        with mock.patch.object(ambassador.threading, "Thread") as heads_up:
            got = agent.call("save_lead", {"name": "راشد", "phone": "0501234567", "company": "قطع غيار الخليج",
                                           "field": "قطع غيار", "city": "دبي", "notes": "٣ فروع"}, self.device, None)
        self.assertTrue(got["saved"])
        self.assertIn("راشد — 0501234567", heads_up.call_args.kwargs["args"][0])     # to the owner, right away
        lead = RobotTrial.objects.get(phone="0501234567")
        self.assertEqual((lead.full_name, lead.company, lead.city), ("راشد", "قطع غيار الخليج", "دبي"))
        self.assertIn("موس سفيرنا", lead.details)
        self.assertIn("missing", agent.call("save_lead", {"name": "راشد"}, self.device, None))
