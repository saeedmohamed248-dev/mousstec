"""«تدوير توكن الجهاز» on a robot whose computer is sealed inside it (robot/tokenmove.py): the old key
works till the brain's next beat, which brings the new key; the brain writes it in brain.ini and the
old key stops the moment the new one is used. Only the brain is handed it."""

import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.core.cache import cache
from django.test import Client, override_settings

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import tokenmove
from robot.brain import pagelog
from robot.models import RobotDevice


@override_settings(ALLOWED_HOSTS=["*"])
class TheBrainTakesItsNewKeyTests(ERPTenantTestCase):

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

    def rotate(self):
        old_hash = self.device.api_token
        new = self.device.issue_token()
        self.device.save()
        tokenmove.begin(self.device, old_hash, new)
        return new

    def test_the_old_key_hands_the_brain_the_new_one_then_stops(self):
        new = self.rotate()
        bridge = self.beat(self.old, version="2.5.0")
        self.assertEqual(bridge.status_code, 200)
        self.assertNotIn("new_token", bridge.json())               # a board is never handed it
        resp = self.beat(self.old)
        self.assertEqual(resp.json()["new_token"], new)
        self.assertNotIn("new_token", self.beat(new).json())         # the brain is on the new key now…
        self.assertEqual(self.beat(self.old).status_code, 401)       # …and the old one is done

    def test_no_rotation_no_new_key_and_a_wrong_key_is_still_refused(self):
        self.assertNotIn("new_token", self.beat(self.old).json())
        self.rotate()
        self.assertEqual(self.beat("not-a-key-at-all-xxxxxxxx").status_code, 401)

    def test_rotated_twice_before_the_brain_came_the_first_key_gets_the_last(self):
        self.rotate()
        last = self.rotate()
        self.assertEqual(self.beat(self.old).json()["new_token"], last)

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
