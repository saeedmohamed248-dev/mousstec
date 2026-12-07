"""🎙️ «جيميناي لايف» على السيرفر (robot/gemini_live.py): التذكرة (المفتاح ميطلعش)، أول رسالة بالبرومبت والأدوات،
الأدوات بتشتغل هنا بالصلاحيات، «أيوه» بتروح لخطوات السيستم، والرقم السري عمره ما بيروح لجوجل."""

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
