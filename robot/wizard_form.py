"""📝 فورم الصنف اللي بيتضاف للمخزون بالصوت — «مخ الفهم» بيملاه، والكود بيتأكد ويسجّل.

قبل كده الروبوت كان ماشي خطوة خطوة (الاسم ← الرقم ← سعر البيع ← الشرا ← العدد) وأي كلام برا الترتيب
بيلخبطه: «عدّل الاسم خليه تابلوه E60 اسود» عند «أسجله؟» كانت بتبدأ من الأول، و«البيع 5000 والشرا 1500»
مرة واحدة مكانتش بتتفهم. دلوقتي Gemini بيشوف الفورم كله (robot/wizard.context ← "form") ويرجّع أي خانة
اتقالت أو اتصححت في أي جملة (Meaning.fields)، وده بيتملى هنا، والروبوت بيسأل على أول خانة ناقصة بس.

الكود لسه هو اللي بيقرر: الأرقام بتتراجع (robot/understand.clean_fields)، والصلاحية والرقم السري زي ما هم،
ومفيش حاجة بتتسجل غير بعد «أيوه» على القراءة الكاملة (wizard._stock_confirm).
"""

from __future__ import annotations

from decimal import Decimal

from . import shopkind

# الخطوات اللي الفورم بيتملى فيها (إضافة صنف للمخزون)
STEPS = frozenset({"item", "choose", "new_ok", "stock_which", "new_number", "new_price", "new_cost",
                   "new_car", "new_condition", "stock_qty", "confirm"})

# الحالة: زي Product.CONDITION_CHOICES
CONDITIONS = {"new": "جديد", "used": "استيراد", "core": "تالف للتجديد"}
_CONDITION_WORDS = (("core", ("تالف", "تالفه", "تجديد", "للتجديد", "كور")),
                    ("used", ("استيراد", "استراد", "مستورد", "تقطيع", "مستعمل", "استعمال", "امبورت")),
                    ("new", ("جديد", "جديده", "زيرو", "اوريجينال", "اصلي", "وكاله")))


def form_of(state: dict) -> dict:
    """اللي اتقال لحد دلوقتي من الفورم — لـ Gemini يشوفه."""
    pending = state.get("pending") or {}
    if state.get("kind") != "stock" or state.get("step") not in STEPS:
        return {}
    form = {"name": pending.get("name") or "", "existing_part": bool(pending.get("product_id"))}
    for k in ("part_number", "retail", "cost", "car_model", "condition", "quantity"):
        if pending.get(k) not in (None, ""):
            form[k] = pending[k]
    return form


def fill(device, fields: dict, via: str = "robot"):
    """الخانات اللي اتقالت في الجملة بتتحط في الفورم، والرد هو السؤال عن أول خانة ناقصة
    (أو القراءة الكاملة لـ «أسجله؟») — (reply, payload)، أو None لو مفيش فورم أو مفيش خانة اتحطت."""
    from . import wizard

    state = wizard._get(device)
    if (not fields or not state or state.get("via", "robot") != via or state.get("kind") != "stock"
            or not state.get("employee_id") or state.get("step") not in STEPS):
        return None
    pending = state.get("pending") or {}
    existing = bool(pending.get("product_id"))
    if not pending and not (state.get("new") or fields.get("name")):
        return None                                   # (no part yet, and none named: the rules look it up)
    changed = False
    if fields.get("name") and not existing:
        name = wizard._as_named(wizard._clean_name(fields["name"]))[:200]
        if name and not wizard._not_a_name(name):
            pending["name"], changed = name, True
    if not existing:
        if "part_number" in fields:
            pending["part_number"], changed = fields["part_number"], True
        for k in ("retail", "cost"):
            if k in fields:
                pending[k], changed = str(Decimal(str(fields[k])).quantize(Decimal("0.01"))), True
        if fields.get("car_model"):
            pending["car_model"], changed = fields["car_model"][:100], True
        if fields.get("condition") in CONDITIONS:
            pending["condition"], changed = fields["condition"], True
    if fields.get("quantity"):
        pending["quantity"], changed = int(fields["quantity"]), True
    if not changed:
        return None
    pending.setdefault("product_id", None)
    state["pending"] = pending
    state.pop("choices", None)
    return next_question(device, state)


def next_question(device, state: dict):
    from . import wizard

    pending = state["pending"]
    ask = None
    if not pending.get("name"):
        ask = ("item", "تمام، صنف جديد. اسمه إيه؟", "wizard_item")
        state["new"] = True
    elif not pending.get("product_id") and "part_number" not in pending:
        ask = ("new_number", f"تمام، صنف جديد اسمه {pending['name']}. رقم القطعة إيه؟ ولو مش عارفه قول «مفيش».",
               "wizard_new_number")
    elif not pending.get("product_id") and not pending.get("retail"):
        ask = ("new_price", "سعر البيع كام؟", "wizard_new_price")
    elif not pending.get("product_id") and "cost" not in pending:
        ask = ("new_cost", "واشتريت الحتة بكام؟ ولو مش عارف قول «مش عارف».", "wizard_new_cost")
    elif (not pending.get("product_id") and not pending.get("car_model") and shopkind.asks("car_model", device)
          and not _car_in_name(pending)):
        ask = ("new_car", "بتركب على أنهي عربية؟ قول الشاسيه زي E60 أو F30، ولو أكتر من واحدة قولهم، "
                          "ولو مش عارف قول «مفيش».", "wizard_new_car")
    elif (not pending.get("product_id") and pending.get("condition") not in CONDITIONS
          and shopkind.asks("condition", device)):
        ask = ("new_condition", "جديد ولا استيراد؟", "wizard_new_condition")
    elif not pending.get("quantity"):
        ask = ("stock_qty", "وهتضيف كام حتة؟", "wizard_qty")
    if ask is None:
        return wizard._stock_confirm(device, state, pending)
    step, reply, action = ask
    state["step"] = step
    wizard._put(device, state)
    return reply, {"action": action, "form": True}


def _car_in_name(pending: dict) -> bool:
    """«تابلوه E60 اسود»: العربية في الاسم — بتتكتب لوحدها ومش بتتسأل."""
    from .brain import talk

    models = talk.models_said(pending.get("name") or "")
    if models:
        pending["car_model"] = " ".join(dict.fromkeys(models))[:100]
    return bool(models)


def on_car(text, device, state, employee):
    """«بتركب على أنهي عربية؟»"""
    from . import wizard
    from .brain import talk

    said = wizard._said(text)
    models = talk.models_said(wizard._as_named(said))
    if models:
        state["pending"]["car_model"] = " ".join(dict.fromkeys(models))[:100]
    elif said.split() and said.split()[0] in wizard._NO_NUMBER:
        state["pending"]["car_model"] = "—"
    elif said:
        state["pending"]["car_model"] = wizard._clean_name(text)[:100]      # «بي ام سيريز 5»: as said
    else:
        return "بتركب على أنهي عربية؟", {"action": "wizard_new_car"}
    return next_question(device, state)


def on_condition(text, device, state, employee):
    """«جديد ولا استيراد؟»"""
    from . import wizard

    words = set(wizard._said(text).split())
    for value, said in _CONDITION_WORDS:
        if words & set(said):
            state["pending"]["condition"] = value
            return next_question(device, state)
    return "جديد ولا استيراد؟ ولو تالف للتجديد قول «تالف».", {"action": "wizard_new_condition"}


def on_drop_ok(text, device, state, employee):
    """«عندك N أصناف لسه متسجلوش. ألغيهم كلهم؟» — «لا سجلهم» سجلهم، مش ضاعوا."""
    from . import wizard
    from .brain import talk

    if talk.just_yes(text) or set(wizard._said(text).split()) & {"الغي", "الغيهم", "امسح", "امسحهم"}:
        wizard._end(device)
        return "ماشي، لغيت ومسجلتش حاجة.", {"action": "wizard_cancelled"}
    return wizard._payment_question(device, state)
