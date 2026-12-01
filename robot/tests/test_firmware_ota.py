"""📦 البريدج والكاميرا بيحدّثوا نفسهم (robot/firmware_ota.py).

* البوردة اللي بتقول الـ build بتاعها وهو مش اللي على السيرفر ⇒ الرد فيه {"firmware": …}.
* نفس الـ build، أو فيرموير قديم مبيقولش build، أو OTA مقفول، أو ملف ناقص ⇒ مفيش عرض.
* الملف بيتنزّل بمفتاح الروبوت بس.
"""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.test import Client, SimpleTestCase, override_settings

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import firmware_ota
from robot.models import RobotDevice

BIN = b"\xe9" + b"firmware-bytes" * 100


def _dist(tmp: Path, *, size=None):
    (tmp / "bridge.bin").write_bytes(BIN)
    (tmp / "cam.bin").write_bytes(BIN)
    entry = {"build": "abc123", "size": len(BIN) if size is None else size,
             "md5": hashlib.md5(BIN).hexdigest()}
    (tmp / "manifest.json").write_text(json.dumps({"bridge": entry, "cam": dict(entry, build="cam999")}))


class OfferTests(SimpleTestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        p = mock.patch.object(firmware_ota, "DIST", self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def test_offered_only_when_the_build_differs(self):
        _dist(self.tmp)
        self.assertEqual(firmware_ota.offer("bridge", "old1"),
                         {"build": "abc123", "size": len(BIN), "md5": hashlib.md5(BIN).hexdigest()})
        self.assertIsNone(firmware_ota.offer("bridge", "abc123"))      # already on it
        self.assertIsNone(firmware_ota.offer("bridge", ""))            # old firmware: no OTA in it
        self.assertEqual(firmware_ota.offer("cam", "abc123")["build"], "cam999")
        self.assertIsNone(firmware_ota.offer("mega", "x"))
        with mock.patch.dict(os.environ, {"ROBOT_FIRMWARE_OTA": "0"}):
            self.assertIsNone(firmware_ota.offer("bridge", "old1"))

    def test_nothing_without_a_complete_file(self):
        self.assertIsNone(firmware_ota.offer("bridge", "old1"))        # no dist at all
        _dist(self.tmp, size=len(BIN) + 7)                              # half-copied
        self.assertIsNone(firmware_ota.offer("bridge", "old1"))


@override_settings(ALLOWED_HOSTS=["*"])
class BoardsUpdateThemselvesTests(ERPTenantTestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.tmp = Path(tempfile.mkdtemp())
        _dist(self.tmp)
        p = mock.patch.object(firmware_ota, "DIST", self.tmp)
        p.start()
        self.addCleanup(p.stop)
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-ota", branch=branch)
        self.token = self.device.issue_token()
        self.device.save()

    def test_the_bridge_is_offered_and_downloads_with_its_key(self):
        beat = Client().post("/api/robot/v1/heartbeat/", {"firmware_version": "2.8.0", "fw_build": "old"},
                             content_type="application/json", HTTP_X_ROBOT_TOKEN=self.token,
                             HTTP_HOST=self.domain.domain)
        self.assertEqual(beat.json()["firmware"]["build"], "abc123")
        same = Client().post("/api/robot/v1/heartbeat/", {"firmware_version": "2.8.0", "fw_build": "abc123"},
                             content_type="application/json", HTTP_X_ROBOT_TOKEN=self.token,
                             HTTP_HOST=self.domain.domain)
        self.assertNotIn("firmware", same.json())
        brain = Client().post("/api/robot/v1/heartbeat/", {"firmware_version": "brain-1.0", "fw_build": "x"},
                              content_type="application/json", HTTP_X_ROBOT_TOKEN=self.token,
                              HTTP_HOST=self.domain.domain)
        self.assertNotIn("firmware", brain.json())                      # the PC brain has its own updates
        got = Client().get("/api/robot/v1/firmware/bridge/", HTTP_X_ROBOT_TOKEN=self.token,
                           HTTP_HOST=self.domain.domain)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(b"".join(got.streaming_content), BIN)
        nokey = Client().get("/api/robot/v1/firmware/bridge/", HTTP_HOST=self.domain.domain)
        self.assertEqual(nokey.status_code, 401)
        self.assertEqual(Client().get("/api/robot/v1/firmware/mega/", HTTP_X_ROBOT_TOKEN=self.token,
                                      HTTP_HOST=self.domain.domain).status_code, 404)

    def test_the_camera_is_offered_on_its_frame_reply(self):
        frame = Client().post("/api/robot/v1/camera/frame/", {"motion": "0", "fw": "old"},
                              HTTP_X_ROBOT_TOKEN=self.token, HTTP_HOST=self.domain.domain)
        self.assertEqual(frame.json()["firmware"]["build"], "cam999")
