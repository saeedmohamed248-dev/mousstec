"""From the shop's log of 26/10 (brain-0.8.2): what the robot heard, said and
waited for — each case as it happened, and the fix that answers it.

robot/tests/test_shop_log_fixes_db.py asks the server the same questions.
"""

import io
import os
import sys
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import numpy as np

from robot import audio, brain_package, services, teachers
from robot.brain import config, knowledge, loop, replies, server, slang, talk, vad
from robot.tests.test_brain_offline import _clip

HOURS = {"topic": "hours", "questions": ["مواعيدكم", "مواعيد الشغل", "بتفتحوا امتى"], "answer": "من 10 لـ 11."}
PHONE = {"topic": "phone", "questions": ["رقم تليفونكم", "رقمكم", "رقم المحل"], "answer": "0 1 1 2."}
WARRANTY = {"topic": "warranty", "questions": ["فيه ضمان"], "answer": "3 شهور."}
FILTERS = [{"name": "فلتر زيت MINI - JP", "model": ""}, {"name": "فلتر زيت - E90 - JP", "model": ""},
           {"name": "فلتر زيت - BOSCH - E90", "model": ""}]
CATALOG = {
    "generated_at": "2026-10-26T12:00:00+02:00",
    "wake": {"name": "موس", "aliases": []},
    "parts": [
        {"part_number": "OF-MINI", "name": "فلتر زيت MINI - JP", "retail_price": 350, "stock": 2},
        {"part_number": "OF-E90", "name": "فلتر زيت - E90 - JP", "retail_price": 300, "stock": 4},
        {"part_number": "OF-BOSCH", "name": "فلتر زيت - BOSCH - E90", "retail_price": 420, "stock": 1},
        {"part_number": "HOSE-1", "name": "خرطوم علوي من موتور لمبرد الزيت F25 N20 - RAPRO",
         "retail_price": 567, "stock": 0},
        {"part_number": "OIL-1", "name": "زيت موتور - SHELL", "retail_price": 900, "stock": 5},
        {"part_number": "SENS-1", "name": "حساس ساعة الزيت - F30 - BST", "retail_price": 1500, "stock": 0},
    ],
    "replies": [HOURS, PHONE],
}


class ShopRepliesHeardRightTests(unittest.TestCase):
    """«مواعيد الشغل بتاعتكو الساعة كام؟» → «تقصد حساس ساعة الزيت؟»; «مش الرقم
    بتاعها» → the branch's phone number."""

    def match(self, said):
        found = replies.match(said, [HOURS, PHONE, WARRANTY])
        return (found[0]["topic"], found[1]) if found else None

    def test_the_time_and_whose_are_no_part(self):
        self.assertEqual(self.match("مواعيد الشغل بتاعتكو الساعة كام؟"), ("hours", ""))
        self.assertEqual(self.match("مواعيد الشغل بتاعتكو النهارده الساعة كام"), ("hours", ""))
        self.assertEqual(self.match("فيه ضمان على الطرمبة؟"), ("warranty", "الطرمبه"))   # still the part's

    def test_the_parts_number_is_not_the_shops_phone(self):
        for said in ("مش الرقم بتاعها", "معرفش رقمها", "مش عارف الرقم", "الرقم كام"):
            with self.subTest(said):
                self.assertIsNone(self.match(said))
        self.assertEqual(self.match("رقمكم كام؟"), ("phone", ""))
        self.assertEqual(self.match("ممكن رقم المحل"), ("phone", ""))

    def test_offline_the_same(self):
        k = knowledge.Knowledge(CATALOG)
        self.assertEqual(k.answer("يا موس مواعيد الشغل بتاعتكو الساعة كام؟", now=10.0).text, HOURS["answer"])
        self.assertNotEqual(k.answer("يا موس مش الرقم بتاعها", now=11.0).text, PHONE["answer"])


class SmallTalkTests(unittest.TestCase):
    """«الساعة كام؟» was «تقصد حساس ساعة الزيت؟»; «خطأ» waited 8 s on the AI to say sorry."""

    def reply(self, said, now=None):
        chat = talk.small_talk(said)
        self.assertIsNotNone(chat, said)
        return talk.small_talk_reply(chat, "موس", now=now)

    def test_what_time_it_is_the_egyptian_way(self):
        for at, said in ((datetime(2026, 10, 26, 16, 20), "الساعة أربعة وتلت العصر."),
                         (datetime(2026, 10, 26, 16, 43), "الساعة خمسة إلا ربع العصر."),
                         (datetime(2026, 10, 26, 10, 0), "الساعة عشرة الصبح."),
                         (datetime(2026, 10, 26, 23, 58), "الساعة اتناشر بالليل.")):
            with self.subTest(at):
                self.assertEqual(self.reply("الساعة كام؟", at)[0], said)

    def test_wrong_is_a_sorry_and_a_new_start(self):
        said, _clips, over = self.reply("خطأ")
        self.assertEqual(said, talk.MISUNDERSTOOD)
        self.assertTrue(over)
        self.assertIn(talk.MISUNDERSTOOD, talk.PHRASES)            # in the voice bank: said offline too


class BrandsAndOriginsTests(unittest.TestCase):
    """«عندك فلتر زيت ميني كوبر؟» asked «تقصد أنهي؟» among three, then «بكام سعر
    الياباني؟» was «ملقتش القطعة»."""

    def test_arabic_said_english_written(self):
        self.assertIn("mini", slang.forms("ميني"))
        self.assertIn("jp", slang.forms("ياباني"))
        self.assertIn("bosch", slang.forms("بوش"))

    def test_picked_from_what_was_offered(self):
        self.assertEqual(talk.pick_choice("البوش", FILTERS), 2)
        self.assertEqual(talk.pick_choice("الياباني بتاع الميني", FILTERS), 0)
        self.assertIsNone(talk.pick_choice("بكام سعر الياباني", FILTERS))    # two of them are JP: asked

    def test_the_mini_filter_at_once(self):
        k = knowledge.Knowledge(CATALOG)
        reply = k.answer("يا موس عندك فلتر زيت ميني كوبر؟", now=10.0)
        self.assertIn("فلتر زيت MINI - JP", reply.text)
        self.assertIn("350 جنيه", reply.text)
        reply = k.answer("يا موس فلتر الزيت بوش", now=50.0)
        self.assertIn("420 جنيه", reply.text)


class OneWordIsNotAPartTests(unittest.TestCase):
    """«الزيت» said the hose's price (find_product took the first name with it in) —
    fixed on the server in PR 250, and here on the shop's computer now."""

    def test_asked_not_priced(self):
        k = knowledge.Knowledge(CATALOG)
        reply = k.answer("يا موس الزيت", now=10.0)
        self.assertNotIn("567", reply.text)
        self.assertIsNone(k.lookup("الزيت")[0])
        self.assertEqual(k.lookup("زيت موتور - SHELL")[0].part_number, "OIL-1")      # the whole name still is


class TeacherGuessTests(unittest.TestCase):
    """«أي» → Azure wrote «You know you.» → the robot answered in English."""

    def test_a_few_english_words_for_an_arabic_one_dont_count(self):
        self.assertFalse(teachers.usable("You know you."))
        self.assertTrue(teachers.usable("عندك، فلترز it؟"))
        self.assertTrue(teachers.usable("Do you have an oil filter?"))


class TeachEveryQuestionTests(unittest.TestCase):
    """Vosk was sure, and wrong («سلطة الزيت بوش»): with `teach = yes` every question
    to the robot goes to the teacher while the net is up."""

    def _cfg(self, value):
        with TemporaryDirectory() as tmp:
            ini = Path(tmp) / "brain.ini"
            ini.write_text(f"[server]\napi_base = x\ntoken = y\n[robot]\nteach = {value}\n", encoding="utf-8")
            cfg = config.load(ini)
        return cfg.teach, cfg.teach_all

    def test_the_settings(self):
        self.assertEqual(self._cfg("yes"), (True, True))
        self.assertEqual(self._cfg("unsure"), (True, False))
        self.assertEqual(self._cfg("no"), (False, False))

    def test_sure_and_understood_goes_too(self):
        from robot.tests.test_brain_teach import TeachTests, _Ears
        case = TeachTests("test_sure_and_understood_is_answered_here_as_before")
        case.setUp()
        try:
            case.cfg.teach_all = True
            brain = case._brain(_Ears("يا موس عندك فلتر زيت؟", [0.3, 0.2, 0.97, 0.95, 0.96]))
            case._say(brain)
            self.assertTrue(case._checked())
        finally:
            case.doCleanups()


class _Ears:
    model_name, ready, error = "vosk", True, ""

    def __init__(self, text):
        self.text = text
        self.words, self.confs = [], []

    def timed(self, samples, prompt=""):
        return self.text, 0.2


class BrainWithTheServerTests(unittest.TestCase):

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = config.Config(api_base="x", token="y", home=Path(self.tmp.name))
        self.cfg.ears_use, self.cfg.answer_here, self.cfg.teach = "always", False, False
        self.server = mock.Mock()
        self.server.catalog.return_value = CATALOG
        self.server.speak.return_value = _clip(5, 160)
        self.speaker = mock.Mock()
        self.lines = []
        self.ears = _Ears("")
        self.brain = loop.Brain(self.cfg, ears=self.ears, server=self.server, mic=None,
                                speaker=self.speaker, log=self.lines.append)
        self.brain.refresh()
        for clip in self.brain.knowledge.clip_texts() + self.brain._day_texts():
            self.brain.bank.put(clip, _clip(100, 160))
        self.brain.online = True

    def say(self, text):
        self.ears.text = text
        self.brain.handle(vad.Utterance(samples=np.zeros(8000, np.int16), speech_ms=500,
                                        quietest=40, loudest=2500, cut=False))

    def test_the_net_cut_mid_conversation_keeps_it(self):
        # «يا موس» … the server answered «تقصد أنهي؟», then the next sentence timed out:
        # «[OFFLINE] not addressed to me» — the conversation was the server's.
        self.server.voice.return_value = server.Answer(
            wav=None, reply="عندي أكتر من صنف: فلتر زيت MINI - JP، فلتر زيت - E90 - JP. تقصد أنهي؟",
            transcript="", addressed=True)
        self.say("يا موس عندك فلتر زيت")
        self.server.voice.side_effect = server.ServerDown("Read timed out. (read timeout=20)")
        self.say("فلتر الزيت بوش")
        self.assertFalse(any("not addressed to me" in line for line in self.lines), self.lines)
        self.assertTrue(any(line.startswith("[OFFLINE] 🔊") and "420 جنيه" in line for line in self.lines),
                        self.lines)

    def test_a_long_wait_is_never_silent(self):
        def slow(**_kwargs):
            time.sleep(0.3)
            return server.Answer(wav=None, reply="تمام.", transcript="", addressed=True)
        self.server.voice.side_effect = slow
        with mock.patch.object(loop, "HOLD_ON_S", 0.05):
            self.say("يا موس فيه حاجة للميني")
        self.assertIn(f"[VOICE] 🔊 {loop.HOLD_ON} (the server is taking long)", self.lines)
        self.assertEqual(self.speaker.play.call_count, 1)                  # «ثانية واحدة» from the bank
        self.assertEqual(self.speaker.play_wav.call_count, 1)              # then the answer

    def test_a_longer_wait_says_it_is_still_there_another_sentence_each_time(self):
        # From the shop: one short «ثانية واحدة», then up to 30 s of silence on a slow line.
        def slow(**_kwargs):
            time.sleep(0.5)
            return server.Answer(wav=None, reply="تمام.", transcript="", addressed=True)
        self.server.voice.side_effect = slow
        for words in loop.HOLD_ONS + loop.STILL_HERE:
            self.brain.bank.put(words, _clip(5, 160))
        with mock.patch.object(loop, "HOLD_ON_S", 0.05), mock.patch.object(loop, "STILL_HERE_S", 0.1):
            self.say("يا موس فيه حاجة للميني")
            self.say("يا موس فيه حاجة للميني تاني")
        said = [line.split("🔊 ")[1].split(" (the server")[0] for line in self.lines
                if line.startswith("[VOICE] 🔊") and "taking long" in line]
        firsts = [w for w in said if w in loop.HOLD_ONS]
        self.assertEqual(len(firsts), 2)
        self.assertNotEqual(firsts[0], firsts[1])                          # not the same sentence twice running
        self.assertTrue(any(w in loop.STILL_HERE for w in said), said)     # «لسه معاك…» while it went on
        self.assertLessEqual(len(said), 2 * (1 + loop.STILL_HERE_MOST))

    def _fillers(self):
        return [line for line in self.lines if line.startswith("[VOICE] 🔊") and "taking long" in line]

    def _slow(self, addressed, reply=""):
        def slow(**_kwargs):
            time.sleep(0.4)
            return server.Answer(wav=None, reply=reply, transcript="", addressed=addressed)
        self.server.voice.side_effect = slow

    def test_people_talking_to_each_other_get_no_hold_on(self):
        # 🐛 Every sentence heard goes to the server, which says whose it is. On a slow line the robot
        # said «ثانية واحدة يا فندم…» and up to three «معلش على التأخير…» to people who never called it.
        self._slow(addressed=False)
        with mock.patch.object(loop, "HOLD_ON_S", 0.05), mock.patch.object(loop, "STILL_HERE_S", 0.1):
            self.say("الجو حر النهارده يا عم احمد")
        self.assertEqual(self._fillers(), [])
        self.speaker.play.assert_not_called()
        self.assertTrue(any("not addressed to me" in line for line in self.lines), self.lines)

    def test_a_follow_up_without_the_name_still_gets_its_hold_on(self):
        self.server.voice.return_value = server.Answer(wav=None, reply="تمام.", transcript="", addressed=True)
        self.say("يا موس فيه حاجة للميني")                  # a conversation's on now
        self._slow(addressed=True, reply="تمام.")
        with mock.patch.object(loop, "TALK_HOLD_ON_S", 0.05):
            self.say("وفيه حاجة للبي ام")
        self.assertEqual(len(self._fillers()), 1, self.lines)

    def test_in_a_conversation_without_the_name_the_hold_on_waits_longer(self):
        # From the shop's log: «إذن»، «يعني»، «أنا» — people talking to each other while a conversation
        # was on. «ثانية واحدة يا فندم…» after 2.5 s, then «not addressed to me» at 4 s.
        self.server.voice.return_value = server.Answer(wav=None, reply="تمام.", transcript="", addressed=True)
        self.say("يا موس فيه حاجة للميني")                  # a conversation's on now
        self._slow(addressed=False)
        with mock.patch.object(loop, "HOLD_ON_S", 0.05), mock.patch.object(loop, "STILL_HERE_S", 0.1):
            self.say("يعني")                                # its answer (0.4 s) came before TALK_HOLD_ON_S
            self.assertEqual(self._fillers(), [])
            self.say("يا موس وفيه حاجة للبي ام")             # called by its name: 2.5 s, as before
        self.assertTrue(self._fillers(), self.lines)

    def test_the_server_listening_gets_no_hold_on_for_chatter_either(self):
        self.cfg.ears_use = "offline"                      # the server hears: no words here to go by
        self._slow(addressed=False)
        with mock.patch.object(loop, "HOLD_ON_S", 0.05), mock.patch.object(loop, "STILL_HERE_S", 0.1):
            self.say("")
        self.assertEqual(self._fillers(), [])
        self.brain._talked("تمام.")                        # …and in a conversation it does
        self._slow(addressed=True, reply="تمام.")
        with mock.patch.object(loop, "TALK_HOLD_ON_S", 0.05):
            self.say("")
        self.assertEqual(len(self._fillers()), 1, self.lines)

    def test_the_offline_clips_wait_for_the_first_question_too(self):
        # 🐛 The clips only waited once a conversation was on — after the first answer. The first
        # question itself («يا موس عندك…») still shared the 4G line with them.
        busy = []

        def slow(**_kwargs):
            busy.append(self.brain._line_busy())
            return server.Answer(wav=None, reply="", transcript="", addressed=False)
        self.server.voice.side_effect = slow
        self.assertFalse(self.brain._line_busy())
        self.say("يا موس فيه حاجة للميني")
        self.assertEqual(busy, [True])
        self.assertFalse(self.brain._line_busy())          # not addressed: no conversation, the clips go on

    def test_online_a_near_miss_is_not_kept_as_an_offer_nobody_heard(self):
        # 🐛 Online the server answers a misheard part; this computer worked out «تقصد خرطوم علوي…؟»
        # all the same, kept it as offered, and «تمام» after could be answered with that part's price.
        self.cfg.answer_here = True
        self.server.voice.return_value = server.Answer(wav=None, reply="ملقتش القطعة دي.", transcript="",
                                                       addressed=True)
        self.say("يا موس بكام الخلطوم")
        self.assertEqual(self.brain.knowledge._choices, [])
        self.assertFalse(any(line.startswith("[HERE] 🔊") for line in self.lines), self.lines)
        self.say("تمام")
        self.assertFalse(any("[HERE] 🔊" in line and "خرطوم" in line for line in self.lines), self.lines)

    def test_offline_the_near_miss_is_still_offered(self):
        self.brain.online = False
        self.say("يا موس بكام الخلطوم")
        self.assertTrue(any(line.startswith("[OFFLINE] 🔊 تقصد خرطوم علوي") for line in self.lines), self.lines)
        self.say("أيوه")                                   # …and priced once they say yes
        self.assertTrue(any(line.startswith("[OFFLINE] 🔊") and "567 جنيه" in line for line in self.lines),
                        self.lines)

    def test_the_greeting_at_its_name_is_not_a_question_about_a_part(self):
        self.assertFalse(loop.Brain._asks(loop.AT_YOUR_SERVICE))
        self.assertTrue(loop.Brain._asks("تقصد أنهي؟"))

    def test_a_quick_answer_has_no_hold_on(self):
        self.server.voice.return_value = server.Answer(wav=None, reply="تمام.", transcript="", addressed=True)
        self.say("يا موس فيه حاجة للميني")
        self.assertFalse(any(loop.HOLD_ON in line for line in self.lines))


class UpdatedBrainTests(unittest.TestCase):
    """A newer brain unzipped over the folder takes over by itself on a robot PC (run_windows.bat
    robotpc): «close the brain's window and it comes back» closed the watcher with it."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lines = []
        self.brain = loop.Brain(config.Config(api_base="x", token="y", home=Path(self.tmp.name)),
                                ears=_Ears(""), server=mock.Mock(), mic=None, speaker=mock.Mock(),
                                log=self.lines.append)

    def _disk(self, version, size=1000):
        return mock.patch.object(loop.Brain, "_on_disk", staticmethod(lambda: (version, size)))

    def test_the_folder_as_it_is_now_is_this_brain(self):
        version, size = loop.Brain._on_disk()
        self.assertEqual(version, loop.VERSION)
        self.assertGreater(size, 100_000)
        self.assertFalse(self.brain.updated())

    def test_a_newer_brain_on_disk_restarts_a_watched_robot_once_it_is_all_there(self):
        with mock.patch.object(loop, "watched", return_value=True):
            with self._disk("brain-9.9.9", 1000):
                self.assertFalse(self.brain.updated())      # seen once: maybe still being unzipped
            with self._disk("brain-9.9.9", 2000):
                self.assertFalse(self.brain.updated())      # it grew: it was
            with self._disk("brain-9.9.9", 2000):
                self.assertTrue(self.brain.updated())
        self.assertEqual(sum("[UPDATE]" in line for line in self.lines), 1)

    def test_never_in_the_middle_of_a_conversation(self):
        with mock.patch.object(loop, "watched", return_value=True), self._disk("brain-9.9.9"):
            self.brain.updated()
            self.brain._talked("تمام.")
            self.assertFalse(self.brain.updated())
            self.brain._talking_until = 0.0
            self.brain._asking = 1                          # a question on its way to the server
            self.assertFalse(self.brain.updated())
            self.brain._asking = 0
            self.assertTrue(self.brain.updated())

    def test_nobody_to_start_it_again_it_only_says_so(self):
        with mock.patch.object(loop, "watched", return_value=False), self._disk("brain-9.9.9"):
            self.assertFalse(self.brain.updated())
            self.assertFalse(self.brain.updated())
            self.assertFalse(self.brain.updated())
        said = [line for line in self.lines if "[UPDATE]" in line]
        self.assertEqual(len(said), 1)
        self.assertIn("start it again", said[0])

    def test_restart_stops_the_way_ctrl_c_does(self):
        with mock.patch("_thread.interrupt_main") as interrupt, mock.patch.object(loop.threading, "Timer") as timer:
            self.brain.restart()
        interrupt.assert_called_once()
        self.assertTrue(self.brain._stop.is_set())
        timer.assert_called_once()                          # and for sure 8 s later, if the mic's loop hung

    def test_watched_by_the_environment_or_the_watchers_window(self):
        with mock.patch.dict(loop.os.environ, {loop.WATCHED: "1"}):
            self.assertTrue(loop.watched())
        with mock.patch.dict(loop.os.environ, {loop.WATCHED: ""}):
            self.assertFalse(loop.watched())                # (no Windows console here)
        self.assertIn(f"title {loop.WATCH_TITLE}",
                      (Path(loop.__file__).parent / "run_windows.bat").read_text(encoding="utf-8"))


class TimeoutTests(unittest.TestCase):

    def test_down_is_known_in_seconds(self):
        http = mock.Mock()
        http.headers = {}
        http.post.return_value = mock.Mock(status_code=200, headers={}, json=lambda: {"reply": "", "addressed": False})
        s = server.Server("https://x/api/robot/v1", "t", session=http)
        s.voice(transcript="يا موس")
        self.assertEqual(http.post.call_args.kwargs["timeout"], (server.CONNECT_S, server.VOICE_S))
        s.heartbeat("v")
        self.assertEqual(http.post.call_args.kwargs["timeout"][0], server.CONNECT_S)


AZURE = {"ROBOT_AZURE_SPEECH_KEY": "az-key", "ROBOT_AZURE_SPEECH_REGION": "westeurope"}


class AzureVoiceTests(unittest.TestCase):
    """«voice=3086», «voice=5046»: edge-tts took 3–5 s an answer; Azure's same voice, straight PCM."""

    def setUp(self):
        audio._azure_tts_rest["until"] = 0.0
        self.addCleanup(audio._azure_tts_rest.update, until=0.0)

    def test_azure_first_when_its_key_is_set(self):
        pcm = b"\x01\x00" * 800
        with mock.patch.dict(os.environ, AZURE), \
                mock.patch("requests.post", return_value=mock.Mock(status_code=200, content=pcm)) as post, \
                mock.patch.object(audio, "_synthesize_with") as edge:
            self.assertEqual(audio._voiced_pcm("أهلاً بحضرتك، أقدر أساعدك إزاي؟", "ar", 16000), (pcm, "azure"))
        edge.assert_not_called()
        call = post.call_args
        self.assertIn("westeurope.tts.speech.microsoft.com", call.args[0])
        self.assertEqual(call.kwargs["headers"]["X-Microsoft-OutputFormat"], "raw-16khz-16bit-mono-pcm")
        self.assertIn("ar-EG-ShakirNeural", call.kwargs["data"].decode())
        self.assertTrue(audio._keepable("azure"))

    def test_a_refused_key_rests_and_edge_speaks(self):
        with mock.patch.dict(os.environ, AZURE), \
                mock.patch("requests.post", return_value=mock.Mock(status_code=401, content=b"", text="no")) as post, \
                mock.patch.object(audio, "_synthesize_with", return_value=(None, "")):
            audio._voiced_pcm("أيوه.", "ar", 16000)
            audio._voiced_pcm("أيوه.", "ar", 16000)
        self.assertEqual(post.call_count, 1)                                # not asked again for a while

    def test_no_key_no_azure(self):
        with mock.patch.dict(os.environ, {"ROBOT_AZURE_SPEECH_KEY": "", "ROBOT_AZURE_SPEECH_REGION": ""}), \
                mock.patch("requests.post") as post, \
                mock.patch.object(audio, "_synthesize_with", return_value=(None, "")):
            audio._voiced_pcm("أيوه.", "ar", 16000)
        post.assert_not_called()


class GeminiFirstTests(unittest.TestCase):
    """«بكام سعر الياباني؟» waited 10 s: the general LLM gateway was asked first."""

    def test_gemini_answers_first_and_knows_the_time(self):
        with mock.patch.object(audio, "gemini_generate", return_value="بنفتح الساعة 10.") as gen, \
                mock.patch("inventory.ai_services.call_llm_layer") as llm:
            self.assertEqual(services.ai_reply("بتفتحوا امتى"), "بنفتح الساعة 10.")
        llm.assert_not_called()
        kwargs = gen.call_args.kwargs
        self.assertEqual((kwargs["timeout"], kwargs["budget"]), (services.REPLY_TIMEOUT_S, services.REPLY_BUDGET_S))
        prompt = gen.call_args.args[0][0]["text"]
        self.assertIn("النهارده", prompt)
        self.assertIn("والساعة", prompt)
        self.assertNotIn("Mouss Tec", prompt)


class BrainZipTests(unittest.TestCase):

    def names(self, data):
        return set(zipfile.ZipFile(io.BytesIO(data)).namelist())

    def test_with_its_key_ready_to_run(self):
        data = brain_package.build("https://fixit.mousstec.com/api/robot/v1", "TOKEN-123", "موس")
        names = self.names(data)
        for name in ("brain/__init__.py", "brain/loop.py", "run_windows.bat",
                     "brain/models/wake_features.npz", "brain.ini", "README.md"):
            self.assertIn(name, names)
        self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in names))
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            ini = zf.read("brain.ini").decode("utf-8")
            bat = zf.read("run_windows.bat")
        self.assertIn("api_base = https://fixit.mousstec.com/api/robot/v1", ini)
        self.assertIn("token    = TOKEN-123", ini)
        self.assertIn("name = موس", ini)
        self.assertNotIn("PASTE_DEVICE_TOKEN", ini)
        self.assertIn(b"\r\n", bat)                                         # cmd.exe needs CRLF
        cfg_dir = TemporaryDirectory()
        self.addCleanup(cfg_dir.cleanup)
        path = Path(cfg_dir.name) / "brain.ini"
        path.write_text(ini, encoding="utf-8")
        cfg = config.load(path)
        self.assertEqual((cfg.api_base, cfg.token, cfg.name, cfg.teach_all),
                         ("https://fixit.mousstec.com/api/robot/v1", "TOKEN-123", "موس", True))

    def test_an_update_has_no_key(self):
        names = self.names(brain_package.build("https://x/api/robot/v1"))
        self.assertNotIn("brain.ini", names)
        self.assertIn("brain/loop.py", names)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# The second log of 26/10 (the server on the new code, the shop's PC still brain-0.8.2)
# ---------------------------------------------------------------------------

PUMPS = [{"name": "طلمبة مياه E90 - JP", "model": ""},
         {"name": "طلمبه مياه استيراد n52", "model": "E90 e60 e87 e92"},
         {"name": "طلمبه مياه - E90 - JP", "model": ""}]


class SecondLogTests(unittest.TestCase):

    def test_a_chassis_said_aloud(self):
        # «عربية إي. نينتي.», «إيه 92؟» — as Azure wrote them.
        for said, models in (("عربية إي. نينتي.", ["E90"]), ("إيه 92؟", ["E92"]), ("عربيتي اف تلاتين", ["F30"]),
                             ("اي ستة وأربعين", ["E46"]), ("E 90", ["E90"]),
                             ("طلمبة مية إيه؟ فسيدي؟", []), ("عندك اي 3 حاجات", [])):
            with self.subTest(said):
                self.assertEqual(talk.models_said(said), models)
        self.assertEqual(talk.pick_choice("إيه 92؟", PUMPS), 1)

    def test_just_the_car(self):
        self.assertTrue(talk.only_car("عربية إي. نينتي."))
        self.assertTrue(talk.only_car("ميني كوبر"))
        self.assertFalse(talk.only_car("عندك فلتر زيت E90"))

    def test_thanks_and_wait_as_azure_wrote_them(self):
        self.assertEqual(talk.small_talk("الله ينور عليك. والله.")["kinds"], {"thanks"})
        self.assertEqual(talk.small_talk("هقولك رقمها. ثواني ماشي؟")["kinds"], {"wait"})

    def test_the_name_at_the_end_is_dropped(self):
        device = mock.Mock(wake_name="موس", wake_aliases=[])
        self.assertEqual(teachers._without_name(device, "شكرا ليك يا موسى."), "شكرا ليك")
        self.assertEqual(teachers._without_name(device, "يا موس، عندك فلتر زيت؟"), "عندك فلتر زيت")
        self.assertEqual(talk.small_talk(teachers._without_name(device, "شكرا ليك يا موسى."))["kinds"], {"thanks"})

    def test_a_bare_question_is_asked_back(self):
        k = knowledge.Knowledge(CATALOG)
        reply = k.answer("يا موس عندك", now=10.0)
        self.assertEqual((reply.text, reply.intent), (talk.ASK_PART, "chat"))

    def test_the_car_in_the_name_breaks_the_tie(self):
        k = knowledge.Knowledge(CATALOG)
        k.answer("يا موس عربيتي إي نينتي", now=10.0)
        reply = k.answer("يا موس عندك فلتر زيت؟", now=11.0)
        self.assertNotIn("MINI", reply.text)                         # the E90's two, not the MINI's
        self.assertIn("للـ E90: JP", reply.text)                    # said as a salesman says it


class SlowModelsLastTests(unittest.TestCase):

    def setUp(self):
        audio._forget_model_health()
        self.addCleanup(audio._forget_model_health)
        self.addCleanup(audio._THINKING_REQUIRED.clear)

    def test_a_model_that_must_think_is_tried_last_for_a_reply(self):
        audio._THINKING_REQUIRED.add("slow-model")
        ok = mock.Mock(status_code=200, json=lambda: {"candidates": [{"content": {"parts": [{"text": "تمام"}]}}]})
        with mock.patch.object(audio, "_stt_models", return_value=["slow-model", "fast-model"]), \
                mock.patch.object(audio, "_gemini_key", return_value="k"), \
                mock.patch("requests.post", return_value=ok) as post:
            self.assertEqual(audio.gemini_generate([{"text": "x"}], what="reply", timeout=5, budget=7), "تمام")
        self.assertIn("fast-model", post.call_args_list[0].args[0])


class AiReplyTimeTests(unittest.TestCase):

    def test_no_gateway_after_a_slow_gemini_and_the_robot_has_its_own_name(self):
        from robot import llm
        self.addCleanup(llm.note_gemini, True, 0)       # a slow Gemini rests it a minute (robot/llm.py)
        # 🐛 [FIX]: الساعة المزيّفة كانت لكل البرنامج — اتصال Redis جديد في نص الاختبار بيسحب
        #    منها قيمة وتخلص (StopIteration في الـ CI). دلوقتي القيمتين لـ ai_reply بس.
        real_monotonic, scripted = time.monotonic, iter([0.0, services.REPLY_BUDGET_S])

        def fake_monotonic():
            frame = sys._getframe(1)
            while frame is not None and frame.f_globals.get("__name__", "").startswith("unittest.mock"):
                frame = frame.f_back
            if frame is not None and frame.f_globals.get("__name__") == services.ai_reply.__module__:
                return next(scripted)
            return real_monotonic()

        with mock.patch.object(audio, "gemini_generate", return_value="") as gen, \
                mock.patch("time.monotonic", side_effect=fake_monotonic), \
                mock.patch("inventory.ai_services.call_llm_layer") as llm:
            self.assertEqual(services.ai_reply("مطول", robot="موس"), "")
        llm.assert_not_called()
        prompt = gen.call_args.args[0][0]["text"]
        self.assertTrue(prompt.startswith("أنت «موس»، روبوت مساعد في محل"), prompt[:60])
