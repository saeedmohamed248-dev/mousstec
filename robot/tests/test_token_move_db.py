"""«تدوير توكن الجهاز» on a robot whose parts are sealed inside it (robot/tokenmove.py): the old key
keeps working and every part that calls with it — the brain's beat, the bridge's beat, the camera's
frame — is handed the new one. The old key stops once no part used it for QUIET_S, or at once when
«واقطع القديم فوراً» is ticked (a leaked key, a computer taken out)."""

import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import tokenmove
from robot.brain import pagelog
from robot.models import RobotDevice


@override_settings(ALLOWED_HOSTS=["*"])
class EveryPartTakesItsNewKeyTests(ERPTenantTestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-tokenmove", branch=branch)
        self.old = self.device.issue_token()
        self.device.save()

    def beat(self, token, version="brain-0.9.29"):
        return Client().post("/api/robot/v1/heartbeat/", {"firmware_version": version},
                             content_type="application/json", HTTP_X_ROBOT_TOKEN=token,
                             HTTP_HOST=self.domain.domain)

    def frame(self, token):
        return Client().post("/api/robot/v1/camera/frame/", {"motion": "0"},
                             HTTP_X_ROBOT_TOKEN=token, HTTP_HOST=self.domain.domain)

    def rotate(self):
        old_hash = self.device.api_token
        new = self.device.issue_token()
        self.device.save()
        tokenmove.begin(self.device, old_hash, new)
        return new

    def quiet_for(self, seconds):
        """No part used an old key for `seconds` (the last use moved back in time)."""
        cache.set(tokenmove._seen_key(self.device.pk), time.time() - seconds, tokenmove.MOST_S)

    def test_the_brain_the_bridge_and_the_camera_are_each_handed_the_new_key(self):
        new = self.rotate()
        self.assertEqual(self.beat(self.old).json()["new_token"], new)                 # the brain
        self.assertEqual(self.beat(self.old, version="2.6.0").json()["new_token"], new)  # the bridge
        cam = self.frame(self.old)
        self.assertEqual(cam.status_code, 200)
        self.assertEqual(cam.json()["new_token"], new)                                 # the camera
        self.assertNotIn("new_token", self.beat(new).json())
        self.assertNotIn("new_token", self.frame(new).json())

    def test_the_brain_moving_first_doesnt_lock_the_boards_out(self):
        # 🐛 the old key stopped the moment the brain beat with the new one: the bridge and the
        # camera (still on the old key) lost the motors and the camera till someone re-flashed them.
        new = self.rotate()
        self.beat(self.old)
        self.beat(new)                                                   # the brain moved
        self.assertEqual(self.beat(self.old, version="2.6.0").status_code, 200)
        self.assertEqual(self.frame(self.old).json()["new_token"], new)

    def test_the_old_key_stops_an_hour_after_its_last_use(self):
        new = self.rotate()
        self.beat(self.old)
        self.quiet_for(tokenmove.QUIET_S - 60)
        self.beat(new)
        self.assertEqual(self.beat(self.old).status_code, 200)            # used 59 min ago: still on
        self.quiet_for(tokenmove.QUIET_S + 1)
        self.beat(new)                                                   # a call with the new key ends it
        self.assertEqual(self.beat(self.old).status_code, 401)
        self.assertEqual(self.frame(self.old).status_code, 401)
        self.assertEqual(self.beat(new).status_code, 200)
        self.assertFalse(tokenmove.moving(self.device))

    def test_a_board_flashed_by_hand_first_doesnt_end_it_before_the_others_moved(self):
        new = self.rotate()
        self.frame(new)                       # the camera re-flashed with the new key, on first
        self.assertEqual(self.beat(self.old).json()["new_token"], new)     # the brain still moves

    def test_rotated_again_mid_move_every_key_so_far_gets_the_newest(self):
        first = self.rotate()
        self.beat(self.old)
        self.beat(first)                      # the brain is on the first new key
        last = self.rotate()
        self.assertEqual(self.beat(first).json()["new_token"], last)       # not locked out
        self.assertEqual(self.frame(self.old).json()["new_token"], last)

    def test_cut_now_stops_the_old_key_at_once(self):
        self.rotate()
        tokenmove.cancel(self.device)
        self.assertEqual(self.beat(self.old).status_code, 401)
        self.assertEqual(self.frame(self.old).status_code, 401)

    def test_no_rotation_no_new_key_and_a_wrong_key_is_still_refused(self):
        self.assertNotIn("new_token", self.beat(self.old).json())
        self.rotate()
        self.assertEqual(self.beat("not-a-key-at-all-xxxxxxxx").status_code, 401)

    def test_a_move_kept_by_the_server_before_this_change_still_works(self):
        # A rotation made just before the update stored one old hash under "old".
        new = self.device.issue_token()
        old_hash = RobotDevice.hash_token(self.old)
        self.device.save()
        cache.set(tokenmove._move_key(self.device.pk), {"old": old_hash, "new": new}, 60)
        cache.set(tokenmove._old_key(old_hash), self.device.pk, 60)
        self.assertEqual(self.beat(self.old, version="2.6.0").json()["new_token"], new)
        self.quiet_for(tokenmove.QUIET_S + 1)
        self.beat(new)
        self.assertEqual(self.beat(self.old).status_code, 401)

    def test_the_brain_writes_it_in_brain_ini(self):
        folder = tempfile.mkdtemp()
        ini = Path(folder) / "brain.ini"
        ini.write_text("[server]\napi_base = https://x/api/robot/v1\ntoken = OLDOLDOLDOLDOLDOLDOLDOLD\n"
                       "[audio]\nvolume = 1\n", encoding="utf-8")
        new = "N" * 48
        monitor = SimpleNamespace(last_heartbeat={"new_token": new})
        cfg = SimpleNamespace(source=ini, token="OLD")
        lines = []
        self.assertTrue(pagelog.token_moved(monitor, cfg, lines.append))
        self.assertIn(f"token = {new}\n", ini.read_text(encoding="utf-8"))
        self.assertIn("volume = 1", ini.read_text(encoding="utf-8"))
        self.assertEqual(cfg.token, new)
        self.assertFalse(pagelog.token_moved(monitor, cfg, lines.append))    # once
        bad = SimpleNamespace(last_heartbeat={"new_token": "x\n[server]\napi_base=evil"})
        self.assertFalse(pagelog.token_moved(bad, cfg, lines.append))


@override_settings(ALLOWED_HOSTS=["*"])
class TheRobotsPageTests(ERPTenantTestCase):
    """The two boxes on the robot's page: rotate (handed over), and «واقطع القديم فوراً»."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        from django.contrib.auth import get_user_model
        self.host = self.domain.domain
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-tokenpage", branch=branch)
        self.old = self.device.issue_token()
        self.device.save()
        owner = get_user_model().objects.create_superuser("tokenowner", "t@example.com", "x")
        self.client.force_login(owner)

    def save(self, **extra):
        return self.client.post(reverse("robot_ui:device_profile", args=[self.device.pk]),
                                {"name": "موس", "rotate_token": "on", "is_active": "on", **extra},
                                HTTP_HOST=self.host)

    def beat(self, token):
        return Client().post("/api/robot/v1/heartbeat/", {"firmware_version": "2.6.0"},
                             content_type="application/json", HTTP_X_ROBOT_TOKEN=token, HTTP_HOST=self.host)

    def test_rotate_hands_it_over_and_says_so(self):
        self.save()
        self.assertIn("new_token", self.beat(self.old).json())
        page = self.client.get(reverse("robot_ui:device_profile", args=[self.device.pk]), HTTP_HOST=self.host)
        self.assertContains(page, "لسه بتنقل للتوكن الجديد")

    def test_cut_now_stops_the_old_key(self):
        self.save(cut_old_token="on")
        self.assertEqual(self.beat(self.old).status_code, 401)
