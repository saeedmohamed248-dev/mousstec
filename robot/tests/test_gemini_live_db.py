"""🎙️ «جيميناي لايف» على السيرفر (robot/gemini_live.py): التذكرة (المفتاح ميطلعش)، أول رسالة بالبرومبت والأدوات،
الأدوات بتشتغل هنا بالصلاحيات، «أيوه» بتروح لخطوات السيستم، والرقم السري عمره ما بيروح لجوجل."""

import json
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from rest_framework.test import APIRequestFactory

from robot import agent, entries, gemini_live, views
from robot.models import RobotUnderstanding, RobotVoiceInteraction
from robot.tests.test_voice_wizard_db import _WizardFixture


def _token_reply(name="auth_tokens/abc"):
    resp = mock.Mock(status_code=200, text="")
    resp.json.return_value = {"name": name}
    return resp


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class GeminiLiveServerTests(_WizardFixture):

    def post(self, path, body, view):
        request = APIRequestFactory().post(f"/api/robot/v1/{path}", body, format="json", HTTP_X_ROBOT_TOKEN=self.token)
        return view(request)

    def test_a_ticket_and_the_brains_own_prompt_and_tools(self):
        with mock.patch("requests.post", return_value=_token_reply()) as asked:
            got = self.post("live/session/", {}, views.live_session).data
        self.assertEqual(got["token"], "auth_tokens/abc")
        self.assertNotIn("gm-key", str(got))                                  # the key stays here
        self.assertEqual(asked.call_args.kwargs["headers"], {"x-goog-api-key": "gm-key"})
        body = asked.call_args.kwargs["json"]
        self.assertEqual((body["uses"], body["liveConnectConstraints"]["model"]), (1, f"models/{gemini_live.model()}"))
        setup = got["setup"]
        self.assertEqual(setup["generationConfig"]["responseModalities"], ["AUDIO"])
        self.assertTrue(setup["realtimeInputConfig"]["automaticActivityDetection"]["disabled"])
        names = {d["name"] for d in setup["tools"][0]["functionDeclarations"]}
        self.assertTrue({"find_parts", "report", "media", "web_search", "draft_expense", "answer_waiting"} <= names)
        prompt = setup["systemInstruction"]["parts"][0]["text"]
        self.assertIn("answer_waiting", prompt)
        self.assertIn("سيستم المحل", prompt)
        with override_settings(ROBOT_LIVE=False):
            self.assertEqual(self.post("live/session/", {}, views.live_session).status_code, 404)
        with mock.patch("requests.post", return_value=mock.Mock(status_code=403, text="denied")):
            self.assertEqual(self.post("live/session/", {}, views.live_session).status_code, 503)

    def test_its_tools_run_here_with_the_roles(self):
        got = self.post("live/tool/", {"name": "find_parts", "args": {"query": "فلتر زيت"}, "caps": "media"},
                        views.live_tool).data
        self.assertEqual(got["result"]["parts"][0]["part_number"], "11427953125")
        self.assertFalse(got["secret"])
        got = self.post("live/tool/", {"name": "media", "args": {"action": "play", "what": "أم كلثوم"}, "caps": "media"},
                        views.live_tool).data
        self.assertEqual(got["media"], "play:song:أم كلثوم")

    def test_staff_work_asks_the_pin_and_the_pin_isnt_googles(self):
        got = gemini_live.tool(self.device, None, "draft_expense", {"amount": 200, "description": "بنزين"}, {"media"})
        self.assertTrue(got["secret"])                                        # the next sentence: /voice/
        self.assertIn("الرقم السري", got["result"]["said"])

    def test_yes_to_its_draft_goes_through_the_systems_own_steps(self):
        got = gemini_live.tool(self.device, self.manager, "draft_expense", {"amount": 200, "description": "بنزين"},
                               {"media"})
        self.assertIn("أسجله؟", got["result"]["said"])
        self.assertIsNotNone(entries.pending_for(self.device))
        got = gemini_live.tool(self.device, self.manager, "answer_waiting", {"said": "أيوه"}, {"media"})
        self.assertIsNone(entries.pending_for(self.device))
        self.till.refresh_from_db()
        self.assertEqual(self.till.balance, Decimal("800.00"))                # recorded, by the system's own rules
        self.assertTrue(got["result"]["said"])

    def test_every_sentence_is_logged_remembered_and_a_lesson(self):
        self.assertEqual(self.post("live/turn/", {"heard": "عندك فلتر زيت", "said": "أيوه بـ ٤٥٠ جنيه",
                                                  "tools": [{"name": "find_parts", "args": {"query": "فلتر زيت"},
                                                             "result": "{}"}]},
                                   views.live_turn).status_code, 204)
        row = RobotVoiceInteraction.objects.get(device=self.device)
        self.assertEqual((row.intent, row.transcript, row.payload["tools"]), ("live", "عندك فلتر زيت", ["find_parts"]))
        self.assertTrue(RobotUnderstanding.objects.filter(device=self.device, intent="agent",
                                                          heard="عندك فلتر زيت").exists())
        self.assertTrue(agent.flag("ROBOT_NOPE_UNSET"))                       # (a switch nobody set: on)

    def test_a_live_sentence_with_its_recording_teaches_our_ears_and_meaning_model(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from robot import understand

        wav = b"RIFF" + b"\0" * 64
        heard = ("عندك فلتر هوا F30", understand.Meaning("part", "عندك فلتر هوا F30؟"))
        with mock.patch.object(understand, "hear_and_mean", return_value=heard) as hearing:
            request = APIRequestFactory().post(
                "/api/robot/v1/live/turn/",
                {"heard": "عندك فلتر هوا اف تلاتين", "said": "أيوه موجود", "ears": "عندك فلتر هوا اف تلاتين",
                 "tools": json.dumps([{"name": "find_parts", "args": {"query": "فلتر هوا F30"}, "result": "{}"}]),
                 "audio": SimpleUploadedFile("said.wav", wav, content_type="audio/wav")},
                format="multipart", HTTP_X_ROBOT_TOKEN=self.token)
            self.assertEqual(views.live_turn(request).status_code, 204)
        self.assertEqual(hearing.call_args.args[1:3], (wav, "عندك فلتر هوا اف تلاتين"))
        lesson = RobotUnderstanding.objects.get(device=self.device, step=understand.AGENT_TURN_STEP)
        self.assertEqual((lesson.heard, lesson.fields["ears"]), ("عندك فلتر هوا F30", "عندك فلتر هوا اف تلاتين"))
        self.assertEqual(lesson.fields["tools"][0]["name"], "find_parts")
        with override_settings(ROBOT_LIVE_LEARN=False), mock.patch.object(understand, "hear_and_mean") as hearing:
            gemini_live.turn(self.device, None, "ازيك", "الحمد لله", [], wav=wav)
        hearing.assert_not_called()
