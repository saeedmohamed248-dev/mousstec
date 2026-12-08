"""«🧠 مخ الفهم» (robot/understand.py): each sentence understood first — from every hearing of it,
what was just said and the step waited on — as a sentence the rules read for sure; the rules
still do it all. Every meaning is kept and teaches the shop's robot: understood the same way
twice, it's understood from then on without Gemini, offline too.

The sentences are the shop's own, from its logs (brain-0.9.9 and brain-0.9.10). Gemini is
stubbed with the meaning it gives."""

import json
import time
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from inventory.models import Branch, Inventory, Product
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch, make_employee, make_inventory, make_product
from robot import services, understand, views, wizard
from robot.brain import talk
from robot.models import RobotDevice, RobotUnderstanding


def means(intent, command, *, meant="", needs_context=False, confidence=0.9, fields=None):
    return json.dumps({"meant": meant or command, "intent": intent, "command": command, "fields": fields or {},
                       "needs_context": needs_context, "confidence": confidence}, ensure_ascii=False)


@override_settings(GEMINI_API_KEY="test-key")
class UnderstandingTests(ERPTenantTestCase):

    def setUp(self):
        understand._MODEL["model"] = None
        from hr.models import Employee

        cache.clear()
        self.addCleanup(cache.clear)
        self.branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-understand", branch=self.branch)
        self.device.issue_token()
        self.device.save()
        self.oil = make_product(name="فلتر زيت", part_number="11427953125", retail_price="450", car_model="")
        make_inventory(self.oil, self.branch, quantity=5)
        user, _profile = make_employee(username="boss", role="manager", branch=self.branch, first_name="سعيد")
        self.manager, _ = Employee.objects.get_or_create(user=user)
        for name in ("shelf_location", "ai_reply"):
            patcher = mock.patch.object(services, name, return_value="")
            patcher.start()
            self.addCleanup(patcher.stop)
        self.asked = []

    def say(self, text, meaning=None, employee="manager"):
        """One sentence to the robot (the button held), Gemini giving `meaning` (JSON) for it."""
        def gemini(parts, **kwargs):
            self.asked.append({"prompt": parts[0]["text"], "context": json.loads(parts[1]["text"]), **kwargs})
            return meaning or ""
        request = SimpleNamespace(data={"transcript": text, "ptt": "1"},
                                  robot_employee=self.manager if employee == "manager" else employee)
        with mock.patch("robot.audio.gemini_generate", side_effect=gemini):
            body, _listen = views._voice_turn(request, self.device, None, {"t0": time.monotonic()})
        return body

    # --- the car, from brain-0.9.10's log -------------------------------------

    def test_half_heard_car_is_understood_and_answers_the_part_asked(self):
        body = self.say("عندك فلتر زيت ايه فسيتي", means("part", "عندك فلتر زيت F30؟"))
        self.assertIn("فلتر زيت", body["reply"])
        self.assertEqual(body["understood"]["command"], "عندك فلتر زيت F30؟")
        self.assertIn("«عندك فلتر زيت F30؟» (part · gemini", body["meant"])     # the robot's log
        # «الساتي» (Azure: «The facility متوريني twenty؟») — «إف سيتي موتور إن توينتي».
        body = self.say("الساتي", means("car", "عربيتي F30 موتور N20"))
        self.assertIn("فلتر زيت", body["reply"])                        # the filter asked for, for it
        self.assertNotIn("Could", body["reply"])
        context = self.asked[-1]["context"]
        self.assertEqual(context["hearings"], ["الساتي"])
        self.assertIn("فلتر زيت", context["robot_said"])                # what was going on, sent along
        self.assertTrue(self.asked[-1]["json_out"])

    # --- a new part into the stock, from brain-0.9.10's log --------------------

    def test_a_new_part_with_the_steps_understood(self):
        body = self.say("تعرف تضيفلي في مخزون منتج جديد", means("stock", "ضيف منتج جديد للمخزون"))
        self.assertEqual(body["reply"], "تمام، صنف جديد. اسمه إيه؟")
        body = self.say("طقم فانوس اف فورتي فايف", means("answer", "طقم فانوس F45", needs_context=True))
        self.assertIn("صنف جديد اسمه طقم فانوس F45", body["reply"])
        waiting = self.asked[-1]["context"]["waiting_for"]
        self.assertEqual((waiting["kind"], waiting["step"]), ("stock", "item"))
        body = self.say("مش عارف رقمها", means("answer", "مفيش", needs_context=True))
        self.assertEqual(body["reply"], "سعر البيع كام؟")
        body = self.say("خليه بتمنمية وخمسين", means("answer", "850", needs_context=True))
        self.assertIn("اشتريت الحتة بكام", body["reply"])
        body = self.say("بستمية", means("answer", "600", needs_context=True))
        self.assertEqual(body["reply"], "جديد ولا استيراد؟")             # (F45 is in the name: the car is known)
        body = self.say("جديد")
        self.assertIn("هتضيف كام حتة", body["reply"])
        self.say("اتنين", means("answer", "2", needs_context=True))
        body = self.say("ايوه سجله", means("yes", "أيوه", needs_context=True))
        self.assertEqual(body["action"], "wizard_more", body["reply"])
        self.say("لا كده تمام", means("no", "لا", needs_context=True))
        self.asked.clear()
        body = self.say("هنا")                                          # «أنهي فرع؟»: the rules' own words
        self.assertEqual(self.asked, [])
        self.assertEqual(body["action"], "entry_done", body["reply"])
        made = Product.objects.get(name="طقم فانوس F45")
        self.assertEqual(Inventory.objects.get(product=made, branch=self.branch).quantity, 2)

    def test_thanks_whatever_the_teacher_guessed(self):
        self.say("ضيف طقم فانوس للمخزون", means("stock", "ضيف طقم فانوس للمخزون"))
        body = self.say("شكرا ليك obama", means("thanks", "شكرا"))
        self.assertEqual(body["action"], "wizard_cancelled", body["reply"])
        self.assertIsNone(wizard._get(self.device))

    def test_not_understood_is_asked_again_and_the_step_waits(self):
        self.say("ضيف طقم فانوس للمخزون", means("stock", "ضيف طقم فانوس للمخزون"))
        body = self.say("كيف صمت", means("unclear", "", confidence=0.1))
        self.assertEqual(body["reply"], talk.HEARD_BADLY)
        self.assertEqual(wizard._get(self.device)["step"], "new_ok")   # never a part called «كيف صمت»

    # --- what it never sees, and what stays the rules' -------------------------

    def test_a_pin_never_goes_to_gemini(self):
        from robot.brain import pins
        from robot.models import RobotStaffPin
        RobotStaffPin.objects.create(employee=self.manager, pin_hash=pins.hash_pin("2468", iterations=1000))
        self.say("اعمل فاتورة مبيعات", means("sale", "اعمل فاتورة مبيعات"), employee=None)
        self.asked.clear()
        self.say("اتنين اربعة ستة تمانية", means("answer", "2468"), employee=None)
        self.assertEqual(self.asked, [])
        self.assertFalse(RobotUnderstanding.objects.filter(heard__contains="اتنين").exists())

    def test_without_a_key_or_an_answer_the_rules_alone(self):
        with override_settings(GEMINI_API_KEY=""):
            body = self.say("عندك فلتر زيت", means("part", "عندك طرمبة"))
        self.assertEqual(self.asked, [])
        self.assertIn("فلتر زيت", body["reply"])
        body = self.say("عندك فلتر زيت", "not json")
        self.assertIn("فلتر زيت", body["reply"])
        self.assertNotIn("understood", body)
        self.assertTrue(body["meant"].startswith("— no AI answered in"))   # the robot's log says so

    def test_flash_lite_first_and_room_for_it(self):
        # brain-0.9.12's log: 2 s a model was under what it took — most sentences timed out.
        self.say("عندك فلتر زيت ايه فسيتي", means("part", "عندك فلتر زيت F30؟"))
        self.assertEqual(self.asked[-1]["prefer"], understand.MODEL)
        self.assertGreaterEqual(self.asked[-1]["timeout"], 3.0)
        # …and the robot's log says where the time went (the teacher, the understanding).
        self.assertTrue(views._timing_line({"t0": 0.0, "hear": 0.1, "think": 1.0, "teach_ms": 5, "und_ms": 800}, [])
                        .endswith("teach=5;und=800"))

    def test_understood_while_a_mobile_number_is_awaited(self):
        # brain-0.9.12's log: a part out («قولي رقم موبايلك») and every sentence after it went
        # un-understood — «بقولك فلتر زيت مش حساس زيت» was offered MINI filters for an E90.
        from robot import memory
        memory.remember(self.device, restock_for=self.oil.pk)
        self.say("بقولك فلتر زيت مش حساس زيت", means("part", "عندك فلتر زيت؟"))
        self.assertEqual(len(self.asked), 1)
        self.asked.clear()
        memory.remember(self.device, restock_for=self.oil.pk)          # (asked again: the part's out)
        body = self.say("صفر واحد صفر واحد اتنين تلاتة اربعة خمسة ستة سبعة تمانية", means("answer", "x"))
        self.assertEqual(self.asked, [])                                # the number: the rules' own
        self.assertEqual(body.get("action"), "restock_saved", body["reply"])

    def test_the_plain_words_need_no_asking(self):
        self.say("ضيف فلتر زيت للمخزون", means("stock", "ضيف فلتر زيت للمخزون"))
        self.asked.clear()
        self.say("3", means("answer", "3"))
        self.assertEqual(self.asked, [])
        wizard._end(self.device)
        self.say("ضيف منتج جديد اسمه طقم فانوس للمخزون", means("stock", "ضيف منتج جديد اسمه طقم فانوس للمخزون"))
        self.say("مفيش")
        self.asked.clear()
        body = self.say("1500")                                         # a price to «سعر البيع كام؟»
        self.assertEqual(self.asked, [])
        self.assertIn("اشتريت الحتة بكام", body["reply"])

    def test_a_figure_put_right_before_its_kept(self):
        # brain-0.9.12's log: «سعر البيع 1000، والشرا 6000 … أسجله؟» — «سعر البيع خطأ، سعر البيع
        # 15,000» was looked up as a part. And the dearer cost was read back as if fine.
        self.say("ضيف منتج جديد اسمه طقم فوانيس للمخزون", means("stock", "ضيف منتج جديد اسمه طقم فوانيس للمخزون"))
        for said in ("مفيش", "1000", "6000", "مفيش", "جديد", "2"):
            body = self.say(said)
        self.assertIn("خلي بالك: الشرا أغلى من البيع", body["reply"])
        body = self.say("سعر البيع خطأ، سعر البيع 15,000", means("answer", "سعر البيع 15000", needs_context=True))
        self.assertIn("سعر البيع 15", body["reply"])
        self.assertNotIn("خلي بالك", body["reply"])
        self.assertEqual(wizard._get(self.device)["pending"]["retail"], "15000.00")
        body = self.say("العدد تلاتة", means("answer", "العدد 3", needs_context=True))
        self.assertIn("3 حتت", body["reply"])
        self.assertEqual(body["action"], "wizard_confirm")

    # --- what it learns --------------------------------------------------------

    # --- 📝 the new part's form, filled by what's said --------------------------------

    def test_a_new_part_said_all_at_once_goes_straight_to_its_reading(self):
        body = self.say("عايز أضيف منتج جديد", means("stock", "ضيف منتج جديد للمخزون"))
        self.assertEqual(body["reply"], "تمام، صنف جديد. اسمه إيه؟")
        body = self.say("تابلوه اي ستين البيع خمس تلاف والشرا الف وخمسمية مفيش رقم وحتتين",
                        means("answer", "تابلوه E60", needs_context=True,
                              fields={"name": "تابلوه E60", "part_number": "", "retail": 5000, "cost": 1500,
                                      "condition": "new", "quantity": 2}))
        self.assertEqual(body["action"], "wizard_confirm", body["reply"])
        self.assertIn("صنف جديد: تابلوه E60، سعر البيع", body["reply"])
        self.assertIn("2 حتت", body["reply"])
        self.assertEqual(self.asked[-1]["context"]["waiting_for"]["form"]["name"], "")

    def test_the_form_asks_only_whats_missing_and_takes_a_late_correction(self):
        self.say("عايز أضيف منتج جديد", means("stock", "ضيف منتج جديد للمخزون"))
        body = self.say("تابلوه اي ستين سعره خمس تلاف", means("answer", "تابلوه E60", needs_context=True,
                                                             fields={"name": "تابلوه E60", "retail": 5000}))
        self.assertIn("رقم القطعة إيه؟", body["reply"])
        self.say("مفيش")
        body = self.say("مش عارف")                                       # the cost
        self.assertEqual(body["reply"], "جديد ولا استيراد؟")
        body = self.say("جديد")
        self.assertEqual(body["reply"], "وهتضيف كام حتة؟")
        self.say("1")
        body = self.say("عدل الاسم خليه تابلوه اي ستين اسود", means("answer", "الاسم تابلوه E60 اسود",
                                                                    needs_context=True,
                                                                    fields={"name": "تابلوه E60 اسود"}))
        self.assertEqual(body["action"], "wizard_confirm", body["reply"])
        self.assertIn("تابلوه E60 اسود، سعر البيع", body["reply"])
        self.assertEqual(self.asked[-1]["context"]["waiting_for"]["form"]["retail"], "5000.00")

    def test_learned_twice_is_understood_without_gemini_and_offline(self):
        for _ in range(understand.LEARN_SEEN):
            self.say("عندي فلتر الزيت بتاع الاف تلاتين", means("part", "عندك فلتر زيت F30؟"))
        self.asked.clear()
        # 🎓 «أي حاجة اتعلمها منحتاجش جوجل فيها تاني»: understood twice the same way — Gemini isn't asked.
        body = self.say("عندي فلتر الزيت بتاع الاف تلاتين", means("part", "عندك فلتر زيت E90؟"))
        self.assertEqual(self.asked, [])
        self.assertEqual(body["understood"]["by"], "learned")
        self.assertEqual(body["understood"]["command"], "عندك فلتر زيت F30؟")
        self.assertIn("(part · learned)", body["meant"])
        self.assertIn({"heard": "عندي فلتر الزيت بتاع الاف تلاتين", "means": "عندك فلتر زيت F30؟"},
                      understand.lessons())
        catalog = services.offline_catalog(self.branch)
        self.assertIn({"heard": "عندي فلتر الزيت بتاع الاف تلاتين", "means": "عندك فلتر زيت F30؟"},
                      catalog["heard_sentences"])
        self.assertEqual(understand.summary()["at_once"], 1)

    def test_our_model_understands_a_sentence_heard_differently_without_gemini(self):
        """🧠 «تابلوه» as the ears wrote it each time — understood by its sound, not its letters."""
        self.say("عندك تابلوه اي ستين", means("part", "عندك تابلوه E60؟"))
        self.say("عندكو طابلوه اي ستين", means("part", "عندك تابلوه E60؟"))
        understand._MODEL["model"] = None                                # (rebuilt every 10 minutes)
        self.asked.clear()
        body = self.say("عندك تبلوه اي ستين", means("part", "WRONG"))
        self.assertEqual(self.asked, [])
        self.assertEqual(body["understood"]["by"], "model")
        self.assertEqual(body["understood"]["command"], "عندك تابلوه E60؟")
        self.assertEqual(understand.summary()["own_pct"], 33)

    def test_the_nightly_training_file(self):
        import tempfile
        from pathlib import Path

        self.say("عندك فلتر زيت اف تلاتين", means("part", "عندك فلتر زيت F30؟", confidence=0.95))
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(understand.write_training_file(Path(folder) / "shop"), 1)
            (line,) = (Path(folder) / "shop" / "understanding.jsonl").read_text(encoding="utf-8").splitlines()
            tools = json.loads((Path(folder) / "shop" / "agent_tools.json").read_text(encoding="utf-8"))
        answer = json.loads(json.loads(line)["messages"][2]["content"])
        self.assertEqual((answer["command"], answer["fields"]), ("عندك فلتر زيت F30؟", {}))
        names = {t["function"]["name"] for t in tools}                   # 🎓 the tools' shape, for agent.jsonl
        self.assertTrue({"find_parts", "report", "draft_sale", "media", "answer_waiting"} <= names)

    def test_a_search_is_learned_without_googles_answer(self):
        searched = [{"name": "find_parts", "args": {"query": "فلتر"}, "result": "{}"},
                    {"name": "web_search", "args": {"query": "مواعيد الصلاة القاهرة"}, "result": "{\"answer\": \"المغرب ٤:٥٨\"}"},
                    {"name": "media", "args": {"action": "play"}, "result": "{}"}]
        understand.keep_agent_turn(self.device, "المغرب إمتى", [], searched, "المغرب الساعة ٤:٥٨")
        row = RobotUnderstanding.objects.get(step=understand.AGENT_TURN_STEP)
        self.assertEqual([t["name"] for t in row.fields["tools"]], ["find_parts", "web_search"])
        self.assertEqual((row.fields["tools"][1]["result"], row.fields["reply"], row.command), ("", "", ""))
        self.assertNotIn("٤:٥٨", json.dumps(row.fields, ensure_ascii=False))
        (lesson,) = list(understand.agent_rows())
        last = lesson["messages"][-1]
        self.assertEqual(last["tool_calls"][0]["function"]["name"], "web_search")      # ends at the search
        self.assertIn("مواعيد الصلاة", last["tool_calls"][0]["function"]["arguments"])
        # kept whole before the middle way: Google's answer taken out at night
        RobotUnderstanding.objects.create(device=self.device, step=understand.AGENT_TURN_STEP, heard="الدولار بكام",
                                          intent="agent", source="gemini", command="٥٠ جنيه",
                                          fields={"said": "الدولار بكام", "reply": "٥٠ جنيه", "history": [],
                                                  "tools": [{"name": "web_search", "args": {"query": "سعر الدولار"},
                                                             "result": "{\"answer\": \"٥٠ جنيه\"}"}]})
        self.assertEqual(understand.strip_searched(), 1)
        self.assertEqual(understand.strip_searched(), 0)
        old = RobotUnderstanding.objects.get(heard="الدولار بكام")
        self.assertNotIn("٥٠", json.dumps(old.fields, ensure_ascii=False) + old.command)
        understand.keep_agent_turn(self.device, "عندك فلتر زيت", [], [{"name": "find_parts", "args": {}, "result": "{}"}],
                                   "أيوه")                                         # no search: as it was
        self.assertEqual(RobotUnderstanding.objects.get(heard="عندك فلتر زيت").fields["reply"], "أيوه")

    def test_an_answer_from_google_isnt_kept_as_a_later_lessons_history(self):
        searched = [{"name": "web_search", "args": {"query": "سعر الدولار"}, "result": "{}"}]
        understand.keep_agent_turn(self.device, "الدولار بكام", [], searched, "الدولار النهارده بـ ٥٠ جنيه")
        understand.keep_agent_turn(self.device, "عندك فلتر زيت",
                                   [["الدولار بكام", "الدولار النهارده بـ ٥٠ جنيه"], ["ازيك", "الحمد لله"]],
                                   [{"name": "find_parts", "args": {}, "result": "{}"}], "أيوه")
        row = RobotUnderstanding.objects.get(heard="عندك فلتر زيت")
        self.assertEqual(row.fields["history"], [["ازيك", "الحمد لله"]])

    def test_a_steps_answer_is_learned_for_that_step_only(self):
        for _ in range(understand.LEARN_SEEN):
            understand._keep(self.device, understand.Meaning("answer", "1", needs_context=True, fields={"quantity": 1}),
                             "حتى واحده", "", {"step": "stock_qty"})
        learned = understand.learned_meanings()
        key = understand._key("stock_qty", "حتى واحده")
        self.assertEqual((learned[key]["command"], learned[key]["fields"]), ("1", {"quantity": 1}))
        self.assertNotIn(understand._key("", "حتى واحده"), learned)
        self.assertEqual(understand.lessons(), [])                      # never offline: a step's answer

    def test_never_learned_what_needs_what_came_before_or_money(self):
        for _ in range(3):
            understand._keep(self.device, understand.Meaning("answer", "F20", needs_context=True), "توينتي يا باشا",
                             "", {})
            understand._keep(self.device, understand.Meaning("stock", "ضيف 3 بوجيه للمخزون"), "زود تلاتة بوجيه",
                             "", {})
        learned = understand.learned_meanings()
        self.assertNotIn("|توينتي يا باشا", learned)
        self.assertIn("|زود تلاته بوجيه", learned)                      # online, at once
        # 📦 offline too now: the desk reads it back and waits for «أيوه», the server reviews it on sync
        self.assertEqual(understand.lessons(), [{"heard": "زود تلاته بوجيه", "means": "ضيف 3 بوجيه للمخزون"}])

    def test_the_page_shows_how_much_it_understands_alone_and_forgets_on_request(self):
        for _ in range(understand.LEARN_SEEN):
            self.say("عندي فلتر الزيت بتاع الاف تلاتين", means("part", "عندك فلتر زيت F30؟"))
        self.say("عندي فلتر الزيت بتاع الاف تلاتين")                       # learned: no Gemini
        summary = understand.summary()
        self.assertEqual(summary["own_pct"], 33)                             # 1 of 3 this week
        self.assertEqual(summary["days"][-1]["learned"], 1)
        (row,) = summary["recent"]
        self.assertEqual((row["heard"], row["command"]), ("عندي فلتر الزيت بتاع الاف تلاتين", "عندك فلتر زيت F30؟"))
        self.assertEqual(understand.forget(row["key"]), understand.LEARN_SEEN + 1)   # (and the time it was used)
        self.assertEqual(understand.learned_meanings(), {})
        self.asked.clear()
        self.say("عندي فلتر الزيت بتاع الاف تلاتين", means("part", "عندك فلتر زيت F30؟"))
        self.assertEqual(len(self.asked), 1)                                 # asked afresh

    def test_two_meanings_for_the_same_words_teach_nothing(self):
        understand._keep(self.device, understand.Meaning("part", "عندك طرمبة بنزين؟"), "عندك طرمبه", "", {})
        understand._keep(self.device, understand.Meaning("part", "عندك طرمبة مية؟"), "عندك طرمبه", "", {})
        understand._keep(self.device, understand.Meaning("part", "عندك طرمبة مية؟"), "عندك طرمبه", "", {})
        self.assertNotIn("|عندك طرمبه", understand.learned_meanings())

    def test_the_dataset_has_every_meaning(self):
        import io
        import zipfile

        from robot import teachers
        self.say("عندك فلتر زيت ايه فسيتي", means("part", "عندك فلتر زيت F30؟"))
        data = b"".join(teachers.training_zip())
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            lines = zf.read("understanding.jsonl").decode().splitlines()
        row = json.loads(lines[0])
        self.assertEqual((row["heard"], row["intent"], row["command"]),
                         ("عندك فلتر زيت ايه فسيتي", "part", "عندك فلتر زيت F30؟"))


@override_settings(GEMINI_API_KEY="test-key")
class HeardAndUnderstoodAtOnceTests(ERPTenantTestCase):
    """🐛 «مش بيسمع كويس ومش بيرد كويس»: Gemini was asked twice in a row (hear 2.5 s, then understand
    2.5 s) and the robot answered people talking among themselves in the shop."""

    def setUp(self):
        import os
        from robot.brain import wavs
        import numpy as np

        cache.clear()
        self.addCleanup(cache.clear)
        self.branch = Branch.objects.order_by("id").first() or make_branch(name="المعادي")
        self.device = RobotDevice(name="موس", device_uid="esp-hear-mean", branch=self.branch)
        self.device.issue_token()
        self.device.save()
        lamp = make_product(name="طقم فانوس امامي f30 زينون", part_number="63117000000", retail_price="14999",
                            car_model="F30")
        make_inventory(lamp, self.branch, quantity=1)
        for name in ("shelf_location", "ai_reply"):
            patcher = mock.patch.object(services, name, return_value="")
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"ROBOT_TEACHERS": "gemini,azure", "ROBOT_AZURE_SPEECH_KEY": "k",
                                           "ROBOT_AZURE_SPEECH_REGION": "r"})
        env.start()
        self.addCleanup(env.stop)
        self.wav = wavs.ulaw_wav(np.full(16000 * 2, 800, dtype=np.int16))
        self.calls = []

    def say(self, words, answer, *, talking=False):
        def gemini(parts, **kwargs):
            self.calls.append(parts)
            return answer
        data = {"transcript": words, "check": "1", "confidence": "0.4", **({"talking": "1"} if talking else {})}
        with mock.patch("robot.audio.gemini_generate", side_effect=gemini), \
                mock.patch("requests.post") as azure:
            body, _ = views._voice_turn(SimpleNamespace(data=data), self.device, self.wav, {"t0": time.monotonic()})
        azure.assert_not_called()
        return body

    def test_heard_and_understood_in_one_call(self):
        answer = json.dumps({"heard": "بسأل على طقم فوانيس زنون امامي F30", "meant": "عندك طقم فانوس امامي f30 زينون؟",
                             "intent": "part", "command": "عندك طقم فانوس امامي f30 زينون؟", "confidence": 0.9},
                            ensure_ascii=False)
        body = self.say("يا موس أمامي", answer)
        self.assertEqual(len(self.calls), 1)                              # one trip to Gemini, not two
        self.assertIn("inline_data", self.calls[0][2])                    # with the recording
        self.assertEqual((body["heard_by"], body["taught"]), ("gemini", "بسأل على طقم فوانيس زنون امامي F30"))
        self.assertIn("14999", body["reply"])

    def test_the_shop_talking_among_itself_is_let_be(self):
        chatter = json.dumps({"heard": "شلت أنطوان من الشغلانة فيها فلتين 300 وألف", "meant": "", "intent": "chatter",
                              "command": "", "confidence": 0.8}, ensure_ascii=False)
        body = self.say("فيها شلت", chatter, talking=True)
        self.assertEqual((body["addressed"], body["reply"], body["reason"]), (False, "", "chatter"))
        unclear = json.dumps({"heard": "هي", "meant": "هي", "intent": "unclear", "command": "", "confidence": 0.2},
                             ensure_ascii=False)
        self.assertEqual(self.say("يا موس هي", unclear)["reply"], talk.HEARD_BADLY)   # said to it: asked again
