"""🎟️ إضافات موس المدفوعة (robot/entitlements.py): المحل اللي مالوش اشتراك كل حاجة مفتوحة عنده؛
اللي ليه اشتراك من غير «الورشة» مابيشرحش أعطال، ومن غير «الونس» مابيدردشش ولا بيشغّل أغاني —
والأساسي (القطع والأسعار والقرآن) شغال دايماً. الاشتراك اللي عدّى تاريخه بيقفل الإضافات بس."""

import time
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.utils import timezone

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch, make_inventory, make_product
from robot import entitlements, services
from robot.models import RobotDevice
from robot.tests.test_understand_db import means


@override_settings(GEMINI_API_KEY="test-key")
class EntitlementTests(ERPTenantTestCase):

    def setUp(self):
        from robot_store.models import RobotEntitlement
        cache.clear()
        self.addCleanup(cache.clear)
        # جدول الاشتراكات في public — مابيترجعش مع كل اختبار هنا، فبنمسحه بإيدنا
        RobotEntitlement.objects.filter(tenant=connection.tenant).delete()
        self.addCleanup(lambda: RobotEntitlement.objects.filter(tenant=connection.tenant).delete())
        self.branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-plan", branch=self.branch)
        self.device.issue_token()
        self.device.save()
        make_inventory(make_product(name="فلتر زيت", part_number="11427953125", retail_price="450", car_model=""),
                       self.branch, quantity=5)
        patcher = mock.patch.object(services, "shelf_location", return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)

    def say(self, text, meaning, reply="رد الذكاء"):
        from robot import views

        def gemini(parts, **kwargs):
            return meaning if kwargs.get("what") == "understand" else reply
        request = SimpleNamespace(data={"transcript": text, "ptt": "1"}, robot_employee=None)
        with mock.patch("robot.audio.gemini_generate", side_effect=gemini):
            body, _listen = views._voice_turn(request, self.device, None, {"t0": time.monotonic()})
        return body

    def _plan(self, **skills):
        from robot_store.models import RobotEntitlement
        RobotEntitlement.objects.update_or_create(tenant=connection.tenant, defaults=skills)
        entitlements.forget(connection.schema_name)

    def test_no_plan_means_everything_on(self):
        self.assertEqual(entitlements.skills_for(), {"workshop": True, "live": True, "companion": True})
        body = self.say("الماتش امبارح كان عامل ازاي في رأيك", means("chat", "رأيك في ماتش امبارح؟"),
                        reply="كان ماتش حلو. انت كنت مع مين؟")
        self.assertEqual(body["reply"], "كان ماتش حلو. انت كنت مع مين؟")

    def test_base_plan_keeps_the_shop_and_closes_the_extras(self):
        self._plan(workshop=False, live=False, companion=False)
        body = self.say("العربية طالعة كود P0301", means("workshop", "العربية طالعة كود P0301 يعني إيه؟"),
                        reply="SHOULD-NOT")
        self.assertEqual(body["reply"], entitlements.WORKSHOP_OFF)
        body = self.say("الماتش امبارح كان عامل ازاي في رأيك", means("chat", "رأيك في ماتش امبارح؟"),
                        reply="SHOULD-NOT")
        self.assertEqual(body["reply"], entitlements.COMPANION_OFF)
        body = self.say("عندك فلتر زيت", means("part", "عندك فلتر زيت؟"), reply="SHOULD-NOT")
        self.assertIn("فلتر زيت", body["reply"])                   # الأساسي شغال
        from robot import assistant
        reply, payload = assistant.media_reply({"do": "play", "what": "song", "query": "أم كلثوم"}, None, {"media"})
        self.assertEqual((reply, payload.get("plan_off")), (entitlements.SONGS_OFF, "companion"))
        reply, payload = assistant.media_reply({"do": "play", "what": "quran"}, None, {"media"})
        self.assertEqual(payload.get("action"), "media")            # القرآن في الأساسي

    def test_workshop_addon_and_expiry(self):
        self._plan(workshop=True, live=False, companion=False)
        self.assertTrue(entitlements.allows("workshop"))
        body = self.say("العربية طالعة كود P0301", means("workshop", "العربية طالعة كود P0301 يعني إيه؟"),
                        reply="ده مس فاير في السلندر الأول. أكمّلك؟")
        self.assertEqual(body["reply"], "ده مس فاير في السلندر الأول. أكمّلك؟")
        self._plan(workshop=True, active_until=timezone.localdate() - timedelta(days=1))
        self.assertFalse(entitlements.allows("workshop"))            # الاشتراك خلص ⇒ الإضافة قفلت

    def test_live_is_stopped_when_the_addon_is_off(self):
        from robot import fblive
        fblive.start(self.device)
        self._plan(live=False)
        with mock.patch.object(fblive, "page") as page:
            self.assertEqual(fblive.turn(self.device), 0)
            page.assert_not_called()
        self.assertFalse(fblive.state(self.device))

    def test_override_for_the_online_trial(self):
        self._plan(workshop=True, live=True, companion=True)
        with entitlements.override({"workshop": False}):
            self.assertFalse(entitlements.allows("workshop"))
            self.assertFalse(entitlements.allows("companion"))
        self.assertTrue(entitlements.allows("workshop"))


@override_settings(GEMINI_API_KEY="test-key")
class OnlineTrialBrainTests(ERPTenantTestCase):
    """🧪 «جرّب موس» (robot_store/demo.py): نفس المخ في المحل التجريبي — بصفة زبون، من بياناته."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        make_inventory(make_product(name="فلتر زيت", part_number="11427953125", retail_price="450", car_model=""),
                       branch, quantity=5)

    def test_the_demo_brain_answers_from_the_demo_shop(self):
        from robot_store import demo

        def gemini(parts, **kwargs):
            return means("part", "عندك فلتر زيت؟") if kwargs.get("what") == "understand" else "SHOULD-NOT"
        with mock.patch("robot.audio.gemini_generate", side_effect=gemini), \
                mock.patch.object(services, "shelf_location", return_value=""):
            reply = demo._brain(connection.schema_name, "عندك فلتر زيت", [])
        self.assertIn("فلتر زيت", reply)
        self.assertIn("450", reply)
        device = RobotDevice.objects.get(device_uid=demo.DEVICE_UID)
        self.assertEqual(device.name, "🌐 تجربة الموقع")
