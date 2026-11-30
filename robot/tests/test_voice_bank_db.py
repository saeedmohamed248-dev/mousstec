"""«🔊 بنك صوت Gemini» (robot/voices.py): Gemini's Egyptian voice kept for good — said again in it,
Shakir (Azure) only for what Gemini never said, and that said again by Gemini later; and
«📦 الروبوت المتعلّم» (robot/knowledge_pack.py): what one robot learned, taken in by a new one,
the shop's own (numbers) left behind. The voices are stubbed."""

from unittest import mock

from django.core.cache import cache

from inventory.models import Branch
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import audio, knowledge_pack, voices
from robot.models import RobotDevice, RobotHeardFix, RobotUnderstanding, RobotVoice

GEMINI, SHAKIR = b"\x01\x00" * 800, b"\x02\x00" * 800


class VoiceBankTests(ERPTenantTestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def say(self, text, gemini_up=True):
        used = []
        with mock.patch.object(audio, "_gemini_tts_ready", return_value=gemini_up), \
                mock.patch.object(audio, "_gemini_pcm", return_value=GEMINI if gemini_up else None) as gem, \
                mock.patch.object(audio, "_azure_pcm", return_value=SHAKIR) as azure:
            wav = audio.synthesize_wav(text, providers=used)
        return wav, used, gem.call_count, azure.call_count

    def test_what_gemini_said_is_its_voice_again_even_when_its_busy(self):
        self.say("أهلاً بحضرتك، أقدر أساعدك إزاي؟")
        self.assertEqual(RobotVoice.objects.count(), 1)
        cache.clear()                                         # the 3 days' cache gone: the bank stays
        wav, used, gem, azure = self.say("أهلاً بحضرتك، أقدر أساعدك إزاي؟", gemini_up=False)
        self.assertEqual((gem, azure), (0, 0))
        self.assertIn(GEMINI, wav)
        self.assertEqual(RobotVoice.objects.get().uses, 1)

    def test_shakir_says_only_whats_new_and_gemini_says_it_again_later(self):
        self.say("تمام يا فندم.")
        cache.clear()
        wav, used, _gem, azure = self.say("تمام يا فندم. الفلتر موجود عندي.", gemini_up=False)
        self.assertEqual(azure, 1)                            # only the new sentence
        self.assertIn(GEMINI, wav)
        self.assertIn(SHAKIR, wav)
        with mock.patch.object(audio, "_gemini_tts_ready", return_value=True), \
                mock.patch.object(audio, "_gemini_pcm", return_value=GEMINI):
            self.assertEqual(voices.revoice_pending(), 1)
        cache.clear()
        wav, _used, gem, azure = self.say("الفلتر موجود عندي.", gemini_up=False)
        self.assertEqual((gem, azure), (0, 0))               # Shakir never says it twice
        self.assertIn(GEMINI, wav)

    def test_a_busy_gemini_leaves_the_sentence_to_be_redone_next_turn(self):
        self.say("جملة جديدة خالص", gemini_up=False)
        with mock.patch.object(audio, "_gemini_tts_ready", return_value=True), \
                mock.patch.object(audio, "_gemini_pcm", return_value=None):
            self.assertEqual(voices.revoice_pending(), 0)
        self.assertEqual(len(cache.get(voices.REDO_KEY)), 1)

    def test_a_new_robot_takes_what_the_first_learned_but_not_the_shops_own(self):
        branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        device = RobotDevice(name="موس", device_uid="esp-pack", branch=branch)
        device.issue_token()
        device.save()
        voices.keep("أهلاً بحضرتك", 16000, GEMINI)
        voices.keep("رقمك 01012345678 صح؟", 16000, GEMINI)
        RobotHeardFix.objects.create(heard="فلترا الزي", means="فلتر زيت", seen=3)
        for heard, command in (("عندك فلتر زيت", "عندك فلتر زيت؟"), ("حصل 500 من احمد", "حصل 500 جنيه من احمد")):
            RobotUnderstanding.objects.create(device=device, heard=heard, intent="part", command=command,
                                              confidence=0.95, source="gemini")
        pack = knowledge_pack.export()
        RobotVoice.objects.all().delete()
        RobotHeardFix.objects.all().delete()
        RobotUnderstanding.objects.all().delete()
        got = knowledge_pack.load(pack, device)
        self.assertEqual(got, {"voices": 1, "fixes": 1, "meanings": 1})
        self.assertEqual(list(RobotVoice.objects.values_list("text", flat=True)), ["أهلاً بحضرتك"])
        self.assertEqual(RobotUnderstanding.objects.filter(heard="عندك فلتر زيت").count(), 2)
        self.assertEqual(knowledge_pack.load(pack, device), {"voices": 0, "fixes": 0, "meanings": 0})
