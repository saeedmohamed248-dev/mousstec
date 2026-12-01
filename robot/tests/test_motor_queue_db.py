"""Queued motor moves expire instead of replaying later.

With the motors not fitted yet (bridge HAS_MOTORS 0) or the net down, head
turns toward a speaker and dashboard moves pile up unacknowledged. When the
bridge polls again it must not run that backlog — only moves queued in the
last MOTOR_COMMAND_TTL. Runs on a tenant schema like the inventory suite.
"""

from unittest import mock

from django.utils import timezone
from rest_framework.test import APIRequestFactory

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import services, views
from robot.models import MotorCommandLog, RobotAlert, RobotDevice


class MotorQueueExpiryTests(ERPTenantTestCase):

    def setUp(self):
        branch = Branch.objects.order_by("id").first() or make_branch(name="الرئيسي")
        self.device = RobotDevice(name="موس", device_uid="esp-motor-test", branch=branch)
        self.token = self.device.issue_token()
        self.device.save()

    def _queue(self, direction, *, age=None):
        cmd = MotorCommandLog.objects.create(
            device=self.device, actuator="head", direction=direction, duration_ms=400)
        if age is not None:   # created_at is auto_now_add: back-date it in the DB
            MotorCommandLog.objects.filter(pk=cmd.pk).update(created_at=timezone.now() - age)
        return cmd

    def _poll(self):
        request = APIRequestFactory().get(
            "/api/robot/v1/motor/pending/", HTTP_X_ROBOT_TOKEN=self.token)
        response = views.motor_pending(request)
        self.assertEqual(response.status_code, 200)
        return [c["command_id"] for c in response.data["commands"]]

    def test_a_stale_backlog_is_never_sent(self):
        stale = self._queue("left", age=services.MOTOR_COMMAND_TTL * 2)
        fresh = self._queue("right")

        self.assertEqual(self._poll(), [fresh.pk])
        stale.refresh_from_db()
        fresh.refresh_from_db()
        # The record says the truth: the old move was never executed.
        self.assertFalse(stale.acknowledged)
        self.assertIsNone(stale.acknowledged_at)
        self.assertTrue(fresh.acknowledged)
        # And it doesn't come back on a later poll either.
        self.assertEqual(self._poll(), [])

    def test_a_move_just_inside_the_window_is_still_sent(self):
        cmd = self._queue("left", age=services.MOTOR_COMMAND_TTL / 2)
        self.assertEqual(self._poll(), [cmd.pk])


class EmergencyStopReachesTheServerTests(ERPTenantTestCase):
    """🛑 زرار الطوارئ ونهاية المشوار: الميجا ← البريدج (telemetry) ← السيرفر.

    🐛 كانوا بيتكتبوا في لوج البريدج بس: الصفحة مكانتش تعرف إن الزرار مضغوط، والحركات
    بتتسجّل «اتبعتت» والميجا بترفضها في صمت.
    """

    def setUp(self):
        branch = Branch.objects.order_by("id").first() or make_branch(name="الرئيسي")
        self.device = RobotDevice(name="موس", device_uid="esp-estop-test", branch=branch)
        self.token = self.device.issue_token()
        self.device.save()

    def _telemetry(self, body):
        request = APIRequestFactory().post("/api/robot/v1/telemetry/", body, format="json",
                                           HTTP_X_ROBOT_TOKEN=self.token)
        response = views.telemetry(request)
        self.assertEqual(response.status_code, 200)
        self.device.refresh_from_db()

    def _alerts(self):
        return RobotAlert.objects.filter(device=self.device, message=services.ESTOP_MESSAGE).count()

    def test_pressed_button_is_shown_alerted_once_and_blocks_moves(self):
        self._telemetry({"estop": True, "limit": "head:left", "battery_percent": 90})
        self.assertTrue(services.estop_pressed(self.device))
        self.assertEqual(services.hardware_state(self.device)["limit"], "head:left")
        self.assertEqual(self._alerts(), 1)
        self._telemetry({"estop": True})                     # still held: no second alert
        self.assertEqual(self._alerts(), 1)
        self.assertIsNone(services.look_at(self.device, 0.9))   # head-follow doesn't queue moves

        request = APIRequestFactory().post(
            "/api/robot/v1/motor/", {"actuator": "head", "direction": "left", "duration_ms": 300},
            format="json", HTTP_X_ROBOT_TOKEN=self.token)
        with mock.patch.object(views, "_require_permission", return_value=(None, None)):
            response = views.motor(request)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(MotorCommandLog.objects.filter(device=self.device).exists())

        self._telemetry({"estop": False})
        self.assertFalse(services.estop_pressed(self.device))
        self.assertIsNotNone(services.look_at(self.device, 0.9))
        # The per-motor readings still work next to the hardware state.
        self._telemetry({"motor_current": {"head": 2.0}})
        self.assertEqual(self.device.motor_health["head"]["last_a"], 2.0)
        self.assertIn(services.HW_STATE_KEY, self.device.motor_health)

    def test_a_garbage_limit_is_ignored(self):
        self._telemetry({"limit": "legs:fly"})
        self.assertNotIn("limit", services.hardware_state(self.device))

    def test_stop_all_queues_a_stop_for_every_motor(self):
        services.stop_all_motors(self.device)
        request = APIRequestFactory().get("/api/robot/v1/motor/pending/", HTTP_X_ROBOT_TOKEN=self.token)
        frames = sorted(c["frame"] for c in views.motor_pending(request).data["commands"])
        self.assertEqual(frames, ["<arm_left:stop:0>", "<arm_right:stop:0>", "<head:stop:0>", "<track:stop:0>"])
