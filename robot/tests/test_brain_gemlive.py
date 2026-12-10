"""🎙️ «جيميناي لايف» على مخ موس (robot/brain/gemlive.py): الجملة اللي للروبوت بصوتها لجوجل، وجوجل بيرد بصوته
والأدوات على السيرفر — والرقم السري و/أو أي عطل: /voice/ زي الأول."""

import base64
import json
import time
import unittest
from unittest import mock

import numpy as np

from robot.brain import gemlive, wavs
from robot.brain.server import Answer

SETUP = {"model": "models/gemini-3.8-live", "tools": []}
VOICE = base64.b64encode(np.full(2400, 1000, dtype="<i2").tobytes()).decode()     # 0.1 s at 24 kHz


class FakeSocket:
    def __init__(self, *script):
        self.sent, self.script, self.closed = [], list(script), False

    def send(self, raw):
        if self.closed:
            raise ConnectionError("closed")
        self.sent.append(json.loads(raw))

    def recv(self):
        return json.dumps(self.script.pop(0)) if self.script else ""

    def close(self):
        self.closed = True


def _said(text, heard="عندك فلتر زيت"):
    return [{"serverContent": {"inputTranscription": {"text": heard}}},
            {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000",
                                                                        "data": VOICE}}]},
                               "outputTranscription": {"text": text}}},
            {"serverContent": {"turnComplete": True}}]


class GeminiLiveTests(unittest.TestCase):

    def setUp(self):
        self.server = mock.Mock()
        self.server.live_session.return_value = {"url": "wss://google", "token": "tok-1", "setup": SETUP,
                                                 "model": "gemini-3.8-live"}
        self.server.voice.return_value = Answer(wav=None, reply="من السيرفر", transcript="", addressed=True)
        self.sockets = []
        self.lines = []

    def live(self, *sockets):
        queue = list(sockets)

        def connect(url, token, timeout):
            self.sockets.append((url, token))
            return queue.pop(0)
        return gemlive.GeminiLive(self.server, log=self.lines.append, connect=connect)

    def ask(self, live, **extra):
        kw = {"transcript": "يا موس عندك فلتر زيت", "wav": wavs.ulaw_wav(np.zeros(8000, np.int16)), "check": True,
              "caps": "media"}
        kw.update(extra)
        return live.voice(**kw)

    def _logged(self):
        for _ in range(50):
            if self.server.live_turn.called:
                return self.server.live_turn.call_args
            time.sleep(0.01)
        return None

    def test_a_sentence_answered_voice_to_voice_with_the_systems_tools(self):
        self.server.live_tool.return_value = {"result": {"parts": [{"name": "فلتر زيت", "price": "450 جنيه"}]},
                                              "media": "", "secret": False}
        ws = FakeSocket({"setupComplete": {}},
                        {"toolCall": {"functionCalls": [{"id": "c1", "name": "find_parts",
                                                         "args": {"query": "فلتر زيت"}}]}},
                        *_said("أيوه، فلتر الزيت موجود بـ ٤٥٠ جنيه."))
        answer = self.ask(self.live(ws))
        self.assertEqual(self.sockets, [("wss://google", "tok-1")])
        self.assertEqual(ws.sent[0], {"setup": SETUP})
        self.assertEqual(ws.sent[1], {"realtimeInput": {"activityStart": {}}})
        chunk = ws.sent[2]["realtimeInput"]["audio"]
        self.assertEqual(chunk["mimeType"], "audio/pcm;rate=16000")
        self.assertEqual(len(base64.b64decode(chunk["data"])), gemlive.CHUNK_BYTES)
        self.assertIn({"realtimeInput": {"activityEnd": {}}}, ws.sent)
        self.server.live_tool.assert_called_once_with("find_parts", {"query": "فلتر زيت"}, caps="media")
        self.assertEqual(ws.sent[-1], {"toolResponse": {"functionResponses": [
            {"id": "c1", "name": "find_parts", "response": {"parts": [{"name": "فلتر زيت", "price": "450 جنيه"}]}}]}})
        self.assertEqual((answer.reply, answer.transcript, answer.intent), ("أيوه، فلتر الزيت موجود بـ ٤٥٠ جنيه.",
                                                                            "عندك فلتر زيت", "live"))
        _tag, rate, samples = wavs.parse(answer.wav)
        self.assertEqual((rate, len(samples)), (gemlive.OUT_RATE, 2400))
        self.server.voice.assert_not_called()
        logged = self._logged()
        self.assertEqual(logged.args[:2], ("عندك فلتر زيت", "أيوه، فلتر الزيت موجود بـ ٤٥٠ جنيه."))
        self.assertEqual(logged.args[2][0]["name"], "find_parts")
        # 🎓 the recording and what these ears wrote go up with it: our ears and meaning model learn from it
        self.assertEqual(logged.kwargs["ears"], "يا موس عندك فلتر زيت")
        self.assertEqual(wavs.parse(logged.kwargs["wav"])[1], 16000)

    def test_one_session_for_the_conversation_and_the_player_gets_the_song(self):
        self.server.live_tool.return_value = {"result": {"said": "حاضر"}, "media": "play:song:أم كلثوم",
                                              "secret": False}
        ws = FakeSocket({"setupComplete": {}}, *_said("عندنا."),
                        {"toolCall": {"functionCalls": [{"id": "m", "name": "media", "args": {"action": "play"}}]}},
                        *_said("حاضر، هشغّلها."))
        live = self.live(ws)
        self.ask(live)
        answer = self.ask(live, transcript="شغلي أم كلثوم")
        self.assertEqual(len(self.sockets), 1)                              # the same session: it remembers
        self.assertEqual(answer.media, "play:song:أم كلثوم")

    def test_the_pin_never_goes_to_google(self):
        self.server.live_tool.return_value = {"result": {"said": "قولي الرقم السري"}, "media": "", "secret": True}
        ws = FakeSocket({"setupComplete": {}},
                        {"toolCall": {"functionCalls": [{"id": "e", "name": "draft_expense", "args": {"amount": 200}}]}},
                        *_said("ده للموظفين بس. قولي الرقم السري بتاعك؟"),
                        *_said("تمام."))
        live = self.live(ws)
        self.ask(live)
        self.assertTrue(live.secret)
        sent_before = len(ws.sent)
        self.server.voice.return_value = Answer(wav=None, reply="مصروف ٢٠٠ بنزين. أسجله؟", transcript="••••",
                                                addressed=True)
        self.assertEqual(self.ask(live, transcript="اتنين اربعة ستة تمانية").reply, "مصروف ٢٠٠ بنزين. أسجله؟")
        self.assertEqual(len(ws.sent), sent_before)                         # nothing went to Google
        self.assertFalse(live.secret)
        live.close()                                                        # (a new session tells what it missed)
        ws2 = FakeSocket({"setupComplete": {}}, *_said("اتسجل."))
        live._connect = lambda url, token, timeout: ws2
        self.ask(live, transcript="أيوه")
        note = ws2.sent[1]["clientContent"]["turns"][0]["parts"][0]["text"]
        self.assertIn("مصروف ٢٠٠ بنزين", note)
        self.assertNotIn("اربعة", note)

    def test_anything_wrong_is_answered_over_voice_as_before(self):
        def refused(url, token, timeout):
            raise ConnectionError("403")
        live = gemlive.GeminiLive(self.server, log=self.lines.append, connect=refused)
        self.assertEqual(self.ask(live).reply, "من السيرفر")
        self.server.live_session.return_value = None                       # live off on the server
        self.assertEqual(self.ask(live).reply, "من السيرفر")
        self.assertEqual(self.ask(self.live(), wav=None).reply, "من السيرفر")            # no recording
        self.assertEqual(self.ask(self.live(), reply_audio="").reply, "من السيرفر")    # the server's check only
        self.assertTrue(any("/voice/ as before" in line for line in self.lines))

    def test_a_session_google_ended_is_opened_again_once(self):
        old = FakeSocket({"setupComplete": {}}, *_said("أول."))
        live = self.live(old, FakeSocket({"setupComplete": {}}, *_said("تاني.")))
        self.ask(live)
        old.closed = True                                                  # Google closed it meanwhile
        self.assertEqual(self.ask(live).reply, "تاني.")
        self.assertEqual(len(self.sockets), 2)
        self.server.voice.assert_not_called()

    def test_a_quiet_shop_starts_a_fresh_session_the_old_talk_isnt_paid_again(self):
        now = [1000.0]
        first, second = FakeSocket({"setupComplete": {}}, *_said("أول.")), FakeSocket({"setupComplete": {}}, *_said("تاني."))
        queue = [first, second]
        live = gemlive.GeminiLive(self.server, log=self.lines.append, clock=lambda: now[0],
                                  connect=lambda url, token, timeout: queue.pop(0))
        self.ask(live)
        now[0] += gemlive.IDLE_S - 5
        live.heartbeat("brain-x")                                          # still talking: kept
        self.assertFalse(first.closed)
        now[0] += 10
        live.heartbeat("brain-x")                                          # two quiet minutes: closed
        self.assertTrue(first.closed)
        self.server.heartbeat.assert_called_with("brain-x")                # and the server's heartbeat as ever
        self.assertEqual(self.ask(live).reply, "تاني.")
        self.assertEqual(queue, [])                                         # a new one for the next customer

    def test_a_quiet_session_is_renewed_even_without_a_heartbeat(self):
        now = [1000.0]
        queue = [FakeSocket({"setupComplete": {}}, *_said("أول.")), FakeSocket({"setupComplete": {}}, *_said("تاني."))]
        live = gemlive.GeminiLive(self.server, log=self.lines.append, clock=lambda: now[0],
                                  connect=lambda url, token, timeout: queue.pop(0))
        self.ask(live)
        now[0] += gemlive.IDLE_S + 1
        self.assertEqual(self.ask(live).reply, "تاني.")
        self.assertEqual(queue, [])

    def test_what_google_counted_goes_to_the_server(self):
        counted = {"promptTokenCount": 7400, "responseTokenCount": 210, "totalTokenCount": 7610,
                   "promptTokensDetails": [{"modality": "AUDIO", "tokenCount": 400}]}
        ws = FakeSocket({"setupComplete": {}}, {"usageMetadata": {"totalTokenCount": 10}}, *_said("أيوه.")[:2],
                        {"serverContent": {"turnComplete": True}, "usageMetadata": counted})
        self.ask(self.live(ws))
        self.assertEqual(self._logged().kwargs["usage"], counted)              # the biggest: the turn's
        self.assertTrue(any("7610 tokens" in line for line in self.lines))

    def test_brain_ini(self):
        from robot.brain import config

        with mock.patch.object(config, "_candidates", return_value=[]):
            self.assertFalse(config.load().gemini_live)
        self.assertIsNone(gemlive.wrap(self.server, mock.Mock(gemini_live=False), print))
        self.assertIsInstance(gemlive.wrap(self.server, mock.Mock(gemini_live=True), print), gemlive.GeminiLive)

    def test_a_refused_session_is_answered_by_voice_and_live_rests(self):
        from robot.brain.server import ServerDown

        now = [1000.0]
        self.server.live_session.side_effect = ServerDown("/live/session/ → 503: token: 400")
        live = gemlive.GeminiLive(self.server, log=self.lines.append, clock=lambda: now[0],
                                  connect=lambda url, token, timeout: self.fail("no session: no socket"))
        self.ask(live)                                                    # answered by /voice/, not «مسمعتكش»
        self.assertEqual(self.server.voice.call_count, 1)
        self.assertTrue(any("503: token: 400" in line for line in self.lines))
        self.ask(live)                                                    # resting: straight to /voice/
        self.assertEqual(self.server.live_session.call_count, 1)
        now[0] += gemlive.REST_S + 1
        self.ask(live)                                                    # tried again after the rest
        self.assertEqual(self.server.live_session.call_count, 2)

    def test_a_hand_edited_brain_ini_never_stops_the_robot(self):
        # [live] twice, a key twice, and the BOM some Notepads put first: it starts, the last one counts
        import tempfile
        from pathlib import Path

        from robot.brain import config

        with tempfile.TemporaryDirectory() as folder:
            ini = Path(folder) / "brain.ini"
            ini.write_bytes("\ufeff[server]\napi_base = https://x.mousstec.com/api/robot/v1\ntoken = t\n"
                            "[live]\ngemini = no\n\n[live]\ngemini = no\ngemini = yes\n".encode("utf-8"))
            cfg = config.load(ini)
        self.assertTrue(cfg.gemini_live)
        self.assertEqual(cfg.api_base, "https://x.mousstec.com/api/robot/v1")


if __name__ == "__main__":
    unittest.main()
