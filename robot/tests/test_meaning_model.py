"""🧠 «موديل المعنى» (robot/brain/meaningmodel.py): بيفهم بالشَبَه في الصوت مش بالحروف، وبيجاوب بس لما يبقى
واثق — والأرقام بالجملة نفسها بس."""

import unittest

from robot.brain.meaningmodel import MeaningModel, sounded

PART = {"intent": "part", "command": "عندك تابلوه E60؟", "fields": {}}
YES = {"intent": "yes", "command": "سجله", "fields": {}}


class MeaningModelTests(unittest.TestCase):

    def test_the_ears_spellings_sound_alike(self):
        self.assertEqual(sounded("تضلوا"), sounded("تظلوا"))
        self.assertEqual(sounded("صقلوا"), sounded("سكلوا"))

    def test_heard_differently_understood_the_same(self):
        model = MeaningModel([("", "عندك تابلوه اي ستين", PART), ("", "عندكو طابلوه اي ستين", PART)])
        label, _score = model.predict("", "عندك تبلوه اي ستين")
        self.assertEqual(label["command"], "عندك تابلوه E60؟")

    def test_not_sure_is_left_to_gemini(self):
        model = MeaningModel([("", "عندك تابلوه اي ستين", PART)])
        self.assertIsNone(model.predict("", "عايز اعرف مواعيد الفرع"))
        other = {"intent": "part", "command": "عندك تابلوه F30؟", "fields": {}}
        model = MeaningModel([("", "عندك تابلوه اي ستين", PART), ("", "عندك تابلوه اف تلاتين", other)])
        self.assertIsNone(model.predict("", "عندك تابلوه"))               # two meanings close: not sure

    def test_a_steps_answer_inside_its_step_only(self):
        model = MeaningModel([("more", "صقلوا", YES), ("more", "سقلوا", YES)])
        self.assertEqual(model.predict("more", "صقلو")[0]["command"], "سجله")
        self.assertIsNone(model.predict("", "صقلو"))

    def test_figures_only_from_the_very_sentence(self):
        five = {"intent": "answer", "command": "5000", "fields": {}}
        model = MeaningModel([("new_price", "خمس تلاف", five), ("new_price", "خمس تلاف", five)])
        self.assertEqual(model.predict("new_price", "خمس تلاف")[0]["command"], "5000")
        self.assertIsNone(model.predict("new_price", "خمس سنوات"))
