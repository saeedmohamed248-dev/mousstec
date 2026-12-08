"""
robot/understand.py — «🧠 مخ الفهم»: what was meant, not only what was heard.

The robot used to understand by rules: a pattern for each way a thing is said
(«ضيف … للمخزون»، «إف سيتي» = F30، «شكرا» ends it…). Every shop log brought
sentences no rule had seen — «تعرف تضيفلي في مخزون منتج جديد»، «The facility
متوريني twenty» (Azure's guess at «إف سيتي موتور إن توينتي») — and a rule more.

Now each sentence is understood first, by Gemini, with all the robot knows at
that moment:
  • every hearing of it — the robot's own ears (Vosk) and the teacher's (Azure);
  • what was just said, the robot's last question, and the step it waits on
    (robot/wizard.py: «القطعة إيه؟»، «أضيفه صنف جديد؟»);
  • the customer's car, and the names of what the branch sells.
Its answer is a meaning, not a reply: an intent and the sentence the robot acts
on, written the way the robot's own rules read for sure («ضيف منتج جديد اسمه
طقم فانوس F45 للمخزون»، «عربيتي F30 موتور N20»، «أيوه»).

The robot's rules still do everything: a price comes from the catalog, stock
and money move through the wizard's steps and «أسجله؟», by the employee's role
and PIN. The AI understands; it never acts.

It understands, it doesn't memorise: every sentence is understood afresh, with
what's going on at that moment. Every meaning teaches the shop's own robot
(RobotUnderstanding) all the same:
  • the same words understood the same way twice — and needing nothing said
    before them — stand in when Gemini doesn't answer (out of time, its quota);
  • those (with no step waiting) go to «مخ موس» with the catalog, so it
    understands them offline too (teachers.lessons → heard_sentences);
  • the rows are a dataset («🎓 تعلّم السمع»'s download) to train the shop's own model.

Never for a PIN (nothing of it leaves the server), nor while a count, a branch
question or a staff-photo round waits on its own words. Without a Gemini key,
over the time allowed, or with ROBOT_UNDERSTAND=0: the rules alone, as before.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from . import shopkind  # noqa: E402

logger = logging.getLogger("mouss_tec_core")

# 🐛 [FIX]: from the shop's log (brain-0.9.12) — 2 s a model was under what the first one takes
# with this prompt (1.9–2.2 s): most sentences timed out, a second model was asked, and the
# answer came 5–10 s late. Flash-Lite first (well under a second), and room for it.
TIMEOUT_S = 3.0                    # one model: the customer stands waiting
BUDGET_S = 3.5                     # all of them
MODEL = "gemini-flash-lite-latest"  # asked first (ROBOT_UNDERSTAND_MODEL another)
LEARN_SEEN = 2                     # understood the same way this many times: learned
LEARN_FROM_DAYS = 90
LESSONS_MOST = 400
LESSONS_KEEP_S = 600
HINTS_MOST = 40                    # part names sent with the sentence

INTENTS = frozenset({"part", "car", "stock", "sale", "purchase", "expense", "collect", "vendor_pay", "advance",
                     "quote", "return", "transfer", "payroll", "answer", "yes", "no", "cancel",
                     "thanks", "greeting", "chat", "workshop", "staff", "other", "unclear", "chatter"})
# What can be learned whatever came before it (never an answer to a step's question).
_LEARNABLE = frozenset({"part", "car", "stock", "sale", "purchase", "cancel", "thanks", "greeting", "chat",
                        "workshop"})
# …and what «مخ موس» may be taught to understand offline (the rest wait for the server).
_OFFLINE = frozenset({"part", "car", "thanks", "greeting", "chat"})
# …the offline desk's requests (robot/brain/voicedesk.py reads each back before «أيوه»), and step answers it knows.
_OFFLINE_DESK = frozenset({"stock", "sale", "expense"})
_OFFLINE_ANSWERS = frozenset({"yes", "no", "cancel"})
# …and, inside a step (the step is in its key), its answers.
_STEP_LEARNABLE = frozenset({"answer", "yes", "no", "cancel"})
# Said plainly: the rules read these for sure, no need to ask.
_PLAIN = frozenset("ايوه ايوا اه لا لأ لاء شكرا الغي تمام مفيش جديد".split())

_PROMPT = """\
إنت «مخ الفهم» لروبوت في محل قطع غيار BMW و MINI في مصر. الروبوت بيسمع الزباين والموظفين بالعامية المصرية،
وسمعه ساعات بيغلط: «الساتي» أو «The facility متوريني twenty» ممكن تكون «إف سيتي موتور إن توينتي» (F30، N20).
شغلتك تفهم الشخص كان قاصد إيه، مش ترد عليه.

هتاخد JSON فيه:
- hearings: كل اللي اتسمع للجملة (سمع الروبوت وسمع المدرّس) — ممكن يختلفوا، اختار الأقرب للمعنى مع السياق.
- waiting_for: لو الروبوت سأل سؤال ومستني إجابته (خطوة في فاتورة أو إضافة للمخزون): الخطوة والسؤال.
- robot_said: آخر حاجة الروبوت قالها. recent: آخر كام جملة. car: عربية الزبون لو اتقالت.
- branch_parts: أسماء أصناف عند الفرع (اكتب اسم القطعة زيها لو هي المقصودة).

رجّع JSON بس، بالشكل ده:
{"meant": "...", "intent": "...", "command": "...", "fields": {}, "needs_context": true/false, "confidence": 0.0-1.0}

- meant: الجملة اللي اتقالت فعلاً، مصححة، بالعامية المصرية.
- intent واحد من: part (سؤال عن قطعة: موجودة؟ بكام؟ فين؟ تركب على إيه؟)، car (العربية أو الموتور بس)،
  stock (إضافة للمخزون)، sale (فاتورة مبيعات)، purchase (فاتورة مشتريات)، expense (مصروف)،
  collect (تحصيل فلوس من عميل آجل)، vendor_pay (دفع فلوس لمورد)، advance (سلفة لموظف)،
  quote (عرض سعر)، return (مرتجع بيع)، transfer (تحويل بين خزن)، payroll (حساب أو صرف المرتبات)،
  answer (إجابة على سؤال الروبوت المستني)، yes، no، cancel (إلغاء)، thanks، greeting،
  chat (دردشة أو مناقشة عامة في أي موضوع: كورة، الجو، الشغل، رأيه في عربية)،
  workshop (سؤال فني: صيانة، وايرنج، فيشة كمبيوتر، كود عطل، عطل، تركيب)، staff (سؤال إداري: مبيعات النهارده، النواقص)،
  other (منها طلب تشغيل قرآن أو أغنية أو يوتيوب — مش chat)، unclear (مش مفهوم خالص — متخمنش).
- command: الجملة اللي الروبوت هينفذها، بالشكل اللي قواعده بتفهمه أكيد:
  • قطعة: «عندك <القطعة> <الشاسيه>؟» أو «بكام <القطعة>؟» أو «<القطعة> مكانها فين؟»
  • عربية: «عربيتي <الشاسيه> موتور <الموتور>» — الشاسيه والموتور بحروف إنجليزي كبيرة وأرقام: F30، E90، N20، B48.
  • مخزون: «ضيف <العدد> <القطعة> للمخزون»؛ صنف جديد: «ضيف منتج جديد اسمه <الاسم> للمخزون»
    (من غير اسم: «ضيف منتج جديد للمخزون»؛ من غير عدد: سيب العدد).
  • «اعمل فاتورة مبيعات»، «اعمل فاتورة مشتريات»، «سجل مصروف <المبلغ> <على إيه>».
  • تحصيل: «حصل <المبلغ> جنيه من <اسم العميل>»؛ دفع لمورد: «ادفع <المبلغ> جنيه للمورد <اسم المورد>»؛
    سلفة: «سجل سلفة <المبلغ> جنيه للموظف <اسم الموظف>». المبلغ بالأرقام، والاسم زي ما اتقال بالظبط.
  • عرض سعر: «اعمل عرض سعر»؛ مرتجع: «رجع فاتورة رقم <الرقم>» أو «رجع <العدد> <القطعة> من فاتورة رقم <الرقم>»؛
    تحويل: «حول <المبلغ> جنيه من خزنة <الاسم> لخزنة <الاسم>»؛
    مرتجع مشتريات: «رجع فاتورة مشتريات رقم <الرقم>»؛ حضور: «سجل حضوري» أو «سجل انصرافي»؛ ملخص: «قفل اليوم».
    مرتبات: «احسب مرتبات شهر <رقم الشهر>» أو «اصرف مرتبات شهر <رقم الشهر>» (من غير شهر: «احسب مرتبات الشهر ده»).
  • سؤال إداري (staff) بالشكل ده: «بعنا كام النهارده»، «مبيعات امبارح»، «مبيعات الشهر ده»،
    «صرفنا كام النهارده»، «رصيد الخزنة كام»، «حساب العميل <الاسم>»، «حساب المورد <الاسم>»،
    «مين حاضر النهارده»، «مين غايب النهارده»، «ايه النواقص».
  • تشغيل صوت (other): أي طلب يسمع قرآن أو أغنية أو مطرب أو مزيكا أو إذاعة أو حاجة من اليوتيوب، حتى لو جه
    في نص كلام: «شغل القرآن»، «شغل <اسم الأغنية أو المطرب أو الإذاعة>» (زي «شغل أم كلثوم إنت عمري»)، «شغل مزيكا
    هادية»؛ «شغلها» أو «من اليوتيوب» بعد ما اتكلموا عن أغنية: «شغل <اسمها>». ووقف: «وقف الصوت»، «علي الصوت»، «وطي الصوت».
  • سؤال فني: السؤال نفسه مصحح وكامل، وكود العطل مكتوب زي ما بيتكتب (بي زيرو تلاتة زيرو واحد → P0301)،
    واسم الكمبيوتر بحروف إنجليزي (DME، FRM، CAS)، وضيف العربية لو معروفة.
  • chat: الجملة نفسها مصححة، علشان الروبوت يكمّل المناقشة.
  • yes: «أيوه»، no: «لا»، cancel: «الغي»، thanks: «شكرا»، greeting: «السلام عليكم».
  • answer: الإجابة بس من غير كلام زيادة — الاسم، أو الرقم بالأرقام (تلاتة → 3، ألف وخمسمية → 1500)،
    أو «جديد»، أو «مفيش». لو بيطلب حاجة تانية خالص وهو في خطوة، اكتب طلبه الجديد بالشكل بتاعه.
  • تصحيح وهو بيأكد («أسجله؟»): «سعر البيع <رقم>» أو «سعر الشرا <رقم>» أو «العدد <رقم>».
  • غير كده: meant نفسها.
- fields: لو waiting_for فيه form (صنف بيتضاف للمخزون — الفورم فيه اللي اتقال لحد دلوقتي): كل خانة الجملة دي
  قالتها أو صححتها، حتى لو مش هي اللي اتسأل عنها، أو اتقالوا كذا خانة مرة واحدة:
  {"name": اسم الصنف من غير «عندك/الاسم/اسمه»، "part_number": رقم القطعة (حروف وأرقام بس) أو "" لو قال مفيش رقم،
   "retail": سعر البيع رقم، "cost": سعر الشرا رقم أو 0 لو قال مش عارف، "quantity": العدد رقم،
   "car_model": العربيات اللي بتركب عليها (الشاسيه بحروف كبيرة: "E60 E61")، "condition": "new" لو جديد أو
   "used" لو استيراد/تقطيع/مستعمل أو "core" لو تالف للتجديد}.
  «حتة واحدة» = quantity 1. «عدل الاسم خليه X» = name X. «البيع 5000 والشرا 1500» = الاتنين.
  متكتبش خانة ماتقالتش في الجملة دي. مفيش فورم أو مفيش خانات: {}.
- needs_context: true لو المعنى معتمد على اللي اتقال قبلها (زي «توينتي» بعد «الموتور إيه؟» أو أي answer).
- confidence: قد إيه إنت متأكد.
متألفش أسماء ولا أرقام مش في الكلام. الأسعار والكميات من الكلام بس.
"""


# 🐛 [FIX]: Gemini كان بيتسأل مرتين ورا بعض لكل جملة — مرة يسمع (٢.٥ ث) ومرة يفهم (٢.٥ ث) — فالرد
# كان بييجي بعد ٥–١٠ ثواني. لما Gemini هو اللي بيسمع الأول (ROBOT_TEACHERS=gemini,…) بيسمع ويفهم في طلب واحد.
_HEAR = """
ومع الـ JSON فيه تسجيل صوت للجملة نفسها: اسمعه إنت — ده أصح من hearings. زوّد في الـ JSON اللي بترجعه:
- heard: اللي اتقال في التسجيل حرفياً بالعامية المصرية، من غير اسم الروبوت.
- لو التسجيل ناس بتتكلم مع بعض في المحل ومش بيكلموا الروبوت، ومفيش waiting_for يرد عليه: intent = "chatter".
"""
HEAR_TIMEOUT_S = 6.0


@dataclass
class Meaning:
    intent: str
    command: str
    meant: str = ""
    needs_context: bool = False
    confidence: Optional[float] = None
    source: str = "gemini"             # gemini: an AI understood it (the row's); learned: what was learned
    ms: int = 0
    model: str = "gemini"              # which AI: gemini, or the backup model when Gemini didn't answer
    fields: dict = field(default_factory=dict)   # 📝 the form's fields said in it (robot/wizard.fill)


def enabled() -> bool:
    from .audio import _gemini_key

    return os.getenv("ROBOT_UNDERSTAND", "1").strip() != "0" and bool(_gemini_key())


def _key(step: str, heard: str) -> str:
    from .brain.heardfix import sentence_key

    return f"{step}|{sentence_key(heard)}"


def _plain(said: str, step: str) -> bool:
    """Said in the words the rules read for sure: «أيوه»، «لا»، «شكرا»، a number to a step."""
    from .brain.knowledge import normalize

    words = normalize(said or "").split()
    return bool(words) and (all(w in _PLAIN for w in words) or (bool(step) and all(w.isdigit() for w in words)))


def _busy_elsewhere(device, said: str) -> bool:
    """`said` answers a flow that reads its own words: a count, a branch («أنهي فرع؟»), a staff-photo
    round's «التالي», the mobile number asked for.

    🐛 [FIX]: from the shop's log (brain-0.9.12) — any of those merely open (the mobile asked for once
    a part was out, an entry waiting on its branch) kept every sentence from being understood:
    «عربية إي ناينتي … موتور إن فورتي سكس» found an oil-pressure sensor. Only its own answers now."""
    from . import entries, memory, services, views
    from .brain import talk

    try:
        if memory.recall(device).get("restock_for") and (talk.mobile_in(said) or talk.tried_a_number(said)):
            return True
        if views._is_enrollment_control(said):
            return True
        # «أسجلها على أنهي فرع؟» — «هنا»، «المعادي»: a branch is a word or two.
        if len(said.split()) <= 3 and entries.pending_for(device) is not None:
            return True
        if services.get_open_stock_take(device) is not None:
            query, qty = services.parse_count_utterance(said)
            return query is not None and qty is not None
    except Exception:                       # can't tell: understood, the rules still decide
        logger.warning("robot understand: couldn't tell what's waiting", exc_info=True)
    return False


def _hints(device, hearings: list) -> list:
    """The branch's part names nearest what was heard, then its best stocked."""
    from . import teachers
    from .brain.knowledge import part_words

    names = teachers.hints_for(device)
    said = {w for h in hearings for w in part_words(h) if len(w) > 2}
    near = [n for n in names if said & set(part_words(n))]
    return list(dict.fromkeys(near[:HINTS_MOST // 2] + names))[:HINTS_MOST]


def _ask(device, hearings: list, waiting: dict) -> tuple:
    """(the meaning as Gemini — or the backup model — wrote it, which of them), or (None, "")."""
    from . import audio, llm, memory

    turns = [{"said": str(s)[:160], "robot": str(r)[:200]} for s, r in (memory.recall(device).get("turns") or [])[-3:]]
    context = {"hearings": hearings, "waiting_for": waiting or None, "robot_said": memory.last_reply(device)[:200],
               "recent": turns, "car": memory.car(device) or None, "branch_parts": _hints(device, hearings)}
    said = json.dumps(context, ensure_ascii=False)
    text, by = "", "gemini"
    # 🐛 [FIX]: from the shop's log — Gemini busy («✗ timeout»): every sentence waited 3.5 s on it,
    # then the coach waited on it again, and «مفهمتش قصدك» came 8 s late. Not asked again for a
    # minute once it ran out of time; the backup model (llm.backup) understands meanwhile.
    if not llm.gemini_down():
        started = time.monotonic()
        text = audio.gemini_generate([{"text": shopkind.fit(_PROMPT, device)}, {"text": said}],
                                     what="understand", timeout=TIMEOUT_S, budget=BUDGET_S, json_out=True,
                                     prefer=os.getenv("ROBOT_UNDERSTAND_MODEL", "").strip() or MODEL)
        llm.note_gemini(bool(text), time.monotonic() - started)
    if not text:
        text, by = llm.backup(shopkind.fit(_PROMPT, device), said, json_out=True), "backup"
    if not text:
        return None, ""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        found = json.loads(text)
    except ValueError:
        logger.warning("robot understand: not JSON: %s", text[:200])
        return None, ""
    return (found, by) if isinstance(found, dict) else (None, "")


def _clean(found: dict) -> Optional[Meaning]:
    intent = str(found.get("intent") or "").strip().lower()
    if intent not in INTENTS:
        return None
    command = " ".join(str(found.get("command") or "").split())[:255]
    meant = " ".join(str(found.get("meant") or "").split())[:255]
    if not command and intent not in ("unclear", "chatter"):
        command = meant
    if not command and intent not in ("unclear", "chatter"):
        return None
    try:
        confidence = max(0.0, min(1.0, float(found.get("confidence"))))
    except (TypeError, ValueError):
        confidence = None
    return Meaning(intent=intent, command=command, meant=meant or command,
                   needs_context=bool(found.get("needs_context")) or intent in ("answer", "yes", "no"),
                   confidence=confidence, fields=clean_fields(found.get("fields")))


def clean_fields(raw) -> dict:
    """The form's fields as the wizard takes them — anything else dropped (never a made-up key)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    name = " ".join(str(raw.get("name") or "").split())[:200]
    if name:
        out["name"] = name
    if "part_number" in raw and raw["part_number"] is not None:
        out["part_number"] = re.sub(r"[^0-9A-Za-z]", "", str(raw["part_number"])).upper()[:100]
    for k in ("retail", "cost"):
        try:
            v = float(str(raw.get(k)).replace(",", ""))
        except (TypeError, ValueError):
            continue
        if 0 <= v < 10_000_000 and not (k == "retail" and v == 0):
            out[k] = round(v, 2)
    car = " ".join(str(raw.get("car_model") or "").split())[:100]
    if car:
        out["car_model"] = car
    if raw.get("condition") in ("new", "used", "core"):
        out["condition"] = raw["condition"]
    try:
        q = int(float(str(raw.get("quantity"))))
        if 0 < q <= 9999:
            out["quantity"] = q
    except (TypeError, ValueError):
        pass
    return out


def meaning(device, said: str, *, ears: str = "", teacher: str = "", via: str = "robot") -> Optional[Meaning]:
    """What `said` meant here and now, or None — the rules alone then (no key, a PIN, an answer the
    rules read for sure…). Gemini asked and no meaning came back (out of time, not JSON): a Meaning
    with no intent (`source` "none"), for the robot's log to say so.

    `ears`: the robot's own hearing when `said` is another's (a teacher's, or a lesson's);
    `teacher`: the teacher's hearing, when there was one."""
    from . import wizard

    said = (said or "").strip()
    if not said or not enabled():
        return None
    waiting = wizard.context(device, via)
    step = waiting.get("step", "")
    if step == "pin" or wizard.wants_secret(device) or _plain(said, step) or wizard.reads(step, said):
        return None                         # (a price, a count, a «أيوه» to a step: the rules' own, at once)
    if not step and _busy_elsewhere(device, said):
        return None
    heard = (ears or said).strip()
    # 🐛 [FIX]: «عاوزه يفهم ذكي مش يحفظ» — a sentence learned was answered as it was the last time,
    # whatever was said before it. Understood afresh every time, with what's going on now; what was
    # learned stands in only when Gemini doesn't answer (and offline, on «مخ موس»).
    hearings = list(dict.fromkeys(h for h in (ears, teacher, said) if h and h.strip()))
    started = time.monotonic()
    # 🎓 «أي حاجة اتعلمها منحتاجش جوجل فيها تاني»: نفس الكلام في نفس الخطوة اتفهم بنفس المعنى
    #    LEARN_SEEN مرات ومافيش مرة اتفهم غير كده ⇒ بيتفهم على طول من غير Gemini (أسرع وببلاش).
    #    كل ما الروبوت يتعلم أكتر، Gemini بيتسأل أقل.
    first = learned_meanings().get(_key(step, heard))
    if first is None:
        # 🧠 «موديل المعنى» بتاعنا: جملة شبه اللي اتفهمت قبل كده بالصوت (مش بالحروف) — robot/brain/meaningmodel.py
        guessed = model_guess(step, heard)
        if guessed is not None:
            label, _score = guessed
            got = Meaning(intent=label["intent"], command=label["command"], meant=label["command"],
                          source="model", ms=int((time.monotonic() - started) * 1000),
                          fields=dict(label.get("fields") or {}))
            _keep(device, got, heard, teacher, waiting)
            return got
    if first is not None:
        got = Meaning(intent=first["intent"], command=first["command"], meant=first["command"],
                      source="learned", ms=int((time.monotonic() - started) * 1000),
                      fields=dict(first.get("fields") or {}))
        _keep(device, got, heard, teacher, waiting)
        return got
    try:
        found, by = _ask(device, hearings, waiting)
    except Exception:                       # understanding is a help: never worth the answer itself
        logger.warning("robot understand: failed", exc_info=True)
        found, by = None, ""
    got = _clean(found) if found else None
    if got is not None:
        got.model = by
    if got is None:
        learned = learned_meanings().get(_key(step, heard))
        if learned is not None:
            got = Meaning(intent=learned["intent"], command=learned["command"], meant=learned["command"],
                          source="learned", ms=int((time.monotonic() - started) * 1000),
                          fields=dict(learned.get("fields") or {}))
            _keep(device, got, heard, teacher, waiting)
            return got
        return Meaning(intent="", command="", source="none", ms=int((time.monotonic() - started) * 1000))
    got.ms = int((time.monotonic() - started) * 1000)
    _keep(device, got, heard, teacher, waiting)
    return got


def hear_and_mean(device, wav: bytes, ears: str, *, via: str = "robot"):
    """(what was said, what it meant) from one Gemini call with the recording — or None: the usual
    two steps then (teacher, then meaning). Kept for «🎓 تعلّم السمع» as a Gemini hearing."""
    from . import audio, llm, teachers, wizard

    if not enabled() or llm.gemini_down() or wizard.wants_secret(device):
        return None
    waiting = wizard.context(device, via)
    if waiting.get("step") == "pin":
        return None
    pcm = audio.as_pcm_wav(wav)
    parts = audio.wav_parts(pcm)
    seconds = len(parts[2]) / 2 / (parts[1] or 16000) if parts else 0
    if not 0 < seconds <= teachers.MOST_SECONDS or teachers.minutes_left("gemini") * 60 < seconds + 1:
        return None
    hearings = [ears] if ears else []
    from . import memory
    turns = [{"said": str(s)[:160], "robot": str(r)[:200]} for s, r in (memory.recall(device).get("turns") or [])[-3:]]
    context = {"hearings": hearings, "waiting_for": waiting or None, "robot_said": memory.last_reply(device)[:200],
               "recent": turns, "car": memory.car(device) or None, "branch_parts": _hints(device, hearings)}
    started = time.monotonic()
    text = audio.gemini_generate(
        [{"text": shopkind.fit(_PROMPT, device) + _HEAR}, {"text": json.dumps(context, ensure_ascii=False)},
         {"inline_data": {"mime_type": "audio/wav", "data": __import__("base64").b64encode(pcm).decode("ascii")}}],
        what="understand", timeout=HEAR_TIMEOUT_S, budget=HEAR_TIMEOUT_S, json_out=True,
        prefer=os.getenv("ROBOT_UNDERSTAND_MODEL", "").strip() or MODEL)
    llm.note_gemini(bool(text), time.monotonic() - started)
    try:
        found = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip()))
    except ValueError:
        return None
    heard = " ".join(str(found.get("heard") or "").split())[:255] if isinstance(found, dict) else ""
    got = _clean(found) if heard else None
    if got is None:
        return None
    got.ms, got.model = int((time.monotonic() - started) * 1000), "gemini"
    teachers.keep_heard(device, wav, ears, "gemini", heard, seconds)
    _keep(device, got, ears or heard, heard, waiting)
    return heard, got


def _keep(device, got: Meaning, heard: str, teacher: str, waiting: dict) -> None:
    from .models import RobotUnderstanding

    try:
        RobotUnderstanding.objects.create(
            device=device, heard=heard[:255], teacher_text=(teacher or "")[:255], step=waiting.get("step", "")[:30],
            question=waiting.get("question", "")[:255], intent=got.intent[:30], meant=got.meant[:255],
            command=got.command[:255], needs_context=got.needs_context, confidence=got.confidence,
            fields=got.fields or {}, source=got.source, ms=got.ms)
    except Exception:                       # the lesson's lost, the answer isn't
        logger.warning("robot understand: not kept", exc_info=True)


# ---------------------------------------------------------------------------
# What the shop's robot has learned
# ---------------------------------------------------------------------------

def learned_meanings() -> dict:
    """{step|sentence: {"intent", "command", "seen"}}: words understood the same way at least
    LEARN_SEEN times (and never otherwise), needing nothing said before them — worked out once
    for what's been understood so far, not on every sentence."""
    from datetime import timedelta

    from django.core.cache import cache
    from django.db.models import Count, Max
    from django.utils import timezone

    from .models import RobotUnderstanding

    rows = RobotUnderstanding.objects.filter(source="gemini")
    stamp = rows.aggregate(n=Count("id"), last=Max("id"))
    key = f"robot:understand:learned:{stamp['n']}:{stamp['last']}"
    try:
        found = cache.get(key)
    except Exception:
        found = None
    if isinstance(found, dict):
        return found
    since = timezone.now() - timedelta(days=LEARN_FROM_DAYS)
    seen: dict = {}
    for step, heard, intent, command, context, fields in (
            rows.filter(created_at__gte=since).order_by("-created_at")
            .values_list("step", "heard", "intent", "command", "needs_context", "fields")[:20 * LESSONS_MOST]):
        k = _key(step, heard)
        # 🎓 إجابة على سؤال خطوة («حتة واحدة» لـ «كام حتة؟») بتتعلم كمان — المفتاح فيه الخطوة نفسها،
        #    فنفس الكلام في خطوة تانية مش هو.
        in_step = bool(step) and intent in _STEP_LEARNABLE
        if len(k.split("|", 1)[1].split()) < 2 and not in_step:
            continue                        # one word: what it means is what was asked before it
        meanings = seen.setdefault(k, {})
        if not in_step and (context or intent not in _LEARNABLE):
            meanings[None] = None           # it needed what came before: never learned
            continue
        same = json.dumps([command, fields or {}], ensure_ascii=False, sort_keys=True)
        entry = meanings.setdefault(same, {"intent": intent, "command": command, "fields": fields or {}, "seen": 0})
        entry["seen"] += 1
    found = {}
    for k, meanings in seen.items():
        if len(meanings) != 1 or None in meanings:
            continue
        ((_command, entry),) = meanings.items()
        if entry["seen"] >= LEARN_SEEN:
            found[k] = entry
    try:
        cache.set(key, found, LESSONS_KEEP_S)
    except Exception:
        pass
    return found


def lessons() -> list:
    """What «مخ موس» understands offline too ([{"heard", "means"}]): learned with no step waiting,
    a question or the car (never a stock, a sale, money — those wait for the server), and no part
    number in it (a misheard digit is another part)."""
    # 🎓 بينزل لمخ موس كمان: «ضيف/بعت/مصروف» اللي اتعلمها (مكتب الأوفلاين بيقرا الرقم والصنف تاني
    #    وبيستنى «أيوه» قبل ما يسجّل، والسيرفر بيراجع لما النت يرجع)، وإجابات أيوه/لا/الغي اللي اتعلمها
    #    في أي خطوة (نفس المعنى في كل الخطوات بس) — «صقلوا» = «سجله».
    out, answers = [], {}
    for k, entry in sorted(learned_meanings().items(), key=lambda kv: -kv[1]["seen"]):
        step, heard = k.split("|", 1)
        if any(c.isdigit() for c in heard) or re.search(r"\d{4,}", entry["command"]):
            continue
        if step:
            if entry["intent"] in _OFFLINE_ANSWERS:
                answers.setdefault(heard, set()).add(entry["command"])
            continue
        if entry["intent"] in _OFFLINE or entry["intent"] in _OFFLINE_DESK:
            out.append({"heard": heard, "means": entry["command"]})
    known = {row["heard"] for row in out}
    out += [{"heard": h, "means": next(iter(m))} for h, m in answers.items() if len(m) == 1 and h not in known]
    return out[:LESSONS_MOST]


def dataset_rows():
    """Every meaning Gemini gave, for the training download (JSON lines)."""
    from .models import RobotUnderstanding

    return (RobotUnderstanding.objects.filter(source="gemini").order_by("created_at")
            .values("heard", "teacher_text", "step", "question", "intent", "meant", "command", "needs_context",
                    "confidence", "fields", "created_at"))


FINETUNE_SYSTEM = ("إنت «مخ الفهم» لروبوت «موس» في محل قطع غيار BMW و MINI في مصر. هتاخد JSON فيه اللي اتسمع "
                   "(hearings) والخطوة اللي الروبوت مستنيها (waiting_for). رجّع JSON بس: "
                   '{"meant", "intent", "command", "fields", "needs_context", "confidence"}.')
FINETUNE_SURE = 0.8


def finetune_rows():
    """The same sentences as chat examples, the way OpenAI's fine-tuning reads them (JSONL of
    {"messages": [system, user, assistant]}) — only what Gemini was sure of. For a model of the
    shop's own, trained once there's enough (a few hundred lines)."""
    for row in dataset_rows().iterator():
        if (row["confidence"] or 0) < FINETUNE_SURE or not row["command"] or row["intent"] == "unclear":
            continue
        hearings = [h for h in dict.fromkeys([row["heard"], row["teacher_text"]]) if h]
        waiting = {"step": row["step"], "question": row["question"]} if row["step"] else None
        answer = {"meant": row["meant"], "intent": row["intent"], "command": row["command"],
                  "fields": row.get("fields") or {},
                  "needs_context": bool(row["needs_context"]), "confidence": round(row["confidence"] or 0, 2)}
        yield {"messages": [
            {"role": "system", "content": shopkind.fit(FINETUNE_SYSTEM)},
            {"role": "user", "content": json.dumps({"hearings": hearings, "waiting_for": waiting}, ensure_ascii=False)},
            {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}]}


def summary() -> dict:
    """«🎓 تعلّم السمع»: how much the robot understands on its own now, day by day, and what it learned.

    {"understood", "learned", "at_once", "days": [{"day", "gemini", "learned", "own_pct"}], "own_pct",
     "recent": [{"key", "step", "heard", "command", "intent", "seen"}]}"""
    from datetime import timedelta

    from django.db.models import Count, Q
    from django.db.models.functions import TruncDate
    from django.utils import timezone

    from .models import RobotUnderstanding

    since = timezone.localdate() - timedelta(days=DAYS_SHOWN - 1)
    by_day = {row["day"]: row for row in (
        RobotUnderstanding.objects.filter(created_at__date__gte=since)
        .annotate(day=TruncDate("created_at")).values("day")
        .annotate(gemini=Count("id", filter=Q(source="gemini")),
                  learned=Count("id", filter=Q(source__in=("learned", "model", "plan")))))}
    days = []
    for i in range(DAYS_SHOWN):
        day = since + timedelta(days=i)
        row = by_day.get(day) or {"gemini": 0, "learned": 0}
        total = row["gemini"] + row["learned"]
        days.append({"day": day, "gemini": row["gemini"], "learned": row["learned"],
                     "own_pct": round(100 * row["learned"] / total) if total else None})
    week = days[-7:]
    g, lr = sum(d["gemini"] for d in week), sum(d["learned"] for d in week)
    learned = learned_meanings()
    recent = [{"key": k, "step": k.split("|", 1)[0], "heard": k.split("|", 1)[1], "command": e["command"],
               "intent": e["intent"], "seen": e["seen"]}
              for k, e in sorted(learned.items(), key=lambda kv: -kv[1]["seen"])[:RECENT_SHOWN]]
    return {"understood": RobotUnderstanding.objects.filter(source="gemini").count(),
            "learned": len(learned),
            "at_once": RobotUnderstanding.objects.filter(source__in=("learned", "model", "plan")).count(),
            "model_examples": len(our_model()),
            "days": days, "own_pct": round(100 * lr / (g + lr)) if g + lr else None, "recent": recent}


DAYS_SHOWN = 14
MODEL_DAYS = 120          # الموديل بيتبني من فهم Gemini في آخر ٤ شهور
MODEL_MOST = 6000
MODEL_REBUILD_S = 60       # «يتدرّب كل دقيقة»: موديل المعنى بيتبني من جديد كل دقيقة
_MODEL = {"at": 0.0, "model": None}


def examples() -> list:
    """What Gemini understood that our model learns from: (step, heard, label) — the same rules as
    learning: a step's answers inside that step, and requests that didn't need what came before."""
    from datetime import timedelta

    from django.utils import timezone

    from .models import RobotUnderstanding

    since = timezone.now() - timedelta(days=MODEL_DAYS)
    out = []
    for step, heard, intent, command, context, fields in (
            RobotUnderstanding.objects.filter(source="gemini", created_at__gte=since).order_by("-created_at")
            .values_list("step", "heard", "intent", "command", "needs_context", "fields")[:MODEL_MOST]):
        if (step and intent in _STEP_LEARNABLE) or (not step and not context and intent in _LEARNABLE):
            out.append((step or "", heard, {"intent": intent, "command": command, "fields": fields or {}}))
    return out


def our_model():
    from .brain.meaningmodel import MeaningModel

    if _MODEL["model"] is None or time.monotonic() - _MODEL["at"] > MODEL_REBUILD_S:
        _MODEL.update(model=MeaningModel(examples()), at=time.monotonic())
    return _MODEL["model"]


def model_guess(step: str, heard: str):
    try:
        return our_model().predict(step or "", heard)
    except Exception:  # noqa: BLE001 — the model never stops an answer: Gemini is asked
        logger.warning("robot: meaning model failed", exc_info=True)
        return None
RECENT_SHOWN = 60


def forget(key: str) -> int:
    """🗑️ Something learned wrong, forgotten: Gemini's meanings of it are deleted, so it's asked
    afresh next time (and learned again only if it's understood the same way twice again)."""
    from .models import RobotUnderstanding

    step, _sep, said = (key or "").partition("|")
    if not said:
        return 0
    ids = [pk for pk, heard in RobotUnderstanding.objects.filter(step=step).values_list("id", "heard")
           if _key(step, heard) == key]
    deleted, _ = RobotUnderstanding.objects.filter(pk__in=ids).delete()
    return deleted


# ---------------------------------------------------------------------------
# 🎓 Drafts learned: «بيع حتتين فلتر زيت كاش» became the same draft twice ⇒ made without Gemini
# ---------------------------------------------------------------------------

PLAN_STEP = "agent"


def keep_plan(device, said: str, tool: str, args: dict) -> None:
    from .models import RobotUnderstanding

    try:
        RobotUnderstanding.objects.create(device=device, step=PLAN_STEP, heard=(said or "")[:255], intent=tool[:20],
                                          command=tool[:255], fields=args or {}, source="gemini")
    except Exception:  # noqa: BLE001
        logger.warning("robot: plan not kept", exc_info=True)


def note_plan_used(device, said: str, tool: str, args: dict) -> None:
    from .models import RobotUnderstanding

    try:
        RobotUnderstanding.objects.create(device=device, step=PLAN_STEP, heard=(said or "")[:255], intent=tool[:20],
                                          command=tool[:255], fields=args or {}, source="plan")
    except Exception:  # noqa: BLE001
        pass


def learned_plan(said: str):
    """(tool, args) a request learned — the same draft from the same words LEARN_SEEN times and
    never another — or None."""
    import json as _json

    from .models import RobotUnderstanding

    want = _key(PLAN_STEP, said)
    seen = {}
    rows = (RobotUnderstanding.objects.filter(step=PLAN_STEP, source="gemini").order_by("-created_at")
            .values_list("heard", "command", "fields")[:2000])
    for heard, tool, args in rows:
        if _key(PLAN_STEP, heard) != want:
            continue
        sig = _json.dumps([tool, args or {}], ensure_ascii=False, sort_keys=True)
        seen[sig] = seen.get(sig, 0) + 1
    if len(seen) != 1:
        return None
    (sig, count), = seen.items()
    if count < LEARN_SEEN:
        return None
    tool, args = _json.loads(sig)
    return tool, args


def write_training_file(folder) -> int:
    """🌙 كل ليلة: كلام المحل كله اللي Gemini فهمه، جاهز لتدريب موديلنا المفتوح (JSONL بشكل محادثات) —
    `folder/understanding.jsonl` بيتكتب من جديد. عدد السطور."""
    from pathlib import Path

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    tmp, n = folder / "understanding.jsonl.tmp", 0
    with tmp.open("w", encoding="utf-8") as out:
        for row in finetune_rows():
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    tmp.replace(folder / "understanding.jsonl")
    strip_searched()
    tmp = folder / "agent.jsonl.tmp"                # 🎓 محادثات المخ بأدواته — إزاي يفكّر ويستعمل السيستم
    with tmp.open("w", encoding="utf-8") as out:
        for row in agent_rows():
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    tmp.replace(folder / "agent.jsonl")
    # 🎓 the tools themselves (OpenAI's format), for training agent.jsonl's tool calls: a model fine-tuned on
    #    calls it was never shown the shape of learns them badly
    (folder / "agent_tools.json").write_text(json.dumps(agent_tool_schemas(), ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    return n


def agent_tool_schemas() -> list:
    from . import agent
    from .gemini_live import ANSWER_WAITING

    return [{"type": "function", "function": {"name": d["name"], "description": d.get("description", ""),
                                              "parameters": d.get("parameters") or {"type": "object", "properties": {}}}}
            for d in list(agent.TOOLS[0]["functionDeclarations"]) + [ANSWER_WAITING]]


# ---------------------------------------------------------------------------
# 🎓 The brain's conversations: lessons for our own model (robot/agent.py) — every night in agent.jsonl
# ---------------------------------------------------------------------------

AGENT_TURN_STEP = "agent_turn"


def keep_agent_turn(device, said: str, history, trace: list, reply: str, ears: str = "") -> None:
    """`said`: what was said (Gemini's hearing when the brain heard the voice); `ears`: what the robot's own
    ears wrote of it, when that's different — the pair our model learns to answer from."""
    from .models import RobotUnderstanding

    searched_before = _searched_replies(device)
    history = [[str(s)[:300], str(r)[:300]] for s, r in list(history or [])[-4:] if _sig(r) not in searched_before]
    fields = _without_search({"said": (said or "")[:600], "reply": (reply or "")[:1200], "tools": trace[:8],
                              "history": history})
    if fields.get("searched"):
        _note_searched_reply(device, reply, searched_before)
    if ears and " ".join(ears.split()) != " ".join((said or "").split()):
        fields["ears"] = ears[:600]
    try:
        RobotUnderstanding.objects.create(
            device=device, step=AGENT_TURN_STEP, heard=(said or "")[:255], intent="agent",
            command=fields["reply"][:255], source="gemini", fields=fields)
    except Exception:  # noqa: BLE001 — a lesson never costs the answer
        logger.warning("robot: agent turn not kept", exc_info=True)


# 🔎 «الحل الوسط» (2026-12-08): لما المخ بيدوّر على النت، الدرس بيفضل فيه الجملة، وإن المخ دوّر، وعلى إيه
#    (الأداة والسؤال) — من غير نتيجة جوجل نفسها ولا الرد اللي اتبنى عليها (شروط Grounding with Google Search:
#    نتايجها متتحفظش ومتتعلمش). واللي موديلنا محتاجه أصلاً إمتى يدوّر وإزاي: سعر الدولار ومواعيد الصلاة
#    بتتغير كل يوم، فحفظها مش هيفيده.
SEARCH_TOOLS = frozenset({"web_search"})


def _without_search(fields: dict) -> dict:
    """The lesson up to the brain's search — the search's question kept, Google's answer and the reply
    built on it not. A lesson with no search: as it was."""
    tools = [t for t in fields.get("tools") or [] if isinstance(t, dict)]
    at = next((i for i, t in enumerate(tools) if t.get("name") in SEARCH_TOOLS), None)
    if at is None:
        return fields
    kept = tools[:at] + [{"name": tools[at].get("name"), "args": tools[at].get("args") or {}, "result": ""}]
    return {**fields, "tools": kept, "reply": "", "searched": True}


SEARCHED_KEY = "robot:searched_replies:{}"
SEARCHED_S = 24 * 3600             # الكلام اللي قبل الجملة (memory) مبيعيشش أكتر من كده


def _sig(reply) -> str:
    """A reply's fingerprint — what's kept to know it again, not the reply."""
    import hashlib

    return hashlib.sha1(" ".join(str(reply or "")[:300].split())[:80].encode("utf-8")).hexdigest()[:16]


def _searched_replies(device) -> set:
    """🔎 The fingerprints of this robot's replies built on Google's answers: a later lesson's earlier sentences
    (its history) leave them out — «الدولار بكام» then «عندك فلتر»: the dollar's answer isn't kept with the filter."""
    from django.core.cache import cache

    try:
        return set(cache.get(SEARCHED_KEY.format(device.pk)) or [])
    except Exception:  # noqa: BLE001
        return set()


def _note_searched_reply(device, reply: str, before: set) -> None:
    from django.core.cache import cache

    try:
        cache.set(SEARCHED_KEY.format(device.pk), sorted(before | {_sig(reply)})[-20:], SEARCHED_S)
    except Exception:  # noqa: BLE001
        pass


def strip_searched() -> int:
    """The lessons kept whole before the middle way (2026-12-07 → 08): Google's answers taken out. How many."""
    from .models import RobotUnderstanding

    changed = 0
    for row in RobotUnderstanding.objects.filter(step=AGENT_TURN_STEP).only("pk", "fields").iterator():
        fields = row.fields if isinstance(row.fields, dict) else {}
        if fields.get("searched"):
            continue
        stripped = _without_search(fields)
        if stripped is not fields:
            RobotUnderstanding.objects.filter(pk=row.pk).update(fields=stripped, command="")
            changed += 1
    return changed


def agent_rows():
    """The brain's conversations as training examples (OpenAI-style tool calls): the said, each tool
    called with what it gave back, and what the robot said."""
    from .models import RobotUnderstanding

    for fields in (RobotUnderstanding.objects.filter(step=AGENT_TURN_STEP, source="gemini")
                   .order_by("created_at").values_list("fields", flat=True).iterator()):
        searched = isinstance(fields, dict) and fields.get("searched")
        if not isinstance(fields, dict) or not (fields.get("reply") or searched):
            continue
        messages = [{"role": "system", "content": shopkind.fit(
            "إنت «موس»، روبوت في محل قطع غيار BMW و MINI في مصر، بتتكلم بالعامية المصرية ومعاك أدوات السيستم.")}]
        for s, r in fields.get("history") or []:
            messages += [{"role": "user", "content": s}, {"role": "assistant", "content": r}]
        messages.append({"role": "user", "content": fields.get("said") or ""})
        for i, tool in enumerate(fields.get("tools") or []):
            call_id = f"call_{i}"
            messages.append({"role": "assistant", "content": None, "tool_calls": [{
                "id": call_id, "type": "function",
                "function": {"name": tool.get("name"), "arguments": json.dumps(tool.get("args") or {}, ensure_ascii=False)}}]})
            if searched and tool.get("name") in SEARCH_TOOLS:
                break                               # 🔎 the lesson ends at the search: when, and with what
            messages.append({"role": "tool", "tool_call_id": call_id, "content": tool.get("result") or ""})
        else:
            messages.append({"role": "assistant", "content": fields["reply"]})
        yield {"messages": messages}
