"""📶 واي فاي الروبوت من السوبر أدمن (robot/wifimove.py): الشبكة بتوصل للبوردة اللي تعرف تغيّر بس، والباسورد
مابيتحفظش في قاعدة البيانات ومابيظهرش في صفحة، وبيتمسح أول ما كل بوردة تقول حصل إيه."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import Client, RequestFactory, override_settings

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import wifimove
from robot.models import RobotDevice

SECRET = "shop-pass-77"


@override_settings(ALLOWED_HOSTS=["*"])
class WifiMoveTests(ERPTenantTestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس الصغير", device_uid="mini-wifi", branch=branch)
        self.token = self.device.issue_token()
        self.device.save()

    def beat(self, **wifi):
        body = {"firmware_version": "2.9.0-mini", **({"wifi": wifi} if wifi else {})}
        got = Client().post("/api/robot/v1/heartbeat/", body, content_type="application/json",
                            HTTP_X_ROBOT_TOKEN=self.token, HTTP_HOST=self.domain.domain)
        self.assertEqual(got.status_code, 200)
        return got.json()

    def frame(self, **fields):
        got = Client().post("/api/robot/v1/camera/frame/", {"motion": "0", **fields},
                            HTTP_X_ROBOT_TOKEN=self.token, HTTP_HOST=self.domain.domain)
        self.assertEqual(got.status_code, 200)
        return got.json()

    def test_only_a_board_that_can_take_it_is_handed_the_network(self):
        order = wifimove.ask(self.device, "Shop", SECRET)
        self.assertNotIn("wifi", self.beat())                       # the shop robot's bridge
        self.assertNotIn("wifi", self.frame())                      # an older camera
        self.assertEqual(self.beat(ssid="Home", id="", result="")["wifi"],
                         {"id": order, "ssid": "Shop", "pass": SECRET})
        self.assertEqual(self.frame(wifi_ssid="Home", wifi_id="", wifi_result="")["wifi"]["pass"], SECRET)

    def test_the_password_goes_once_every_board_has_answered(self):
        order = wifimove.ask(self.device, "Shop", SECRET)
        self.beat(ssid="Home", id="", result="")
        self.frame(wifi_ssid="Home", wifi_id="", wifi_result="")
        self.assertNotIn("wifi", self.beat(ssid="Shop", id=order, result="ok"))
        self.assertIn("wifi", self.frame(wifi_ssid="Home", wifi_id="", wifi_result=""))      # still to move
        self.frame(wifi_ssid="Home", wifi_id=order, wifi_result="not_joined")
        self.assertEqual(cache.get(wifimove._ask_key(self.device.pk))["pass"], "")
        state = wifimove.state(self.device)
        self.assertEqual([(p["part"], p["ssid"], p["result"]) for p in state["parts"]],
                         [("body", "Shop", "ok"), ("cam", "Home", "not_joined")])
        self.assertFalse(state["waiting"])

    def test_it_waits_encrypted_and_never_in_the_page_state(self):
        wifimove.ask(self.device, "Shop", SECRET)
        self.beat(ssid="Home", id="", result="")
        self.assertNotIn(SECRET, str(cache.get(wifimove._ask_key(self.device.pk))))
        self.assertNotIn(SECRET, str(wifimove.state(self.device)))

    def test_what_wifi_itself_allows(self):
        self.assertEqual(wifimove.problem("Shop", SECRET), "")
        self.assertEqual(wifimove.problem("مفتوحة", ""), "")
        self.assertEqual(wifimove.problem("", SECRET), "ssid")
        self.assertEqual(wifimove.problem("ش" * 17, SECRET), "ssid")            # 34 bytes
        self.assertEqual(wifimove.problem("Shop", "1234567"), "password")
        self.assertEqual(wifimove.problem("Shop", "باسورد-طويل"), "password")

    def _post(self, **fields):
        from django.contrib.messages.storage.fallback import FallbackStorage

        from robot_store import brain_admin
        request = RequestFactory().post("/superadmin/robots/brain/wifi/", fields)
        request.user = get_user_model()(username="hq", is_superuser=True, is_staff=True, is_active=True)
        request.session = {}
        request._messages = FallbackStorage(request)
        return brain_admin.wifi(request)

    def test_the_super_admins_form(self):
        robot = f"{connection.tenant.pk}:{self.device.pk}"
        self.assertEqual(self._post(robot=robot, ssid="Shop", password="short").status_code, 302)
        self.assertIsNone(cache.get(wifimove._ask_key(self.device.pk)))
        self.assertEqual(self._post(robot="x", ssid="Shop", password=SECRET).status_code, 302)
        self.assertIsNone(cache.get(wifimove._ask_key(self.device.pk)))
        self.assertEqual(self._post(robot=robot, ssid="Shop", password=SECRET).status_code, 302)
        self.assertEqual(self.beat(ssid="Home", id="", result="")["wifi"]["pass"], SECRET)
