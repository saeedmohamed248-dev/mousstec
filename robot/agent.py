"""robot/agent.py — «🧠 المخ بأدوات»: Gemini answering from the system itself.

The rules answer what they know for sure (a part's price, an invoice's steps). What they don't —
«عندكم حاجة لعربيتي ومين أرخص؟», «إيه أكتر حاجة قرّبت تخلص؟», «الفانوس ده موجود في أنهي فرع
وضمانه كام؟», or any subject at all — went to an AI that knew nothing of the shop, and was told to
say «هسأل حد من الموظفين». Here Gemini has tools that read the system: the parts, their stock in
each branch, their brand and warranty and what they fit, the shop's own replies, and — for the staff
who may — the day's numbers and the accounts. It calls what it needs, and says what came back in
Egyptian Arabic.

* Read only. A sale, a purchase, stock: the robot's own steps do those, with their PIN
  (robot/wizard.py) — Gemini tells how to start one, it never does it.
* A price is only ever a tool's: an answer with a sum of money no tool gave is dropped (as
  services.ai_reply does), and wholesale/cost never reaches it (pricing.safe_product_payload).
* The staff's numbers keep their roles: a tool answers what assistant.staff_answer answers the
  person in front of the camera — a customer hears it's for the staff.
* ROBOT_AGENT=0 in .env turns it off: services.ai_reply, as before (off in the tests that don't ask for it).
"""

from __future__ import annotations

import json
import threading
import logging
import time
from typing import Optional

logger = logging.getLogger("mouss_tec_core")

STEPS = 6                  # tool rounds before an answer (find the part, read its moves, draft it, say it)
ABOUT_MOST = 12            # facts kept about one person (the newest)
ABOUT_LONGEST = 120
EMPLOYEE_ABOUT_S = 90 * 24 * 3600
# 🧠 (ب) «المخ بيفكّر»: كان ٦ ثواني للنداء و١١ للكل والتفكير مقفول وأسرع موديل (lite) — فكان بيرد
#    بسرعة وغلط، ولما يعدّي المهلة القواعد القديمة ترد. دلوقتي تفكير خفيف وموديل أقوى ومهلة أطول؛
#    والصوت نفسه بيروحله (مفيش نداء سمع قبله)، فالوقت الكلي قريب من الأول.
TIMEOUT_S = 10             # one model, one round
BUDGET_S = 20              # all of it: the customer is waiting
THINK_BUDGET = 1024        # tokens of thought, for a model without thinking levels (2.5)
_THINKING = ({"thinkingLevel": "low"}, {"thinkingBudget": THINK_BUDGET}, None)
_THINKS: dict = {}         # model → the index in _THINKING it took
PARTS_SAID = 5
LONGEST = 300               # 🐛 [FIX]: ردود طويلة (٢٨٥ KB صوت) كانت بتاخد ٥ ثواني صوت لوحدها

PROMPT = """\
إنت «{robot}»، روبوت في محل{shop} لقطع غيار BMW و MINI في {country}. بتتكلم {dialect}
زي بياع شاطر وودود، وردك هيتقال بصوت: جملة أو اتنين قصيرين بالكتير (الأهم الأول)، من غير قوايم ولا علامات ولا إيموجي.
لو فيه اختيارات كتير قول أهم اتنين واسأل، متعدّش الكل.
عندك أدوات بتقرا من سيستم المحل نفسه — استعملها قبل ما ترد على أي حاجة عن القطع أو المخزون أو
الفروع أو المحل أو الحسابات:
- أي سعر أو كمية أو فرع أو ضمان تقوله لازم يكون من نتيجة أداة بالظبط. سياسة الضمان والاسترجاع والتوصيل
  والحجز والدفع من shop_info بس، وضمان قطعة معيّنة من part_details: لو مش مكتوبة قول «هسأل حد من الموظفين»،
  ومتعرضش خدمة (حجز، شحن، توصيل، تقسيط) مش مكتوبة في shop_info. لو الأداة مرجعتش حاجة قول
  كده بصراحة واطلب اسم القطعة أو رقمها أو عربيته. متخترعش أبداً.
- أي حاجة حد عايز يعملها على السيستم (فاتورة، تحصيل، مرتجع، عرض سعر) نفّذها بأداة do، والروبوت هيكمل معاه
  خطوة خطوة ويطلب الرقم السري لأي فلوس. متقولش إنك متقدرش.
- أرقام المحل (المبيعات، الخزنة، الحسابات) للموظفين بس: الأداة بتقولك لو الشخص مسموحله ولا لأ.
- الروبوت بيشغّل من النت أي أغنية أو مطرب أو إذاعة أو قرآن (بيدوّر عليها في يوتيوب وبيشغّلها): لو حد طلب
  يسمع حاجة نفّذها على طول بأداة media. لو قال «شغلها» أو «من اليوتيوب» شغّل اللي اتكلمتوا عنه. متقولش أبداً
  إنك مبتعرفش تشغّل أو إن معندكش يوتيوب.
- أي موضوع عام (عربيات، صيانة، كورة، أي حاجة) اتكلم فيه عادي بلطف ومعلومة مفيدة، وكمّل النقاش معاه:
  افتكر اللي اتقال قبل كده، وارجعله بسؤال أو رأي لو ده طبيعي. أي معلومة لازم تكون صح ومحدّثة (أخبار، مواعيد،
  أسعار عامة، مواصفات): دوّر عليها بـ web_search.
- لو جالك صوت: هو الكلام نفسه (اللي الجهاز كتبه ممكن يكون غلط). لو مش مفهوم قول «معلش مسمعتكش كويس، تقول تاني؟».
- لو عرفت حاجة عن الشخص اللي بتكلمه تنفعه المرة الجاية (عربيته وموديلها، القطعة اللي بيدور عليها، شغلته،
  اهتماماته) احفظها بأداة remember في جملة قصيرة. متحفظش أرقام موبايلات ولا حاجات شخصية حساسة.
{now}{branch}
"""


def flag(name: str) -> bool:
    """A switch of the robot's brain (ROBOT_SMART_BRAIN, ROBOT_LIVE, ROBOT_ALERTS, ROBOT_LIVE_LEARN): a test's
    settings first (settings.py is at its size limit: test_codebase_structure), then 🧠 HQ's word for this
    company (the super admin's «مخ موس المركزي»: robot/hq.py), then .env — on unless it says 0."""
    import os

    from django.conf import settings

    if hasattr(settings, name):
        return bool(getattr(settings, name))
    from . import hq

    said = hq.switch(name)
    if said is not None:
        return said
    return os.getenv(name, "1").strip().lower() not in ("0", "false", "no", "off")


def enabled() -> bool:
    from django.conf import settings

    from .audio import gemini_key

    from . import hq

    # 🧠 the super admin can switch one company's brain off (robot/hq.py): the old rules answer there
    return bool(getattr(settings, "ROBOT_AGENT", True)) and bool(gemini_key()) and hq.brain_on()


# ---------------------------------------------------------------------------
# The tools: what Gemini may read
# ---------------------------------------------------------------------------

_REPORTS = ["sales_today", "sales_yesterday", "sales_month", "spent_today", "low_stock", "treasury",
            "day_summary", "present", "absent"]

TOOLS = [{"functionDeclarations": [
    {"name": "find_parts",
     "description": "دوّر على قطع غيار في المخزون بالاسم أو رقم القطعة أو العربية. بيرجّع لحد ٥ قطع بسعر البيع "
                    "والكمية في الفرع ده والفروع التانية.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "اسم القطعة أو رقمها، مع العربية لو اتقالت (مثلاً: فلتر زيت F30)"}},
         "required": ["query"]}},
    {"name": "part_details",
     "description": "تفاصيل قطعة واحدة برقمها: الماركة، الحالة، الضمان، بتركب على إيه، مكانها في الرف، والبدايل "
                    "الموجودة.",
     "parameters": {"type": "object", "properties": {
         "part_number": {"type": "string", "description": "رقم القطعة زي ما رجع من find_parts"}},
         "required": ["part_number"]}},
    {"name": "shop_numbers",
     "description": "أرقام المحل للموظفين: مبيعات النهارده/امبارح/الشهر، مصاريف النهارده، النواقص، الخزنة، "
                    "ملخص اليوم، مين حاضر ومين غايب. بيرجّع الرد أو إن الشخص مش مسموحله.",
     "parameters": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": _REPORTS}}, "required": ["kind"]}},
    {"name": "account_balance",
     "description": "حساب عميل آجل أو مورد بالاسم (للموظفين).",
     "parameters": {"type": "object", "properties": {
         "who": {"type": "string", "enum": ["customer", "vendor"]},
         "name": {"type": "string"}}, "required": ["who", "name"]}},
    {"name": "staff",
     "description": "موظفين المحل: الأسامي والوظيفة والقسم (من غير مرتبات). مين حاضر النهارده من shop_numbers.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "remember",
     "description": "احفظ حاجة عن الشخص اللي بتكلمه دلوقتي علشان تفتكرها المرة الجاية (جملة قصيرة).",
     "parameters": {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}},
    {"name": "find_invoices",
     "description": "فواتير المبيعات باسم العميل أو رقم موبايله أو رقم الفاتورة (للموظفين): التاريخ والإجمالي والمدفوع "
                    "والباقي وأهم القطع.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "do",
     "description": "نفّذ أمر على السيستم أو الروبوت بجملة زي ما الموظف بيقولها، والروبوت يكمل خطواته (بيراجع ويطلب "
                    "الرقم السري لأي فلوس). أمثلة: «اعمل فاتورة مبيعات»، «اعمل فاتورة مشتريات»، «سجل مصروف 200 بنزين»، "
                    "«حصّل من أحمد سعيد 500»، «رجّع فاتورة مبيعات رقم 12»، «ضيف 5 فلتر زيت للمخزون»، «اعمل عرض سعر». "
                    "(الصوت والأغاني: media.) استعملها أول ما حد يطلب يعمل حاجة؛ "
                    "اللي ترجعه قوله زي ما هو.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "shop_info",
     "description": "معلومات المحل اللي صاحبه كتبها: المواعيد، العنوان، التليفون، الدفع، الضمان، التوصيل، "
                    "المرتجعات، وأسامي الفروع.",
     "parameters": {"type": "object", "properties": {}}},
]}]
# 🧠 «مخ واحد»: أدوات بتعمل مسودات (صنف جديد، مخزون، بيع، شرا، مصروف) — robot/agent_tools.py
from . import agent_tools, shopkind  # noqa: E402

TOOLS[0]["functionDeclarations"].extend(agent_tools.DECLARATIONS)
# 🧠 (ج) «يشوف السيستم كله»: تقارير أي فترة/فرع، الفواتير، المشتريات، العملاء، حركة الصنف، النواقص، الآجل
#    المتأخر، البحث على جوجل، والصوت (تشغيل/وقف) — robot/agent_reads.py
from . import agent_reads  # noqa: E402

TOOLS[0]["functionDeclarations"].extend(agent_reads.DECLARATIONS)


def _product(part_number: str):
    from inventory.models import Product

    code = (part_number or "").strip()
    return Product.objects.filter(part_number__iexact=code, is_active=True).first() if code else None


def _part_row(product, branch) -> dict:
    from . import assistant, services
    from .pricing import safe_product_payload

    data = safe_product_payload(product, branch=branch)
    return {"name": data["name"], "part_number": data["part_number"],
            "price": services.spoken_price(data.get("retail_price") or 0) if data.get("retail_price") else "مش متسجل",
            "car": (getattr(product, "car_model", "") or "").strip(), "stock_here": data.get("stock", 0),
            "other_branches": [{"branch": name, "stock": qty} for name, qty in assistant.branch_counts(product, branch)]}


def _find_parts(device, query: str) -> dict:
    from . import memory, services

    query = (query or "").strip()
    if not query:
        return {"parts": []}
    product = services.find_product(query)
    choices = []
    if product is None:
        product, choices = services.match_part_in_sentence(query, car=memory.car(device))
    found = ([product] if product is not None else []) + [c for c in choices if c != product]
    return {"parts": [_part_row(p, device.branch) for p in found[:PARTS_SAID]]}


def _part_details(device, part_number: str) -> dict:
    from . import assistant, services
    from .brain import talk

    product = _product(part_number)
    if product is None:
        return {"found": False}
    row = _part_row(product, device.branch)
    months = int(getattr(product, "warranty_months", 0) or 0)
    row.update({
        "brand": (getattr(product, "brand", "") or "").strip() or "مش متسجلة",
        "condition": talk.CONDITIONS.get(getattr(product, "condition", "") or "", "مش متسجلة"),
        "warranty": talk.months(months) if months > 0 else "مش متسجل",
        "fits": talk.models_of(getattr(product, "chassis_compatibility", None), getattr(product, "car_model", ""))[:8],
        "shelf": services.shelf_location(product, device.branch) or "مش متسجل",
        "alternatives_here": [{"name": a.name, "part_number": a.part_number,
                               "price": services.spoken_price(a.retail_price or 0)}
                              for a in assistant.alternatives_here(product, device.branch, limit=3)],
    })
    return row


def _shop_numbers(device, employee, kind: str) -> dict:
    from . import assistant

    if kind not in _REPORTS:
        return {"error": "kind"}
    reply, payload = assistant.staff_answer(kind, device, employee)
    return {"answer": reply, "allowed": payload.get("action") != "denied"}


def _account_balance(device, employee, who: str, name: str) -> dict:
    from . import assistant

    kind = "vendor_balance" if who == "vendor" else "customer_balance"
    said = f"حساب {'المورد' if who == 'vendor' else 'العميل'} {(name or '').strip()}"
    reply, payload = assistant.staff_answer(kind, device, employee, said)
    return {"answer": reply, "allowed": payload.get("action") != "denied"}


def _staff() -> dict:
    from hr.models import Employee

    rows = Employee.objects.filter(is_active=True).select_related("user")[:40]
    return {"staff": [{"name": e.name, "job": (e.job_title or "").strip(), "department": (e.department or "").strip()}
                      for e in rows]}


def _shop_info(device) -> dict:
    from inventory.models import Branch

    from . import replies

    return {"replies": [{"topic": r["topic"], "answer": r["answer"]} for r in replies.for_branch(device.branch)],
            "branches": list(Branch.objects.values_list("name", flat=True)[:20])}


# ---------------------------------------------------------------------------
# Who's in front of it: remembered, and what's remembered about them
# ---------------------------------------------------------------------------

def _employee_key(employee) -> str:
    return f"robot:about:employee:{employee.pk}"


def person(device, employee=None) -> Optional[dict]:
    """The person the robot is talking to, and what it knows of them — an employee its camera
    knows, or the customer it greeted (robot/views/attendance.customer_greet) — or None."""
    from django.core.cache import cache

    from . import customers, memory

    if employee is not None:
        try:
            about = cache.get(_employee_key(employee)) or []
        except Exception:
            about = []
        return {"kind": "employee", "id": employee.pk, "name": getattr(employee, "name", "") or "", "about": about}
    cid = memory.recall(device).get("customer_id")
    if not cid:
        return None
    from inventory.models import Customer

    from .models import RobotCustomerFace

    customer = Customer.objects.filter(pk=cid).first()
    if customer is None:
        return None
    face = RobotCustomerFace.objects.filter(customer=customer).first()
    notes = dict(getattr(face, "notes", None) or {})
    part, _when = customers.last_purchase(customer)
    return {"kind": "customer", "id": customer.pk, "name": customer.name, "about": list(notes.get("about") or []),
            "visits": getattr(face, "visit_count", 0) or 0, "car": customers.favorite(notes, "car_models") or "",
            "last_bought": part or ""}


def _remember(who: Optional[dict], fact: str) -> dict:
    """A fact about the person in front, kept for next time: a customer's on their record
    (RobotCustomerFace.notes["about"]), an employee's for 90 days."""
    from django.core.cache import cache

    fact = " ".join(str(fact or "").split())[:ABOUT_LONGEST]
    if not who or not fact:
        return {"saved": False, "why": "مش عارف مين اللي بكلمه"}
    if any(ch.isdigit() for ch in fact) and len([c for c in fact if c.isdigit()]) >= 7:
        return {"saved": False, "why": "أرقام موبايلات وحاجات شخصية مبتتحفظش"}
    about = [a for a in (who.get("about") or []) if a != fact] + [fact]
    about = about[-ABOUT_MOST:]
    if who["kind"] == "employee":
        cache.set(f"robot:about:employee:{who['id']}", about, EMPLOYEE_ABOUT_S)
    else:
        from inventory.models import Customer

        from .models import RobotCustomerFace

        customer = Customer.objects.filter(pk=who["id"]).first()
        if customer is None:
            return {"saved": False}
        face, _ = RobotCustomerFace.objects.get_or_create(customer=customer)
        notes = dict(face.notes or {})
        notes["about"] = about
        face.notes = notes
        face.save(update_fields=["notes"])
    who["about"] = about
    return {"saved": True}


def _who_said(who: Optional[dict]) -> str:
    """The person, for the prompt."""
    if not who:
        return ""
    if who["kind"] == "employee":
        line = f"\nاللي بتكلمه دلوقتي: {who['name']}، من موظفين المحل."
    else:
        line = f"\nاللي بتكلمه دلوقتي: الزبون {who['name']}"
        if who.get("visits", 0) > 1:
            line += f"، زارنا قبل كده {who['visits']} مرات"
        if who.get("car"):
            line += f"، وعربيته غالباً {who['car']}"
        if who.get("last_bought"):
            line += f"، وآخر حاجة اشتراها {who['last_bought']}"
        line += ". ناديه باسمه أحياناً."
    if who.get("about"):
        line += " اللي فاكره عنه: " + "؛ ".join(who["about"]) + "."
    return line


def _find_invoices(device, employee, query: str) -> dict:
    from django.db.models import Q

    from inventory.models import SaleInvoice

    from .services import spoken_price

    if employee is None:
        return {"allowed": False, "say": "الفواتير للموظفين بس: قولي الرقم السري بتاعك الأول."}
    query = " ".join(str(query or "").split())[:60]
    if not query:
        return {"invoices": []}
    q = Q(customer__name__icontains=query) | Q(customer__phone__icontains=query) | Q(notes__icontains=query)
    if query.isdigit():
        q |= Q(pk=int(query))
    rows = []
    for inv in (SaleInvoice.objects.filter(q).select_related("customer").order_by("-date_created")[:5]):
        lines = [str(getattr(line.product, "name", "") or "") for line in inv.items.all()[:3]] \
            if hasattr(inv, "items") else []
        rest = (inv.total_amount or 0) - (inv.paid_amount or 0)
        rows.append({"number": inv.pk, "customer": inv.customer_display_name, "date": inv.date_created.date().isoformat(),
                     "total": spoken_price(inv.total_amount or 0), "paid": spoken_price(inv.paid_amount or 0),
                     "left": spoken_price(rest) if rest > 0 else "", "return": inv.is_return, "parts": lines})
    return {"invoices": rows}


_ACTING = threading.local()


def _do(device, employee, command: str) -> dict:
    """A command said the way staff say it, run through the robot's own steps (robot/views/
    conversation._handle_voice: the wizard, entries, media) — the PIN and the read-back as ever."""
    from robot import views

    command = " ".join(str(command or "").split())[:200]
    if not command or getattr(_ACTING, "busy", False):
        return {"error": "no command"}
    _ACTING.busy = True
    try:
        intent, reply, payload = views._handle_voice(command, device, employee, "ar",
                                                     caps=getattr(_ACTING, "caps", frozenset()))
    finally:
        _ACTING.busy = False
    _ACTING.done = (intent, reply, payload)
    return {"said": reply}


def _draft_waiting(device) -> str:
    """The draft waiting for «أيوه», for a correction to be drafted again."""
    from . import entries

    pending = entries.pending_for(device)
    if pending is None:
        return ""
    return (f"\nفيه مسودة مستنية «أيوه»: {pending.summary}. البيانات: "
            f"{json.dumps({k: v for k, v in pending.data.items() if k not in ('confirm', 'by')}, ensure_ascii=False)[:600]}")


def note_caps(caps) -> None:
    """What the robot asking can do (media on «مخ موس»): for `do`."""
    _ACTING.caps = frozenset(caps or ())
    _ACTING.done = None


def take_trace() -> list:
    """The tools the last answer called (name, args, result) — a lesson for our model."""
    trace, _ACTING.trace = getattr(_ACTING, "trace", []) or [], []
    return trace


def take_plan():
    """(tool, args) of the draft the last answer made, or None."""
    plan, _ACTING.plan = getattr(_ACTING, "plan", None), None
    return plan


def take_done():
    """(intent, reply, payload) of a `do` the last answer ran — what the caller answers with — or None."""
    done, _ACTING.done = getattr(_ACTING, "done", None), None
    return done


def _replay(name: str, args: dict) -> str:
    """What's done after the PIN: the sentence, and — heard from the voice — what it became (the
    ears' words alone can be wrong: «سجل مصروف ٢٠٠ بنزين» written «سجل مصروف مية بنزين»)."""
    said = getattr(_ACTING, "said", "") or ""
    if not getattr(_ACTING, "voice", False):
        return said
    meant = json.dumps(dict(args or {}), ensure_ascii=False, default=str)[:300 - len(said) - 30]
    return f"{said} (اللي اتفهم من الصوت: {name} {meant})"


def call(name: str, args: dict, device, employee, who: Optional[dict] = None) -> dict:
    """One tool, as Gemini asked for it — its result, or what went wrong (never an exception)."""
    if getattr(_ACTING, "exam", False):
        from . import exam
        if name in exam.WRITES:             # 🎯 the nightly exam (robot/exam.py): graded, never done
            return {"ok": True, "said": "تمام (امتحان: متنفذش)"}
    try:
        if name == "remember":
            return _remember(who, str(args.get("fact") or ""))
        if name == "find_parts":
            return _find_parts(device, str(args.get("query") or ""))
        if name == "part_details":
            return _part_details(device, str(args.get("part_number") or ""))
        if name == "shop_numbers":
            return _shop_numbers(device, employee, str(args.get("kind") or ""))
        if name == "account_balance":
            return _account_balance(device, employee, str(args.get("who") or ""), str(args.get("name") or ""))
        if name == "staff":
            return _staff()
        if name == "shop_info":
            return _shop_info(device)
        if name == "find_invoices":
            return _find_invoices(device, employee, str(args.get("query") or ""))
        if name == "do":
            return _do(device, employee, str(args.get("command") or ""))
        if name == "media":
            reply, payload = agent_reads.media(args or {}, employee, getattr(_ACTING, "caps", frozenset()))
            if not reply:
                return {"error": "action: play / stop / louder / quieter"}
            _ACTING.done = ("command", reply, payload)        # the brain plays it (speech.py: X-Robot-Media)
            return {"said": reply}
        if name in agent_reads.NAMES:
            return agent_reads.call(name, args or {}, device, employee)
        from . import ambassador
        if name in ambassador.NAMES:                  # 🤝 «موس سفيرنا»: Mouss Tec's facts, a lead saved
            return ambassador.call(name, args or {}, device)
        if name in agent_tools.NAMES:
            try:
                got = agent_tools.call(name, args, device, employee)
            except agent_tools.NeedsPin:
                # مش معروف مين: الرقم السري الأول، والجملة نفسها بتتنفذ بعده (robot/wizard.hold)
                from . import wizard
                held = wizard.hold(_replay(name, args), device, agent=True)
                if held is None:
                    return {"error": "الرقم السري مقفول دلوقتي — اتقال غلط كذا مرة."}
                _ACTING.done = ("command",) + held
                return {"said": held[0]}
            if got.get("say"):                  # a draft: read back word for word, «أيوه» records it
                _ACTING.done = ("command", got["say"], {"action": "entry_confirm", "by": "agent", "tool": name})
                _ACTING.plan = (name, dict(args))   # 🎓 what this request became (robot/understand.learned_plan)
            return got
    except Exception:                       # a tool that broke says so; the answer goes on
        logger.warning("robot agent: tool %s failed", name, exc_info=True)
        return {"error": "failed"}
    return {"error": "unknown tool"}


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------

def _models() -> list:
    """🧠 (ب) The strongest flash that answers — never the lite one (fast, but it doesn't think: it
    was first for the brain, and the brain answered wrong). ROBOT_AGENT_MODEL first, if set."""
    import os

    from . import audio

    from . import hq

    first = os.getenv("ROBOT_AGENT_MODEL", "").strip() or str(hq.setting("agent_model")).strip()   # 🧠 HQ's pick
    order = [m for m in audio._models_in_order() if "lite" not in m]
    return ([first] if first else []) + [m for m in order if m != first]


def tools_here() -> list:
    """The brain's tools — and, on HQ's own robot, «موس سفيرنا»'s (robot/ambassador.py)."""
    from . import ambassador

    if not ambassador.on():
        return TOOLS
    return [{"functionDeclarations": list(TOOLS[0]["functionDeclarations"]) + ambassador.DECLARATIONS}]


def _ask(contents: list, system: str, timeout: float, tools: Optional[list] = None) -> Optional[dict]:
    """Gemini's next turn (its content: text, or the tools it calls), or None."""
    import requests

    from . import audio

    base = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents, "tools": tools or TOOLS}
    started = time.monotonic()
    for model in _models()[:2]:
        left = timeout - (time.monotonic() - started)
        if left < 1:
            break
        # thinking: «low» (Gemini 3) → a budget (2.5) → none — the first a model takes, kept for it
        resp = None
        for at in range(_THINKS.get(model, 0), len(_THINKING)):
            config = {"temperature": 0.4, "maxOutputTokens": 4096}
            if _THINKING[at] is not None:
                config["thinkingConfig"] = _THINKING[at]
            try:
                resp = audio._post(audio._GEMINI_URL.format(model=model), params={"key": audio.gemini_key()},
                                   json={**base, "generationConfig": config}, timeout=left)
            except requests.RequestException as exc:
                logger.warning("robot agent: %s didn't answer: %s", model, exc)
                resp = None
                break
            if resp.status_code == 400 and "think" in resp.text.lower() and at + 1 < len(_THINKING):
                continue
            _THINKS[model] = at
            break
        if resp is None or resp.status_code != 200:
            if resp is not None:
                logger.warning("robot agent: %s answered %s: %s", model, resp.status_code, resp.text[:200])
            continue
        try:
            data = resp.json()
            audio.note_usage("agent", model, data)
            return data["candidates"][0]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    return None


def system_for(device, employee, who: Optional[dict], *, lang: str = "ar", context: str = "", facts: str = "",
               live: bool = False) -> str:
    """What the brain is told before anything's said: who it is, the shop, the person, its tools' rules, what's
    waiting, the shop's alerts — for one answer here, or a whole Gemini Live session (robot/gemini_live.py)."""
    from . import region
    from .services.ai import _AI_ENGLISH, _shop_and_time

    filled = _shop_and_time()
    branch = getattr(device.branch, "name", "") or ""
    # 🌍 البلد ولهجتها من دولة المحل (robot/region.py): محل في دبي مكانش يتقال له «إنت في مصر»
    system = shopkind.fit(PROMPT.format(robot=(getattr(device, "wake_name", "") or "موس").strip(), shop=filled["shop"],
                                        now=filled["now"].strip(), branch=f" وانت في فرع {branch}." if branch else "",
                                        country=region.here()["name_ar"], dialect=region.dialect()),
                          device)
    system += region.LIVE_LANGUAGES if live else region.LANGUAGES
    from . import ambassador, hq
    system += hq.instructions()                     # 🧠 the super admin's word, for every robot and this company
    if not context and ambassador.on():
        system += ambassador.prompt()               # 🤝 «موس سفيرنا»: the face of Mouss Tec itself
    system += _who_said(who)
    if not context:
        system += agent_tools.PROMPT + agent_reads.PROMPT + _draft_waiting(device)
        from . import alerts, wizard
        if employee is not None or wizard.known_staff(device) is not None:
            system += alerts.brief(device)          # 📣 (د) اللي محتاج يتعمل: الآجل المتأخر، اللي خلص، فاتورة بخسارة
    if context:
        system += "\n" + context
    if facts:
        system += "\nالقطعة اللي الزبون بيتكلم عنها دلوقتي:\n" + facts
    if lang == "en":
        system += _AI_ENGLISH
    return system


def answer(device, employee, said: str, lang: str = "ar", *, history=(), facts: str = "",
           longest: int = LONGEST, context: str = "", voice: bytes = b"") -> str:
    """What the robot says to `said`, from the system's own data — '' when Gemini can't (the
    caller falls back to services.ai_reply). `context`: who wrote it when it isn't the person in
    front of the robot (a comment on the shop's Facebook live — robot/fblive.py): nobody's memory
    is used or kept for it. `voice`: the recording itself (🧠 (أ) «المخ بيسمع بنفسه»): Gemini hears what
    was said, not only what the robot's ears wrote of it — Vosk wrote «فلتر هوا» for «فلتر هوا F30»,
    «شغل لي ام كلثوم» as «شغل الكلثوم»."""
    from . import language, services
    from .pricing import redact
    from .services.ai import invented_price

    said = (said or "").strip()
    if not said or not enabled():
        return ""
    _ACTING.said = said
    _ACTING.voice = bool(voice)
    _ACTING.trace = []
    who = None if context else person(device, employee)
    system = system_for(device, employee, who, lang=lang, context=context, facts=facts)
    tools = tools_here()
    if tools is not TOOLS:
        from .ambassador import LONGEST as INTRO
        longest = max(longest, INTRO)                 # 🤝 السفير بيعرّف نفسه ويعرض: أطول من رد محل
    contents = []
    for before, replied in list(history or [])[-4:]:
        contents += [{"role": "user", "parts": [{"text": str(before)[:200]}]},
                     {"role": "model", "parts": [{"text": str(replied)[:300]}]}]
    if voice:
        import base64

        from . import audio
        contents.append({"role": "user", "parts": [
            {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(audio.as_pcm_wav(voice)).decode("ascii")}},
            {"text": f"(ده الصوت. ودان الجهاز كتبت: «{said[:300]}» — ممكن تكون غلط، الصوت هو الأصل.)"}]})
    else:
        contents.append({"role": "user", "parts": [{"text": said[:500]}]})
    seen = [said, facts]                    # what a price said may come from
    started = time.monotonic()
    reply = ""
    for _step in range(STEPS):
        left = BUDGET_S - (time.monotonic() - started)
        if left < 1:
            break
        content = _ask(contents, system, min(TIMEOUT_S, left), tools)
        if not content:
            break
        parts = content.get("parts") or []
        calls = [p["functionCall"] for p in parts if isinstance(p, dict) and p.get("functionCall")]
        if not calls:
            reply = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought"))
            break
        contents.append({"role": "model", "parts": parts})
        results = []
        for fc in calls:
            got = call(str(fc.get("name") or ""), fc.get("args") or {}, device, employee, who)
            seen.append(json.dumps(got, ensure_ascii=False))
            # 🎓 درس لموديلنا: الأداة اللي اتنادت وبإيه ورجّعت إيه (robot/understand.keep_agent_turn)
            _ACTING.trace = getattr(_ACTING, "trace", []) + [
                {"name": str(fc.get("name") or ""), "args": fc.get("args") or {},
                 "result": json.dumps(got, ensure_ascii=False, default=str)[:1500]}]
            answered = {"name": fc.get("name"), "response": got}
            if fc.get("id"):                # Gemini 3 pairs each answer with its call
                answered["id"] = fc["id"]
            results.append({"functionResponse": answered})
        if getattr(_ACTING, "done", None):          # a command ran: its own steps answer, word for word
            return _ACTING.done[1]
        contents.append({"role": "user", "parts": results})
    reply = " ".join(reply.replace("*", " ").split())
    if not reply:
        return ""
    if lang != "en" and language.detect(reply) == "en":
        return ""
    reply = redact(reply[:longest])
    if invented_price(reply, "\n".join(seen)):
        logger.warning("robot agent: dropped an answer with a price no tool gave")
        return ""
    services.logger.info("robot agent: answered in %.1f s", time.monotonic() - started)
    return reply
