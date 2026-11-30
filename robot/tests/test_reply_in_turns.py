"""ردود الدردشة/الورشة الطويلة بتتقال جملتين جملتين وبعدها «أكمّلك؟» (robot/workshop.in_turns):
Gemini بيتجاهل طول الرد اللي في الـ prompt، ورد ~20 ثانية على خط 4G كان بيوصل بعد 18–25 ثانية."""

from types import SimpleNamespace

from django.core.cache import cache
from django.test import SimpleTestCase

from robot import workshop

LONG = ("أول حاجة افصل البطارية. بعد كده فك الكونسول بالعتلة. طلّع الكنترولر ونشّفه بسبراي "
        "إلكترونيات. سيبه ينشف ساعتين. وبعدين ركّبه تاني وجرّب.")


class InTurnsTests(SimpleTestCase):
    def setUp(self):
        self.device = SimpleNamespace(pk=987654)
        workshop.forget_more(self.device)
        self.addCleanup(workshop.forget_more, self.device)

    def test_two_sentences_then_asks_and_goes_on(self):
        first = workshop.in_turns(LONG, self.device)
        self.assertEqual(first, "أول حاجة افصل البطارية. بعد كده فك الكونسول بالعتلة. أكمّلك؟")
        self.assertEqual(workshop.go_on("عندك طرمبة؟", self.device), "")         # not «كمّل»
        second = workshop.go_on("أيوه كمّل", self.device)
        self.assertEqual(second, "طلّع الكنترولر ونشّفه بسبراي إلكترونيات. سيبه ينشف ساعتين. أكمّلك؟")
        self.assertEqual(workshop.go_on("اه", self.device), "وبعدين ركّبه تاني وجرّب.")
        self.assertEqual(workshop.go_on("كمل", self.device), "")                  # nothing left

    def test_short_answers_and_a_question_back_stay_as_they_are(self):
        self.assertEqual(workshop.in_turns("تمام. محتاج إيه؟", self.device), "تمام. محتاج إيه؟")
        said = workshop.in_turns("افصل البطارية. فك الكونسول. نشّفه. أكمّلك؟", self.device)
        self.assertEqual(said, "افصل البطارية. فك الكونسول. أكمّلك؟")
        self.assertEqual(cache.get(workshop._more_key(self.device)), "نشّفه.")    # its own «أكمّلك؟» once

    def test_a_new_question_drops_the_rest(self):
        workshop.in_turns(LONG, self.device)
        workshop.forget_more(self.device)
        self.assertEqual(workshop.go_on("كمل", self.device), "")
