"""robot/agent_tools.py — «🧠 مخ واحد»: أدوات المخ اللي بتعمل (مش بتقرا بس).

قبل كده المخ بأدوات (robot/agent.py) كان بيقرا السيستم بس، والتسجيل كان في مكينة خطوات مكتوبة بإيدينا
(robot/wizard.py): اسم ← رقم ← سعر ← … بترتيب ثابت، وأي كلام برا الترتيب بيلخبطها. دلوقتي المخ هو اللي
بيدير الكلام كله — بيسأل على الناقص، بيتناقش، بيصلّح لما تقوله «لا مش كده» — والأدوات دي بتعمل **مسودة**:

* كل أداة بتراجع (الصلاحية، الصنف موجود؟، المخزون كفاية؟، الأسعار منطقية؟) وترجّع اللي ناقص أو الغلط
  بكلام واضح، والمخ يسأل عليه؛
* لو كله تمام: طلب مستني (entries.ask بـ confirm) والروبوت بيقرا المسودة كاملة و«أسجله؟» — ومفيش حاجة
  بتتسجل غير بعد «أيوه» (entries.answer → record، بقواعد السيستم نفسها: المخزون، الخزنة، القيود)؛
* تصحيح بعد المسودة («لا السعر 600») ⇒ المخ بيعمل مسودة جديدة مكانها؛
* مين: الموظف اللي الكاميرا شايفاه أو اللي قال رقمه السري — مش معروف ⇒ الرقم السري بيتسأل والجملة بتتنفذ بعده.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db.models import Q

CONDITIONS = {"new": "جديد", "used": "استيراد", "core": "تالف للتجديد"}

_PART_ITEM = {"type": "object", "properties": {
    "part_number": {"type": "string", "description": "رقم القطعة زي ما رجع من find_parts"},
    "quantity": {"type": "integer"},
    "price": {"type": "number", "description": "سعر الحتة لو اتقال (بيع أو شرا)، غير كده سيبه"}},
    "required": ["part_number", "quantity"]}
_BRANCH = {"type": "string", "description": "اسم الفرع لو اتقال، غير كده سيبه (فرع الروبوت)"}

DECLARATIONS = [
    {"name": "branches",
     "description": "أسامي الفروع (علشان تسأل أو تتأكد من الفرع).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "draft_new_part",
     "description": "مسودة صنف جديد مش موجود في السيستم + الحتت اللي هتتضاف منه للمخزون. لازم: الاسم، سعر البيع، "
                    "العدد، العربية (car_model) والحالة (condition). اسأل عليهم لو ناقصين، ورقم القطعة وسعر الشرا "
                    "لو معروفين. الأداة بترجّع missing لو حاجة ناقصة، أو المسودة والروبوت بيسأل «أسجله؟».",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}, "part_number": {"type": "string", "description": "\"\" لو مفيش"},
         "retail": {"type": "number"}, "cost": {"type": "number", "description": "0 لو مش معروف"},
         "car_model": {"type": "string", "description": "الشاسيهات زي E60 F30، أو «—» لو مش معروفة"},
         "condition": {"type": "string", "enum": list(CONDITIONS)},
         "quantity": {"type": "integer"}, "branch": _BRANCH},
         "required": ["name"]}},
    {"name": "draft_add_stock",
     "description": "مسودة إضافة حتت لصنف موجود في المخزون (من find_parts). من غير فلوس.",
     "parameters": {"type": "object", "properties": {
         "items": {"type": "array", "items": _PART_ITEM}, "branch": _BRANCH}, "required": ["items"]}},
    {"name": "draft_sale",
     "description": "مسودة فاتورة بيع. customer: اسم العميل المتسجل (للآجل لازم) أو اسم زبون نقدي أو فاضي. "
                    "credit: آجل؟ price: سعر مختلف عن سعر البيع (للمدير بس).",
     "parameters": {"type": "object", "properties": {
         "items": {"type": "array", "items": _PART_ITEM}, "customer": {"type": "string"},
         "credit": {"type": "boolean"}, "branch": _BRANCH}, "required": ["items"]}},
    {"name": "draft_purchase",
     "description": "مسودة فاتورة مشتريات من مورد: لكل صنف العدد وسعر شرا الحتة (price). cash: كاش ولا آجل على المورد.",
     "parameters": {"type": "object", "properties": {
         "vendor": {"type": "string"}, "items": {"type": "array", "items": _PART_ITEM},
         "cash": {"type": "boolean"}, "branch": _BRANCH}, "required": ["vendor", "items"]}},
    {"name": "draft_expense",
     "description": "مسودة مصروف من خزنة الفرع: المبلغ وعلى إيه.",
     "parameters": {"type": "object", "properties": {
         "amount": {"type": "number"}, "description": {"type": "string"}, "branch": _BRANCH},
         "required": ["amount", "description"]}},
]
NAMES = frozenset(d["name"] for d in DECLARATIONS)

PROMPT = """
— إنت كمان بتعمل شغل السيستم للموظفين بأدوات draft_*: صنف جديد، إضافة مخزون، فاتورة بيع، فاتورة مشتريات، مصروف.
  (التحصيل والدفع للموردين والسلف والتحويل والمرتجع وعرض السعر: بأداة do بجملة زي «حصّل من أحمد 500».)
  • اجمع اللي الأداة محتاجاه من الكلام كله — الموظف ممكن يقول كذا حاجة مرة واحدة أو يرجع يصحح أي حاجة في أي وقت.
  • اسأل على حاجة واحدة بس في كل مرة، بسؤال قصير («اسمه إيه؟»، «بيبيعه بكام؟») — مش كل الناقص مرة واحدة
    (الرد بيتقال بصوت ولازم يبقى قصير). متسألش على حاجة اتقالت. لو قال «مش عارف» لحاجة مش لازمة، كمّل.
  • دوّر بـ find_parts الأول: لو الصنف موجود يبقى draft_add_stock مش draft_new_part.
  • لما الأداة ترجّع draft، قول say زي ما هو بالظبط. لو رجّعت missing أو error، اسأل أو اشرح بكلامك.
  • بعد المسودة لو صحح حاجة («لا السعر 600»، «اسمه كذا»)، اعمل المسودة تاني بالتصحيح.
  • متقولش أبداً «اتسجل» — التسجيل بيحصل بس لما الموظف يقول «أيوه» على المسودة.
"""


class NeedsPin(Exception):
    """The person isn't known: their PIN first (robot/wizard.hold), then what they said is done."""


def _staff(device, employee, action: str):
    from . import permissions, wizard

    staff = employee or wizard.known_staff(device)
    if staff is None:
        raise NeedsPin()
    if not permissions.employee_can(staff, action):
        return staff, {"error": permissions.denial_message(action)}
    return staff, None


def _branch(device, said: str):
    from . import entries

    if not (said or "").strip():
        return device.branch, None
    found = entries.match_branch(said, entries.all_branches(), device.branch)
    if found is None:
        return None, {"error": f"مفيش فرع اسمه «{said}».", "branches": [b.name for b in entries.all_branches()]}
    return found, None


def _money(value):
    try:
        out = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return out if out.is_finite() else None


def _part(part_number: str):
    from inventory.models import Product

    pn = (part_number or "").strip()
    return Product.objects.filter(Q(part_number__iexact=pn) | Q(barcode=pn)).first() if pn else None


def _draft(device, staff, *, kind, data, summary, amount, branch, say) -> dict:
    from . import entries

    entries.ask(device, kind=kind, data={**data, "confirm": True, "branch_id": branch.pk, "by": "agent"},
                summary=summary, amount=amount, employee=staff, confirm=True)
    where = "" if branch == device.branch else f" على فرع {branch.name}"
    return {"draft": summary, "say": f"{say}{where}. أسجله؟ قول «أيوه» أو صحّح اللي عايزه."}


def _lines(items, *, price_key: str):
    """[(product, qty, price|None)] or an error dict."""
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        product = _part(str(item.get("part_number") or ""))
        if product is None:
            return {"error": f"مفيش صنف رقمه {item.get('part_number')}. دوّر بـ find_parts الأول."}
        try:
            qty = int(item.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0
        if not 1 <= qty <= 9999:
            return {"missing": [f"عدد {product.name}"]}
        price = _money(item.get("price")) if item.get("price") not in (None, "", 0) else None
        out.append((product, qty, price))
    if not out:
        return {"missing": ["الأصناف"]}
    return out


def _count(qty: int, name: str) -> str:
    from .brain.knowledge import pieces

    return f"{pieces(qty)} {name}"


def call(name: str, args: dict, device, employee) -> dict:
    from . import entries, services

    if name == "branches":
        return {"branches": [b.name for b in entries.all_branches()], "here": getattr(device.branch, "name", "")}
    action = {"draft_new_part": "intake", "draft_add_stock": "intake", "draft_sale": "sale",
              "draft_purchase": "purchase", "draft_expense": "expense"}[name]
    staff, refused = _staff(device, employee, action)
    if refused:
        return refused
    branch, bad = _branch(device, str(args.get("branch") or ""))
    if bad:
        return bad

    if name == "draft_new_part":
        from .wizard_names import _clean_name

        item = {"name": _clean_name(str(args.get("name") or ""))[:200]}
        missing = []
        if len(item["name"]) < 2:
            missing.append("اسم الصنف")
        retail = _money(args.get("retail"))
        if not retail or retail <= 0:
            missing.append("سعر البيع")
        cost = _money(args.get("cost")) or Decimal("0")
        from . import shopkind

        car = " ".join(str(args.get("car_model") or "").split())[:100]
        if not car and shopkind.asks("car_model", device):
            missing.append("بيركب على أنهي عربية")
        if args.get("condition") not in CONDITIONS:
            if shopkind.asks("condition", device):
                missing.append("جديد ولا استيراد")
            else:
                args = {**args, "condition": "new"}       # (سوبر ماركت، صيدلية…: كله جديد)
        try:
            qty = int(args.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0
        if not 1 <= qty <= 9999:
            missing.append("العدد")
        if missing:
            return {"missing": missing}
        number = "".join(ch for ch in str(args.get("part_number") or "") if ch.isalnum()).upper()[:100]
        existing = _part(number) if number else None
        if existing is not None:
            return {"error": f"الرقم ده بتاع صنف موجود: {existing.name}. استعمل draft_add_stock.",
                    "part_number": existing.part_number}
        line = {"product_id": None, "name": item["name"], "part_number": number, "retail": str(retail),
                "cost": str(cost), "car_model": car or "—", "condition": args["condition"], "quantity": qty}
        said = (f"صنف جديد: {item['name']}" + (f"، رقمه {number}" if number else "")
                + f"، سعر البيع {services.spoken_price(retail)}"
                + (f"، والشرا {services.spoken_price(cost)}" if cost > 0 else "")
                + (f"، بيركب على {car}" if car and car != "—" and car not in item["name"] else "")
                + (f"، {CONDITIONS[args['condition']]}" if shopkind.asks("condition", device) else "")
                + f"، {_count(qty, '')}".rstrip())
        if cost > retail:
            said += ". خلي بالك: الشرا أغلى من البيع"
        return _draft(device, staff, kind="stock", data={"lines": [line]}, amount=0, branch=branch, say=said,
                      summary=f"إضافة للمخزون: {qty} {item['name']} (صنف جديد)")

    if name == "draft_expense":
        amount = _money(args.get("amount"))
        about = " ".join(str(args.get("description") or "").split())[:200]
        if not amount or amount <= 0 or not about:
            return {"missing": [x for x, bad in (("المبلغ", not amount or amount <= 0), ("المصروف ده على إيه", not about))
                                if bad]}
        category, salaries = entries.expense_category(about)
        if salaries:
            return {"error": "المرتبات بتتصرف بأداة do: «اصرف مرتبات الشهر ده»."}
        return _draft(device, staff, kind="expense", amount=amount, branch=branch,
                      data={"amount": str(amount), "description": about, "category_id": getattr(category, "pk", None)},
                      summary=f"مصروف {services.spoken_price(amount)} على {about}",
                      say=f"مصروف {services.spoken_price(amount)} على {about} من خزنة الفرع")

    lines = _lines(args.get("items"), price_key="price")
    if isinstance(lines, dict):
        return lines

    if name == "draft_add_stock":
        data = [{"product_id": p.pk, "name": p.name, "quantity": q} for p, q, _price in lines]
        said = " و".join(_count(q, p.name) for p, q, _price in lines)
        return _draft(device, staff, kind="stock", data={"lines": data}, amount=0, branch=branch,
                      summary=f"إضافة للمخزون: {' و'.join(f'{q} {p.name}' for p, q, _ in lines)}",
                      say=f"أزود {said} للمخزون")

    if name == "draft_purchase":
        vendor = entries.find_vendor(str(args.get("vendor") or ""))
        if vendor is None:
            return {"error": f"مفيش مورد اسمه «{args.get('vendor')}» في السيستم."}
        no_cost = [p.name for p, _q, price in lines if not price]
        if no_cost:
            return {"missing": [f"سعر شرا {n}" for n in no_cost]}
        total = sum((price * q for _p, q, price in lines), Decimal("0"))
        cash = bool(args.get("cash", True))
        said = " و".join(f"{_count(q, p.name)} بـ {services.spoken_price(price)} الحتة" for p, q, price in lines)
        return _draft(device, staff, kind="purchase", amount=total, branch=branch,
                      data={"lines": [{"product_id": p.pk, "quantity": q, "unit_cost": str(price)} for p, q, price in lines],
                            "vendor_id": vendor.pk, "cash": cash},
                      summary=f"شراء من {vendor.name} بإجمالي {services.spoken_price(total)}",
                      say=f"شراء من {vendor.name}: {said}، الإجمالي {services.spoken_price(total)} "
                          + ("كاش" if cash else "آجل على المورد"))

    # draft_sale
    from . import permissions

    credit = bool(args.get("credit"))
    who = " ".join(str(args.get("customer") or "").split())[:120]
    customer, many = entries.find_customer(who) if who else (None, 0)
    if credit and customer is None:
        return {"error": "الآجل لازم على عميل متسجل باسمه." + (f" فيه {many} عملاء بالاسم ده: قول الاسم كامل." if many > 1 else "")}
    out, total, changed = [], Decimal("0"), []
    for product, qty, price in lines:
        retail = _money(product.retail_price) or Decimal("0")
        if retail <= 0 and not price:
            return {"error": f"سعر {product.name} مش متسجل."}
        unit = price or retail
        if price and price != retail:
            if not permissions.employee_can(staff, "sale_price"):
                return {"error": f"تغيير السعر للمدير بس. سعر {product.name} {services.spoken_price(retail)}."}
            changed.append(product.name)
        row = {"product_id": product.pk, "quantity": qty, "unit_price": str(unit), "name": product.name}
        if price and price != retail:
            row["list_price"] = str(retail)
        out.append(row)
        total += unit * qty
    said = " و".join(f"{_count(q, p.name)} بـ {services.spoken_price(Decimal(r['unit_price']))}"
                     for (p, q, _x), r in zip(lines, out))
    to = f" لـ{customer.name if customer else who}" if (customer or who) else ""
    return _draft(device, staff, kind="sale", amount=total, branch=branch,
                  data={"lines": out, "customer_id": getattr(customer, "pk", None), "credit": credit,
                        "walk_in_name": "" if customer else who},
                  summary=f"بيع{to} بإجمالي {services.spoken_price(total)} " + ("آجل" if credit else "كاش"),
                  say=f"بيع {said}{to}، الإجمالي {services.spoken_price(total)} " + ("آجل" if credit else "كاش")
                      + (". السعر اتغيّر وهيتكتب في الفاتورة" if changed else ""))
