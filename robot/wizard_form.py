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

# الخطوات اللي الفورم بيتملى فيها (إضافة صنف للمخزون)
STEPS = frozenset({"item", "choose", "new_ok", "stock_which", "new_number", "new_price", "new_cost",
                   "stock_qty", "confirm"})


def form_of(state: dict) -> dict:
    """اللي اتقال لحد دلوقتي من الفورم — لـ Gemini يشوفه."""
    pending = state.get("pending") or {}
    if state.get("kind") != "stock" or state.get("step") not in STEPS:
        return {}
    form = {"name": pending.get("name") or "", "existing_part": bool(pending.get("product_id"))}
    for k in ("part_number", "retail", "cost", "quantity"):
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
    elif not pending.get("quantity"):
        ask = ("stock_qty", "وهتضيف كام حتة؟", "wizard_qty")
    if ask is None:
        return wizard._stock_confirm(device, state, pending)
    step, reply, action = ask
    state["step"] = step
    wizard._put(device, state)
    return reply, {"action": action, "form": True}
