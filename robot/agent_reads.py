"""robot/agent_reads.py — «🧠 المخ يشوف السيستم كله»: أدوات القراية اللي كانت ناقصة.

قبل كده المخ كان معاه ملخصات ثابتة بس (shop_numbers: مبيعات النهارده/الشهر، الخزنة) — أي سؤال برّاها
(«بعنا كام الأسبوع ده في أكتوبر؟»، «الفاتورة ٥٢٣ فيها إيه؟»، «اشترينا إيه من المورد ده؟»، «الفلتر ده
اتحرك إمتى؟»، «مين أكتر حاجة بتتباع؟») كان بيغلط فيه أو يقول معرفش. ومفيش بحث على النت (أي سؤال خارجي
كان من ذاكرته بس)، والموسيقى كانت جملة بيكتبها للقواعد تفسّرها.

كل أداة هنا:
* بتقرا من السيستم نفسه (نفس الجداول ونفس حسبة لوحة التحكم: ReportingService)؛
* أرقام المحل للموظفين بس بالصلاحية (permissions) — مش معروف مين ⇒ بتقوله يقول الرقم السري؛
* بترجّع أرقام مقروءة (spoken_price) والمخ يقولها بكلامه.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal

logger = logging.getLogger("mouss_tec_core")

PERIODS = ["today", "yesterday", "this_week", "last_7_days", "this_month", "last_month", "last_30_days",
           "this_year", "custom"]
_PERIOD = {"type": "string", "enum": PERIODS,
           "description": "الفترة. custom مع date_from و date_to (YYYY-MM-DD)."}
_DATES = {"date_from": {"type": "string", "description": "YYYY-MM-DD (لـ custom)"},
          "date_to": {"type": "string", "description": "YYYY-MM-DD (لـ custom، اليوم ده داخل)"}}
_BRANCH = {"type": "string", "description": "اسم الفرع، أو «كل الفروع»، أو فاضي لفرع الروبوت"}

DECLARATIONS = [
    {"name": "report",
     "description": "تقرير أرقام المحل لأي فترة وأي فرع (للموظفين): المبيعات (صافي بعد المرتجعات وعدد الفواتير)، "
                    "الربح، المشتريات، المصاريف (بالبنود)، التحصيل. استعمله لأي سؤال عن أرقام.",
     "parameters": {"type": "object", "properties": {
         "metric": {"type": "string", "enum": ["sales", "profit", "purchases", "expenses", "collections"]},
         "period": _PERIOD, **_DATES, "branch": _BRANCH}, "required": ["metric", "period"]}},
    {"name": "top_sellers",
     "description": "أكتر الأصناف مبيعاً (بالعدد والقيمة) في فترة وفرع (للموظفين).",
     "parameters": {"type": "object", "properties": {"period": _PERIOD, **_DATES, "branch": _BRANCH}}},
    {"name": "invoice_details",
     "description": "تفاصيل فاتورة برقمها (للموظفين): البنود والكميات والأسعار، الإجمالي والمدفوع والباقي، "
                    "العميل أو المورد، الفرع والتاريخ. kind: sale لفاتورة بيع أو purchase لفاتورة مشتريات.",
     "parameters": {"type": "object", "properties": {
         "number": {"type": "integer"}, "kind": {"type": "string", "enum": ["sale", "purchase"]}},
         "required": ["number"]}},
    {"name": "find_purchases",
     "description": "فواتير المشتريات باسم المورد أو في فترة (للموظفين): الرقم، المورد، التاريخ، الإجمالي، "
                    "المدفوع، الباقي.",
     "parameters": {"type": "object", "properties": {
         "vendor": {"type": "string"}, "period": _PERIOD, **_DATES}}},
    {"name": "find_customers",
     "description": "عملاء بالاسم أو الموبايل (للموظفين): رصيدهم الآجل، آخر شراء، وعدد فواتيرهم.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "stock_moves",
     "description": "حركة صنف في المخزون (للموظفين): كل دخول وخروج (بيع، شرا، تحويل، جرد) بالتاريخ والفرع، "
                    "والرصيد في كل فرع دلوقتي.",
     "parameters": {"type": "object", "properties": {
         "part_number": {"type": "string"}, "days": {"type": "integer", "description": "آخر كام يوم (افتراضي ٣٠)"}},
         "required": ["part_number"]}},
    {"name": "low_stock",
     "description": "الأصناف اللي خلصت أو قرّبت تخلص في فرع أو كل الفروع (للموظفين).",
     "parameters": {"type": "object", "properties": {"branch": _BRANCH}}},
    {"name": "overdue_credit",
     "description": "الآجل المتأخر: فواتير بيع عليها فلوس من أكتر من كام يوم (للموظفين).",
     "parameters": {"type": "object", "properties": {
         "days": {"type": "integer", "description": "متأخرة من أكتر من كام يوم (افتراضي ٣٠)"}}}},
    {"name": "web_search",
     "description": "دوّر على النت (جوجل) لأي سؤال من برّا المحل: معلومة عن عربية أو قطعة أو صيانة، أخبار، "
                    "مواعيد صلاة، طقس، أسعار عامة، أي حاجة مش في السيستم. استعمله بدل ما تجاوب من ذاكرتك.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "media",
     "description": "شغّل أو وقّف الصوت على الروبوت: action play مع what (أغنية/مطرب/إذاعة/«قرآن»/«مزيكا هادية» "
                    "— من يوتيوب أو من الجهاز)، أو stop، أو louder، أو quieter.",
     "parameters": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["play", "stop", "louder", "quieter"]},
         "what": {"type": "string"}}, "required": ["action"]}},
]
NAMES = frozenset(d["name"] for d in DECLARATIONS)

PROMPT = """
— إنت شايف السيستم كله بأدوات القراية: report (أي أرقام لأي فترة وفرع)، top_sellers، invoice_details،
  find_purchases، find_customers، stock_moves، low_stock، overdue_credit. أي سؤال عن أرقام أو فواتير أو حركة:
  دوّر بالأداة الأول ورد بالأرقام اللي رجعت بالظبط، وقول رأيك أو ملاحظة مفيدة لو فيه (قلّت، زادت، حاجة متأخرة).
— أي سؤال من برّا المحل (معلومة فنية، أخبار، صلاة، طقس، أي حاجة): web_search، ومتجاوبش من ذاكرتك لو مش متأكد.
— «شغل…»، «وقف الصوت»، «علّي/وطّي»: أداة media على طول — «شغل أغاني» من غير اسم = مزيكا هادية،
  «شغل لي أم كلثوم» = play «أم كلثوم».
"""

_MEDIA = {"stop": {"do": "stop", "what": ""}, "louder": {"do": "volume", "what": "up"},
          "quieter": {"do": "volume", "what": "down"}}


class _Denied(Exception):
    def __init__(self, said: str):
        super().__init__(said)
        self.said = said


def _staff(device, employee, action: str):
    from . import permissions, wizard

    staff = employee or wizard.known_staff(device)
    if staff is None:
        raise _Denied("ده للموظفين بس: قول الرقم السري الأول (أو بص للكاميرا).")
    if not permissions.employee_can(staff, action):
        raise _Denied(permissions.denial_message(action))
    return staff


def window(period: str, date_from: str = "", date_to: str = ""):
    """(start, end, said): aware datetimes, end exclusive."""
    from django.utils import timezone

    now = timezone.localtime()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    period = period if period in PERIODS else "today"
    if period == "custom":
        try:
            a = datetime.strptime(str(date_from)[:10], "%Y-%m-%d").date()
            b = datetime.strptime(str(date_to or date_from)[:10], "%Y-%m-%d").date()
        except ValueError:
            period = "today"
        else:
            start = timezone.make_aware(datetime.combine(min(a, b), datetime.min.time()))
            end = timezone.make_aware(datetime.combine(max(a, b) + timedelta(days=1), datetime.min.time()))
            return start, end, f"من {min(a, b).isoformat()} لـ {max(a, b).isoformat()}"
    week_start = today - timedelta(days=(today.weekday() + 2) % 7)     # الأسبوع في مصر بيبدأ السبت
    month_start = today.replace(day=1)
    last_month_start = (month_start - timedelta(days=1)).replace(day=1)
    return {
        "today": (today, None, "النهارده"),
        "yesterday": (today - timedelta(days=1), today, "امبارح"),
        "this_week": (week_start, None, "الأسبوع ده"),
        "last_7_days": (today - timedelta(days=6), None, "آخر ٧ أيام"),
        "this_month": (month_start, None, "الشهر ده"),
        "last_month": (last_month_start, month_start, "الشهر اللي فات"),
        "last_30_days": (today - timedelta(days=29), None, "آخر ٣٠ يوم"),
        "this_year": (today.replace(month=1, day=1), None, "السنة دي"),
    }[period]


def _in(qs, field: str, start, end):
    qs = qs.filter(**{f"{field}__gte": start})
    return qs.filter(**{f"{field}__lt": end}) if end is not None else qs


def _branches(device, said: str):
    """(branches or None for all, name said)."""
    from . import entries

    said = " ".join(str(said or "").split())
    if re.search(r"كل\s*(?:ال)?فروع|الفروع كلها|\ball\b", said):
        return None, "كل الفروع"
    if not said:
        return ([device.branch], device.branch.name) if device.branch is not None else (None, "كل الفروع")
    found = entries.match_branch(said, entries.all_branches(), device.branch)
    if found is None:
        raise _Denied(f"مفيش فرع اسمه «{said}». الفروع: {'، '.join(b.name for b in entries.all_branches())}.")
    return [found], found.name


def _days(args, default: int) -> int:
    try:
        return max(1, min(int(args.get("days") or default), 365))
    except (TypeError, ValueError):
        return default


def _day(when) -> str:
    """The shop's own date (Cairo), not UTC's: an invoice at 1 AM was «yesterday»."""
    from django.utils import timezone

    return timezone.localtime(when).date().isoformat()


def _price(value) -> str:
    from .services import spoken_price

    return spoken_price(Decimal(str(value or 0)).quantize(Decimal("0.01")))


def _report(device, staff, args) -> dict:
    from django.db.models import Count, F, Sum

    from inventory.models import FinancialTransaction, PurchaseInvoice, SaleInvoice
    from inventory.services.reporting_service import ReportingService

    metric = str(args.get("metric") or "sales")
    start, end, when = window(str(args.get("period") or "today"), args.get("date_from", ""), args.get("date_to", ""))
    branches, where = _branches(device, args.get("branch", ""))
    out = {"period": when, "branch": where}
    if metric in ("sales", "profit"):
        qs = _in(SaleInvoice.objects.exclude(status="quotation"), "date_created", start, end)
        if branches:
            qs = qs.filter(branch__in=branches)
        total, profit = ReportingService.net_sales_profit(qs)
        out.update(invoices=qs.filter(is_return=False).count(), returns=qs.filter(is_return=True).count(),
                   net_sales=_price(total))
        if metric == "profit":
            out["profit"] = _price(profit)
        unpaid = (qs.filter(is_return=False, paid_amount__lt=F("total_amount"))
                  .aggregate(left=Sum(F("total_amount") - F("paid_amount")))["left"])
        out["credit_left_on_them"] = _price(unpaid)
    elif metric == "purchases":
        qs = _in(PurchaseInvoice.objects.filter(status="posted"), "date_created", start, end)   # كتقرير المشتريات
        if branches:
            qs = qs.filter(branch__in=branches)
        agg = qs.aggregate(n=Count("id"), total=Sum("total_amount"), paid=Sum("paid_amount"))
        out.update(invoices=agg["n"], total=_price(agg["total"]), paid=_price(agg["paid"]),
                   still_owed=_price((agg["total"] or 0) - (agg["paid"] or 0)))
    else:
        qs = _in(FinancialTransaction.objects.all(), "date", start, end)
        if branches:
            qs = qs.filter(treasury__branch__in=branches)
        if metric == "expenses":                         # نفس «المصروف التشغيلي» بتاع لوحة التحكم
            qs = ReportingService.operating_expenses(qs)
            rows = qs.values("category__name").annotate(total=Sum("amount"), n=Count("id")).order_by("-total")[:8]
            out.update(total=_price(qs.aggregate(t=Sum("amount"))["t"]),
                       by_kind=[{"kind": r["category__name"] or "من غير بند", "total": _price(r["total"]),
                                 "count": r["n"]} for r in rows])
        else:                                            # collections: money in from customers
            qs = qs.filter(transaction_type="in").exclude(customer__isnull=True, sale_invoice__isnull=True)
            out.update(total=_price(qs.aggregate(t=Sum("amount"))["t"]), count=qs.count())
    return out


def _top_sellers(device, staff, args) -> dict:
    from django.db.models import F, Sum

    from inventory.models import SaleInvoiceItem

    start, end, when = window(str(args.get("period") or "this_month"), args.get("date_from", ""), args.get("date_to", ""))
    branches, where = _branches(device, args.get("branch", ""))
    qs = _in(SaleInvoiceItem.objects.filter(invoice__is_return=False).exclude(invoice__status="quotation"),
             "invoice__date_created", start, end)
    if branches:
        qs = qs.filter(invoice__branch__in=branches)
    rows = (qs.values("product__name", "product__part_number")
            .annotate(qty=Sum("quantity"), value=Sum(F("quantity") * F("unit_price")))
            .order_by("-qty")[:8])
    return {"period": when, "branch": where,
            "top": [{"part": r["product__name"], "number": r["product__part_number"], "sold": r["qty"],
                     "value": _price(r["value"])} for r in rows]}


def _invoice_details(device, staff, args) -> dict:
    from inventory.models import PurchaseInvoice, SaleInvoice

    try:
        number = int(args.get("number"))
    except (TypeError, ValueError):
        return {"error": "رقم الفاتورة؟"}
    if str(args.get("kind") or "sale") == "purchase":
        inv = PurchaseInvoice.objects.select_related("vendor", "branch").filter(pk=number).first()
        if inv is None:
            return {"error": f"مفيش فاتورة مشتريات رقم {number}."}
        lines = [{"part": i.product.name, "qty": i.quantity, "cost": _price(i.cost_price)}
                 for i in inv.items.select_related("product")[:15]]
        return {"kind": "purchase", "number": inv.pk, "vendor": inv.vendor.name, "branch": inv.branch.name,
                "date": _day(inv.date_created), "total": _price(inv.total_amount),
                "paid": _price(inv.paid_amount), "left": _price((inv.total_amount or 0) - (inv.paid_amount or 0)),
                "status": inv.get_status_display(), "lines": lines}
    inv = SaleInvoice.objects.select_related("customer", "branch").filter(pk=number).first()
    if inv is None:
        return {"error": f"مفيش فاتورة بيع رقم {number}."}
    lines = [{"part": i.product.name, "qty": i.quantity, "price": _price(i.unit_price),
              "discount": _price(i.discount) if i.discount else ""} for i in inv.items.select_related("product")[:15]]
    return {"kind": "sale", "number": inv.pk, "customer": inv.customer_display_name,
            "branch": getattr(inv.branch, "name", ""), "date": _day(inv.date_created),
            "total": _price(inv.total_amount), "paid": _price(inv.paid_amount),
            "left": _price((inv.total_amount or 0) - (inv.paid_amount or 0)), "return": inv.is_return,
            "status": inv.get_status_display(), "lines": lines}


def _find_purchases(device, staff, args) -> dict:
    from inventory.models import PurchaseInvoice

    qs = PurchaseInvoice.objects.select_related("vendor", "branch")
    vendor = " ".join(str(args.get("vendor") or "").split())[:60]
    if vendor:
        qs = qs.filter(vendor__name__icontains=vendor)
    if args.get("period"):
        start, end, _when = window(str(args["period"]), args.get("date_from", ""), args.get("date_to", ""))
        qs = _in(qs, "date_created", start, end)
    return {"purchases": [{"number": p.pk, "vendor": p.vendor.name, "branch": p.branch.name,
                           "date": _day(p.date_created), "total": _price(p.total_amount),
                           "paid": _price(p.paid_amount), "left": _price((p.total_amount or 0) - (p.paid_amount or 0)),
                           "status": p.get_status_display()}
                          for p in qs.order_by("-date_created")[:8]]}


def _find_customers(device, staff, args) -> dict:
    from django.db.models import Count, Max, Q

    from inventory.models import Customer

    query = " ".join(str(args.get("query") or "").split())[:60]
    if not query:
        return {"customers": []}
    qs = (Customer.objects.filter(Q(name__icontains=query) | Q(phone__icontains=query))
          .annotate(invoice_count=Count("saleinvoice"), last_bought_at=Max("saleinvoice__date_created"))[:6])
    return {"customers": [{"name": c.name, "phone": c.phone or "", "credit_balance": _price(getattr(c, "balance", 0)),
                           "invoices": c.invoice_count,
                           "last_bought": _day(c.last_bought_at) if c.last_bought_at else "",
                           "walk_in": bool(getattr(c, "is_walk_in", False))} for c in qs]}


def _stock_moves(device, staff, args) -> dict:
    from django.utils import timezone

    from inventory.models import Inventory, InventoryMovement

    from .agent_tools import _part

    product = _part(str(args.get("part_number") or ""))
    if product is None:
        return {"error": "مفيش صنف بالرقم ده — دوّر بـ find_parts الأول."}
    days = _days(args, 30)
    since = timezone.now() - timedelta(days=days)
    moves = (InventoryMovement.objects.filter(product=product, created_at__gte=since).select_related("branch")
             .order_by("-created_at")[:15])
    held = {s.branch.name: s.quantity for s in Inventory.objects.filter(product=product).select_related("branch")}
    return {"part": product.name, "now_in_branches": held,
            "moves": [{"date": _day(m.created_at), "branch": m.branch.name, "change": m.quantity_change,
                       "why": m.get_reason_display(), "after": m.quantity_after} for m in moves]}


def _low_stock(device, staff, args) -> dict:
    from django.db.models import F

    from inventory.models import Inventory

    branches, where = _branches(device, args.get("branch", ""))
    qs = Inventory.objects.select_related("product", "branch").filter(quantity__lte=F("product__min_stock_level"))
    if branches:
        qs = qs.filter(branch__in=branches)
    rows = qs.order_by("quantity")[:12]
    return {"branch": where, "count": qs.count(),
            "parts": [{"part": s.product.name, "number": s.product.part_number, "branch": s.branch.name,
                       "left": s.quantity} for s in rows]}


def overdue(days: int, branch=None):
    """Posted sales left unpaid for over `days` (the same rule as the morning summary's «آجل متأخر»)."""
    from django.db.models import F
    from django.utils import timezone

    from inventory.models import SaleInvoice

    qs = (SaleInvoice.objects.filter(status="posted", is_return=False, paid_amount__lt=F("total_amount"),
                                     date_created__lt=timezone.now() - timedelta(days=days))
          .select_related("customer"))
    return qs.filter(branch=branch) if branch is not None else qs


def _overdue_credit(device, staff, args) -> dict:
    from django.db.models import F, Sum

    days = _days(args, 30)
    qs = overdue(days)
    total = qs.aggregate(left=Sum(F("total_amount") - F("paid_amount")))["left"]
    return {"older_than_days": days, "count": qs.count(), "total": _price(total),
            "invoices": [{"number": i.pk, "customer": i.customer_display_name, "date": _day(i.date_created),
                          "left": _price((i.total_amount or 0) - (i.paid_amount or 0))}
                         for i in qs.order_by("date_created")[:8]]}


def web_search(query: str, device=None, employee=None) -> dict:
    """Google, through Gemini's own search (services.web_answer): a short answer and where it's from.
    For whoever the plan lets talk about anything (🎟️ «الونس»), or the staff whose role may search."""
    from . import entitlements, permissions, services, wizard

    query = " ".join(str(query or "").split())[:300]
    if not query:
        return {"error": "query?"}
    staff = employee or (wizard.known_staff(device) if device is not None else None)
    if not (entitlements.allows("companion") or permissions.employee_can(staff, "web_search")):
        return {"allowed": False, "say": entitlements.COMPANION_OFF}
    answer, sources = services.web_answer(query, "ar")
    if not answer:
        return {"error": "البحث مردّش دلوقتي"}
    return {"answer": answer, "sources": [str(s.get("title") or "")[:60] for s in sources[:3] if s.get("title")]}


def media(args, employee, caps) -> tuple:
    """(reply, payload) the robot's own media rules give it (robot/assistant.media_reply)."""
    from . import assistant

    action = str(args.get("action") or "")
    what = " ".join(str(args.get("what") or "").split())[:80]
    if action in _MEDIA:
        command = dict(_MEDIA[action])
    elif action == "play":
        said = assistant._said(what) if what else ""
        if re.search(r"قر[اآ]ن|سوره|quran", said):
            command = {"do": "play", "what": "quran"}
        elif not said or said in assistant._ANY_SONG or re.search(r"هادي|هاديه|مزيكا|موسيقي|اغاني$", said):
            command = {"do": "play", "what": "calm"}
        else:
            command = {"do": "play", "what": "song", "query": what}
    else:
        return "", {}
    return assistant.media_reply(command, employee, caps)


_NEEDS = {"report": "sales_report", "top_sellers": "sales_report", "invoice_details": "sales_report",
          "find_purchases": "accounts_report", "find_customers": "accounts_report", "stock_moves": "stock_report",
          "low_stock": "stock_report", "overdue_credit": "accounts_report"}
_READS = {"report": _report, "top_sellers": _top_sellers, "invoice_details": _invoice_details,
          "find_purchases": _find_purchases, "find_customers": _find_customers, "stock_moves": _stock_moves,
          "low_stock": _low_stock, "overdue_credit": _overdue_credit}


def call(name: str, args: dict, device, employee) -> dict:
    if name == "web_search":
        return web_search(str(args.get("query") or ""), device, employee)
    try:
        staff = _staff(device, employee, _NEEDS[name])
        if name == "report" and str(args.get("metric")) == "profit":
            staff = _staff(device, staff, "treasury_report")       # الربح: صاحب المحل والمدير بس
        return _READS[name](device, staff, args or {})
    except _Denied as why:
        return {"allowed": False, "say": why.said}

