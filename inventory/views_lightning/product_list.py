"""📋 قائمة الأصناف: البحث والفلاتر، التصدير، الإجراءات الجماعية، مزامنة FixIt.

جزء من inventory/views_lightning (اتقسم من ملف واحد ~٧٠٠٠ سطر).
"""
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, DecimalField, ExpressionWrapper, F, IntegerField, Q, Sum, When
from django.db.models.functions import Coalesce
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from inventory.models import EmployeeProfile, Inventory, InventoryMovement, Product, SaleInvoiceItem
from inventory.views import _get_branch_for_user, tenant_required
from inventory.views.utils import module_required, role_required
from inventory.report_export import export_report
from inventory.services.inventory_service import InventoryService
from ._common import _apply_product_search, _can_bulk_delete_products, _product_price_visibility


# 🎛️ فلاتر البيانات (تتجمّع مع بعض — AND). المفتاح ⇒ (العنوان، الشرط)
PRODUCT_DATA_FILTERS = [
    ("cond_new", "جديد", Q(condition="new")),
    ("cond_used", "استيراد/تقطيع", Q(condition="used")),
    ("cond_damaged", "تالف", Q(condition="damaged")),
    ("no_price", "من غير سعر بيع", Q(retail_price__lte=0)),
    ("no_cost", "من غير تكلفة", Q(average_cost__lte=0, purchase_price__lte=0)),
    ("no_wholesale", "من غير سعر جملة", Q(b2b_wholesale_price__lte=0)),
    ("below_cost", "بيتباع بأقل من تكلفته", Q(retail_price__gt=0, retail_price__lt=F("average_cost"))),
    ("no_image", "من غير صور", Q(image__isnull=True) | Q(image="")),
    ("bg_todo", "صور لسه ماتعملهاش خلفية", ~(Q(image__isnull=True) | Q(image="")) & Q(image_ai_bg_applied=False)),
    ("temp_pn", "بارت نمبر مؤقت (IMP-)", Q(part_number__startswith="IMP-")),
    ("no_car", "من غير موديلات/عربية", Q(car_model="")),
    ("no_chassis", "من غير شاسيه", Q(chassis_compatibility__isnull=True) | Q(chassis_compatibility=[])),
    ("no_category", "من غير تصنيف", Q(part_category="")),
    ("no_desc", "من غير وصف", Q(description="")),
    ("warranty", "عليها ضمان", Q(warranty_months__gt=0)),
]
_DATA_FILTER_MAP = {k: cond for k, _label, cond in PRODUCT_DATA_FILTERS}


def _data_filters(request):
    raw = request.GET.getlist("f") or request.POST.getlist("f")
    return [k for k in dict.fromkeys(raw) if k in _DATA_FILTER_MAP]


def _product_list_qs(request, branch):
    """قائمة الأصناف بنفس فلاتر الصفحة (بحث/حالة المخزون/المؤرشفة) + _stock.

    مشتركة بين العرض والتصدير والإجراءات الجماعية عشان «كل النتائج» تبقى
    نفس اللي المستخدم شايفه بالظبط.
    """
    from django.db.models import F
    stock_filter = (request.GET.get("stock") or request.POST.get("stock") or "").strip()
    qs = Product.objects.filter(is_active=(stock_filter != "archived"))
    if branch is not None:
        from django.db.models import Exists, OuterRef
        qs = qs.filter(Exists(
            Inventory.objects.filter(product=OuterRef("pk"), branch=branch)))
    q = (request.GET.get("q") or request.POST.get("q") or "").strip()
    if q:
        qs = _apply_product_search(qs, q)
    _stock_sum = Sum("inventory__quantity",
                     filter=Q(inventory__branch=branch) if branch is not None else None)
    qs = qs.annotate(_stock=Coalesce(_stock_sum, 0, output_field=IntegerField()))
    for key in _data_filters(request):
        qs = qs.filter(_DATA_FILTER_MAP[key])
    if stock_filter == "available":
        qs = qs.filter(_stock__gt=0)
    elif stock_filter == "out":
        qs = qs.filter(_stock__lte=0)
    elif stock_filter == "low":
        # نفس كارت «قرب يخلص» — اللي خلص خالص له فلتر «نفد» لوحده
        qs = qs.filter(_stock__gt=0, _stock__lte=F("min_stock_level"))
    # 📅 تاريخ دخول البضاعة (من حركات المخزون اللي زوّدت الرصيد) — ترتيب وفلتر بالمدة
    sort, date_from, date_to = _entry_params(request)
    if sort in ("newest", "oldest") or date_from or date_to:
        from django.db.models import Exists, OuterRef, Subquery
        entries = InventoryMovement.objects.filter(
            product=OuterRef("pk"), reason__in=ENTRY_REASONS, quantity_change__gt=0)
        if branch is not None:
            entries = entries.filter(branch=branch)
        if date_from:
            entries = entries.filter(created_at__date__gte=date_from)
        if date_to:
            entries = entries.filter(created_at__date__lte=date_to)
        if date_from or date_to:
            qs = qs.filter(Exists(entries))
        qs = qs.annotate(_entered=Subquery(entries.order_by("-created_at").values("created_at")[:1]))
    if sort == "newest":
        qs = qs.order_by(F("_entered").desc(nulls_last=True), "name")
    elif sort == "oldest":
        qs = qs.order_by(F("_entered").asc(nulls_last=True), "name")
    elif not q:
        qs = qs.order_by("name")
    return qs, q, stock_filter


# حركات «دخول بضاعة»: توريد، تحويل وارد، رصيد بداية/تسوية بالزيادة، تعديل يدوي بالزيادة
ENTRY_REASONS = ("purchase", "transfer_in", "adjustment", "manual")


def _entry_params(request):
    """(sort, من, إلى) — الترتيب بتاريخ الدخول والمدة. التواريخ الغلط بتتجاهل."""
    import datetime
    data = request.GET if request.method == "GET" else request.POST
    sort = (data.get("sort") or "").strip()
    if sort not in ("newest", "oldest"):
        sort = ""

    def _d(key):
        try:
            return datetime.date.fromisoformat((data.get(key) or "").strip())
        except ValueError:
            return None
    return sort, _d("from"), _d("to")


def _effective_unit_cost(p):
    """تكلفة الوحدة الفعلية: متوسط التكلفة (شامل الشحن/الجمارك) — ولو صفر سعر الشراء."""
    avg = Decimal(str(p.average_cost or 0))
    return avg if avg > 0 else Decimal(str(p.purchase_price or 0))


def _can_import_products(user):
    if user.is_superuser:
        return True
    prof = getattr(user, 'employee_profile', None)
    if prof is None:
        return False
    return EmployeeProfile.canonical_role(prof.role) in ('admin', 'manager', 'stock')


def _selected_products(request, branch):
    """الأصناف المختارة: ids=1,2,3 — أو all=1 = كل نتائج الفلتر الحالي."""
    data = request.POST if request.method == 'POST' else request.GET
    qs, _q, _sf = _product_list_qs(request, branch)
    if (data.get('all') or '') == '1':
        return qs
    ids = {int(x) for x in str(data.get('ids') or '').split(',') if x.strip().isdigit()}
    return qs.filter(pk__in=ids) if ids else qs.none()


# أعمدة التصدير: key → (العنوان, نوع السعر اللي محتاج صلاحية أو None)
_PRODUCT_EXPORT_COLS = [
    ('sku', 'رقم القطعة (SKU)', None),
    ('barcode', 'الباركود', None),
    ('name', 'الاسم', None),
    ('brand', 'الماركة', None),
    ('car_model', 'الموديل', None),
    ('category', 'التصنيف', None),
    ('condition', 'الحالة', None),
    ('stock', 'المخزون', None),
    ('min_stock', 'حد التنبيه', None),
    ('branches', 'التوزيع على الفروع', None),
    ('purchase_price', 'سعر الشراء', 'cost'),
    ('average_cost', 'متوسط التكلفة', 'cost'),
    ('retail_price', 'سعر البيع (قطاعي)', 'sale'),
    ('wholesale_price', 'سعر الجملة', 'sale'),
    ('value_cost', 'قيمة المخزون (تكلفة)', 'cost'),
    ('value_retail', 'قيمة المخزون (بيع)', 'sale'),
    ('value_wholesale', 'قيمة المخزون (جملة)', 'sale'),
]


_PRODUCT_EXPORT_DEFAULT = ('sku', 'name', 'brand', 'car_model', 'stock', 'retail_price')


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
def product_export(request):
    """📤 تصدير المخزون (Excel/PDF) — المحدد أو كل النتائج، بالأعمدة اللي يختارها المستخدم.

    أعمدة الأسعار بتتحترم صلاحية الموظف (اللي مايشوفش التكلفة مايصدّرهاش).
    """
    branch = _get_branch_for_user(request.user)
    show_cost, show_sale = _product_price_visibility(request, branch)
    allowed = {k for k, _l, need in _PRODUCT_EXPORT_COLS
               if need is None or (need == 'cost' and show_cost) or (need == 'sale' and show_sale)}
    wanted = [c for c in str(request.GET.get('cols') or '').split(',') if c in allowed]
    if not wanted:
        wanted = [c for c in _PRODUCT_EXPORT_DEFAULT if c in allowed]
    cols = [(k, label) for k, label, _n in _PRODUCT_EXPORT_COLS if k in wanted]

    products = (_selected_products(request, branch)
                .prefetch_related('inventory_set__branch'))[:20000]
    cat_label = dict(Product.PART_CATEGORY_CHOICES)
    cond_label = dict(Product.CONDITION_CHOICES)
    rows, sums = [], {'stock': 0, 'value_cost': Decimal('0'), 'value_retail': Decimal('0'),
                      'value_wholesale': Decimal('0')}
    for p in products:
        inv_rows = [r for r in p.inventory_set.all() if branch is None or r.branch_id == branch.id]
        stock = sum(r.quantity for r in inv_rows)
        cost = Decimal(str(p.purchase_price or 0))
        retail = Decimal(str(p.retail_price or 0))
        vals = {
            'sku': p.part_number, 'barcode': p.barcode or '', 'name': p.name,
            'brand': p.brand or '', 'car_model': p.car_model or '',
            'category': str(cat_label.get(p.part_category, '') or ''),
            'condition': str(cond_label.get(p.condition, '') or ''),
            'stock': stock, 'min_stock': p.min_stock_level,
            'branches': '، '.join(f"{r.branch.name}: {r.quantity}" for r in inv_rows if r.quantity),
            'purchase_price': cost, 'average_cost': Decimal(str(p.average_cost or 0)),
            'retail_price': retail, 'wholesale_price': Decimal(str(p.b2b_wholesale_price or 0)),
            'value_cost': _effective_unit_cost(p) * stock, 'value_retail': retail * stock,
            'value_wholesale': Decimal(str(p.b2b_wholesale_price or 0)) * stock,
        }
        sums['stock'] += stock
        sums['value_cost'] += vals['value_cost']
        sums['value_retail'] += vals['value_retail']
        sums['value_wholesale'] += vals['value_wholesale']
        rows.append([vals[k] for k, _l in cols])
    total = [sums.get(k, '') for k, _l in cols]
    label_at = next((i for i, (k, _l) in enumerate(cols) if k not in sums), None)
    if label_at is not None:
        total[label_at] = 'الإجمالي'
    fmt = (request.GET.get('fmt') or 'xlsx').strip().lower()
    if fmt not in ('xlsx', 'pdf'):
        fmt = 'xlsx'
    request.GET = request.GET.copy()
    request.GET['export'] = fmt
    from django.utils import timezone as _tz
    resp = export_report(
        request, f"inventory_{_tz.localdate():%Y%m%d}", "تقرير المخزون",
        f"{branch.name if branch else 'كل الفروع'} · {len(rows)} صنف",
        [{"columns": [label for _k, label in cols], "rows": rows, "total": total}])
    return resp


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
@require_POST
def product_bulk_action(request):
    """🗑️ حذف/أرشفة أو استرجاع أصناف محددة (أو كل نتائج الفلتر).

    حذف صنف فعلياً كان هيمسح معاه بنود فواتير البيع/الشراء وحركات المخزون
    (CASCADE) — فالحذف هنا آمن:
      • صنف عليه رصيد في أي فرع → بيتساب (يتصفّر رصيده الأول بجرد/مرتجع).
      • صنف ليه تاريخ (فواتير/حركات/تحويلات) → يتأرشف (يختفي من القوائم
        والبحث، وتاريخه محفوظ، ويرجع لوحده لو اتشترى تاني).
      • صنف ملوش أي تاريخ (اتعمل غلط) → يتحذف نهائياً.
    """
    from urllib.parse import urlencode
    from inventory.models import (
        PurchaseInvoiceItem, StockTransfer,
        ScrapDismantlingYield, PartReturnGuard, B2BListingRequest,
    )
    back = reverse('inventory:product_list')
    keep = {k: request.POST.get(k) for k in ('q', 'stock') if request.POST.get(k)}
    if not _can_bulk_delete_products(request.user):
        return redirect(f"{back}?{urlencode({**keep, 'bulk': 'perm'})}")
    branch = _get_branch_for_user(request.user)
    action = (request.POST.get('action') or '').strip()
    selected = list(_selected_products(request, branch).values_list('pk', flat=True)[:5000])
    if not selected:
        return redirect(f"{back}?{urlencode({**keep, 'bulk': 'none'})}")

    if action == 'restore':
        n = Product.objects.filter(pk__in=selected, is_active=False).update(is_active=True)
        return redirect(f"{back}?{urlencode({'stock': 'archived', 'bulk': 'restored', 'restored': n})}")
    if action != 'delete':
        return redirect(f"{back}?{urlencode({**keep, 'bulk': 'none'})}")

    with transaction.atomic():
        with_stock = set(Inventory.objects.filter(product_id__in=selected, quantity__gt=0)
                         .values_list('product_id', flat=True))
        candidates = [pk for pk in selected if pk not in with_stock]
        has_history = set()
        for model in (PurchaseInvoiceItem, SaleInvoiceItem, InventoryMovement, StockTransfer,
                      ScrapDismantlingYield, PartReturnGuard, B2BListingRequest):
            has_history |= set(model.objects.filter(product_id__in=candidates)
                               .values_list('product_id', flat=True))
        to_archive = [pk for pk in candidates if pk in has_history]
        to_delete = [pk for pk in candidates if pk not in has_history]
        archived = Product.objects.filter(pk__in=to_archive).update(is_active=False)
        deleted = len(to_delete)
        Product.objects.filter(pk__in=to_delete).delete()
    return redirect(f"{back}?{urlencode({**keep, 'bulk': 'deleted', 'deleted': deleted, 'archived': archived, 'skipped': len(with_stock)})}")


def _b2b_market_in_plan():
    """🌐 الباقة فيها «سوق B2B»؟ (نفس شرط صفحة السوق نفسها)."""
    from django.db import connection
    from clients.services.entitlements import EntitlementService
    tenant = getattr(connection, 'tenant', None)
    if tenant is None or getattr(tenant, 'schema_name', 'public') == 'public':
        return False
    return EntitlementService.has(tenant, 'b2b_marketplace')


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
@require_POST
def product_b2b_publish(request):
    """🌐 زر «نشر في سوق التجار» — يقدّم طلب نشر (B2BListingRequest) للأصناف
    المحددة (أو كل النتائج) وبيستنى موافقة إدارة Mouss Tec زي أكشن الأدمن بالظبط.

      • صنف ملوش رصيد → بيتساب (السوق بيعرض اللي متاح بس).
      • صنف عليه طلب لسه قيد المراجعة → بيتساب (مانكرّرش الطلب).
    """
    from urllib.parse import urlencode
    from inventory.models import B2BListingRequest
    back = reverse('inventory:product_list')
    keep = {k: request.POST.get(k) for k in ('q', 'stock') if request.POST.get(k)}
    if not _can_bulk_delete_products(request.user):
        return redirect(f"{back}?{urlencode({**keep, 'b2b': 'perm'})}")
    if not _b2b_market_in_plan():
        return redirect(f"{back}?{urlencode({**keep, 'b2b': 'plan'})}")
    branch = _get_branch_for_user(request.user)
    selected = list(_selected_products(request, branch).values_list('pk', flat=True)[:5000])
    if not selected:
        return redirect(f"{back}?{urlencode({**keep, 'b2b': 'none'})}")

    # الرصيد على كل الفروع — نفس اللي بيتنشر في السوق (total_inventory_qty)
    in_stock = set(Inventory.objects.filter(product_id__in=selected)
                   .values('product_id').annotate(q=Sum('quantity')).filter(q__gt=0)
                   .values_list('product_id', flat=True))
    pending = set(B2BListingRequest.objects.filter(product_id__in=selected, status='pending')
                  .values_list('product_id', flat=True))
    to_send = [pk for pk in selected if pk in in_stock and pk not in pending]
    user = request.user if request.user.is_authenticated else None
    with transaction.atomic():
        # update() عشان الـ signal ماينشئش طلب تاني لنفس الصنف
        Product.objects.filter(pk__in=to_send).update(is_b2b_published=True)
        B2BListingRequest.objects.bulk_create([
            B2BListingRequest(
                product=p, requested_by=user,
                requested_price=InventoryService.b2b_market_price(p),
            )
            for p in Product.objects.filter(pk__in=to_send)
        ])
    return redirect(f"{back}?{urlencode({**keep, 'b2b': 'sent', 'b2b_sent': len(to_send), 'b2b_pending': len(pending), 'b2b_nostock': len([pk for pk in selected if pk not in in_stock])})}")


def _expense_share_per_unit(product_ids):
    """{product_id: نصيب القطعة من مصاريف الشراء (شحن/جمارك…)} من آخر استلام ليها.

    = تكلفة الوصول للوحدة − سعر المورد في آخر فاتورة شراء معتمدة فيها الصنف.
    """
    from inventory.models import PurchaseInvoiceItem
    ids = list(product_ids)
    if not ids:
        return {}
    out = {}
    rows = (PurchaseInvoiceItem.objects.filter(product_id__in=ids, invoice__is_applied=True)
            .order_by("product_id", "-invoice__date_created", "-id")
            .values_list("product_id", "landed_unit_cost", "cost_price"))
    seen = set()
    for pid, landed, cost in rows:
        if pid in seen:
            continue
        seen.add(pid)   # آخر استلام بس
        share = Decimal(str(landed or 0)) - Decimal(str(cost or 0))
        if landed and share > 0:
            out[pid] = share
    return out


def _stock_purchase_expenses(stock_rows, branch, by_product=None):
    """(مصاريف شراء محمّلة على اللي في المخزن, مصاريف «على الفترة» لبضاعة لسه موجودة).

    ``by_product`` (dict اختياري) بيتملي بنصيب كل صنف من المصاريف المحمّلة على رصيده.

    🐛 [FIX]: كان نصيب القطعة من آخر استلام بيتضرب في كل الرصيد (حتى القطع اللي
    جت قبل كده من غير مصاريف)، و«على الفترة» كانت بتعدّ مصاريف أي فاتورة ليها صنف
    واحد في المخزن (حتى لو بضاعتها اتباعت من شهور). دلوقتي بنفترض إن اللي في
    المخزن من أحدث الاستلامات (الأقدم بيتباع الأول)، وكل فاتورة بتتحسب مصاريفها
    على قد قطعها اللي لسه موجودة.
    """
    from collections import defaultdict
    from inventory.models import PurchaseInvoiceExtraCost, PurchaseInvoiceItem
    need = defaultdict(int)
    for pid, q in stock_rows:
        if q and q > 0:
            need[pid] += q
    if not need:
        return Decimal("0"), Decimal("0")
    lines = PurchaseInvoiceItem.objects.filter(product_id__in=list(need), invoice__is_applied=True)
    if branch is not None:
        lines = lines.filter(invoice__branch=branch)
    landed, taken = Decimal("0"), defaultdict(int)
    for pid, iid, qty, ret, unit, cost in (lines.order_by("product_id", "-invoice__date_created", "-id")
                                           .values_list("product_id", "invoice_id", "quantity",
                                                        "returned_quantity", "landed_unit_cost",
                                                        "cost_price")):
        take = min(need[pid], max((qty or 0) - (ret or 0), 0))
        if take <= 0:
            continue
        need[pid] -= take
        taken[iid] += take
        per = Decimal(str(unit or 0)) - Decimal(str(cost or 0))
        if unit and per > 0:
            landed += Decimal(take) * per
            if by_product is not None:
                by_product[pid] = by_product.get(pid, Decimal("0")) + Decimal(take) * per
    period = Decimal("0")
    if taken:
        expense_kinds = [k for k, b in PurchaseInvoiceExtraCost._DEFAULT_BEHAVIOR.items() if b == 'expense']
        units = dict(PurchaseInvoiceItem.objects.filter(invoice_id__in=list(taken))
                     .values_list("invoice_id").annotate(u=Sum(F("quantity") - F("returned_quantity"))))
        spent = (PurchaseInvoiceExtraCost.objects.filter(invoice_id__in=list(taken))
                 .filter(Q(behavior='expense') | Q(behavior='', kind__in=expense_kinds))
                 .values_list("invoice_id").annotate(s=Sum("amount")))
        for iid, amount in spent:
            if units.get(iid):
                period += Decimal(str(amount or 0)) * Decimal(taken[iid]) / Decimal(units[iid])
    return landed.quantize(Decimal("0.01")), period.quantize(Decimal("0.01"))


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
def product_list(request):
    from django.db.models import F

    branch = _get_branch_for_user(request.user)
    # بحث/حالة المخزون/المؤرشفة — نفس الفلتر اللي بيستخدمه التصدير والحذف الجماعي
    qs, q, stock_filter = _product_list_qs(request, branch)

    page = Paginator(qs.prefetch_related("inventory_set__branch"), 30).get_page(request.GET.get("page"))
    shares = _expense_share_per_unit([p.pk for p in page.object_list])
    page_landed = {}
    _stock_purchase_expenses(
        [(p.pk, sum(r.quantity for r in p.inventory_set.all()
                    if branch is None or r.branch_id == branch.id)) for p in page.object_list],
        branch, by_product=page_landed)

    # توزيع القطعة على الفروع (اسم الفرع : الكمية) — يظهر خصوصاً في وضع «كل الفروع»
    products_view = []
    for p in page.object_list:
        inv_rows = list(p.inventory_set.all())   # prefetched مع الفرع
        if branch is not None:
            inv_rows = [r for r in inv_rows if r.branch_id == branch.id]
        stock = sum(r.quantity for r in inv_rows)
        # توزيع الكميات على الفروع (بس الفروع اللي فيها كمية)
        by_branch = [(r.branch.name, r.quantity) for r in inv_rows if r.quantity]
        by_branch.sort(key=lambda x: (-x[1], x[0]))
        is_low = stock <= (p.min_stock_level or 0)
        unit_cost = _effective_unit_cost(p)
        line_value = Decimal(str(stock)) * unit_cost
        # 🐛 [FIX]: «شراء X · مصاريف Y» كان بياخد نصيب الوحدة من آخر استلام بس ويطرحه من
        #    متوسط التكلفة لكل الرصيد — فلتر ٢٠ قطعة قديمة بـ150 + ١٠ جديدة بـ140 ومصاريف
        #    ٥٦٫٩١ كان بيبان «شراء 142.87 · مصاريف 5.69» (ولا سعر منهم حقيقي). دلوقتي نصيب
        #    الوحدة = مصاريف الاستلامات اللي لسه في الرصيد ÷ الرصيد (146.66 + 1.90).
        if stock > 0:
            share = page_landed.get(p.pk, Decimal("0")) / Decimal(stock)
        else:
            share = shares.get(p.pk, Decimal("0"))
        share = min(share.quantize(Decimal("0.01")), unit_cost)
        # 💹 ربح القطعة وهامش الربح % (من سعر البيع) — زي أي ERP عالمي
        retail = Decimal(str(p.retail_price or 0))
        profit = retail - unit_cost
        # نص جاهز (14.7) — الـ locale العربي كان بيعرضه «14,7»
        margin = f"{(profit * 100 / retail):.1f}" if retail > 0 else None
        products_view.append({"product": p, "stock": stock, "is_low": is_low,
                              "unit_cost": unit_cost, "value": line_value, "by_branch": by_branch,
                              "expense_share": share, "goods_cost": unit_cost - share,
                              "profit": profit, "margin": margin,
                              "entered": getattr(p, "_entered", None)})

    # 📊 KPI summary across the WHOLE catalogue (not just this page) — a
    # professional stock overview: units on hand, capital tied up (cost),
    # retail value, and low/out counts.
    inv_qs = Inventory.objects.filter(product__is_active=True)
    if branch is not None:
        inv_qs = inv_qs.filter(branch=branch)
    money = DecimalField(max_digits=16, decimal_places=2)
    # 🐛 [FIX]: قيمة المخزون بالتكلفة كانت بـ«آخر سعر شراء» — لكن تكلفة البضاعة
    #    المباعة (والربح) بتتحسب بمتوسط التكلفة اللي فيه الشحن والجمارك.
    #    دلوقتي بمتوسط التكلفة، ولو لسه صفر (صنف قديم) بسعر الشراء.
    unit_cost = Case(When(product__average_cost__gt=0, then=F("product__average_cost")),
                     default=F("product__purchase_price"), output_field=money)
    agg = inv_qs.aggregate(
        units=Coalesce(Sum("quantity"), 0),
        capital=Coalesce(Sum(ExpressionWrapper(F("quantity") * unit_cost, output_field=money)), Decimal("0")),
        retail=Coalesce(Sum(ExpressionWrapper(F("quantity") * F("product__retail_price"), output_field=money)), Decimal("0")),
        wholesale=Coalesce(Sum(ExpressionWrapper(F("quantity") * F("product__b2b_wholesale_price"), output_field=money)), Decimal("0")),
    )
    in_stock = inv_qs.filter(quantity__gt=0)
    # ⚠️ أصناف في المخزون سعر بيعها أقل من تكلفتها (أو صفر) — بتنزّل القيمة البيعية
    below_cost = (in_stock.annotate(_uc=unit_cost)
                  .filter(product__retail_price__lt=F("_uc"))
                  .values("product_id").distinct().count())
    no_wholesale = (in_stock.filter(product__b2b_wholesale_price__lte=0)
                    .values("product_id").distinct().count())
    prod_stock = Product.objects.filter(is_active=True)
    if branch is not None:
        # 🐛 [FIX]: من غير الفلتر ده «نفد» كان بيعدّ كل الكتالوج (أصناف الفروع
        #    التانية رصيدها هنا صفر) — 1820 نافد في فرع فيه 43 صنف بس.
        from django.db.models import Exists, OuterRef
        prod_stock = prod_stock.filter(Exists(
            Inventory.objects.filter(product=OuterRef("pk"), branch=branch)))
    stock_sum = Sum("inventory__quantity", filter=Q(inventory__branch=branch) if branch is not None else None)
    prod_stock = prod_stock.annotate(_stock=Coalesce(stock_sum, 0, output_field=IntegerField()))
    # 🚢 الجزء من قيمة المخزون اللي هو مصاريف شراء (شحن/جمارك…) محمّلة على القطع،
    #    ومصاريف الشراء اللي اتسجّلت «على الفترة» (سفر/إعاشة) ومادخلتش التكلفة.
    stock_rows = list(in_stock.values_list("product_id", "quantity"))
    landed_in_stock, period_expenses = _stock_purchase_expenses(stock_rows, branch)
    capital = agg["capital"] or Decimal("0")
    landed_in_stock = min(landed_in_stock, capital)
    summary = {
        # نفس نطاق باقي الكروت (كل الأصناف النشطة) — كان بيتغيّر مع فلتر البحث
        "products": prod_stock.count(),
        "units": agg["units"] or 0,
        "capital": capital,
        "landed_in_stock": landed_in_stock,
        "goods_in_stock": capital - landed_in_stock,
        "period_purchase_expenses": period_expenses,
        "retail": agg["retail"] or Decimal("0"),
        "wholesale": agg["wholesale"] or Decimal("0"),
        "below_cost": below_cost,
        "no_wholesale": no_wholesale,
        "out_count": prod_stock.filter(_stock__lte=0).count(),
        "low_count": prod_stock.filter(_stock__gt=0, _stock__lte=F("min_stock_level")).count(),
    }

    # 💰 التحكّم الدقيق في الأسعار الظاهرة حسب صلاحية الموظف والفرع النشط
    show_cost, show_sale = _product_price_visibility(request, branch)

    from inventory.services import fixit_sync
    sort, date_from, date_to = _entry_params(request)
    from urllib.parse import urlencode
    # كل الفلاتر الحالية كـ querystring (الصفحات اللي بعدها/التصدير ميضيعوش الترتيب والمدة)
    filter_qs = urlencode({k: v for k, v in (
        ("q", q), ("stock", stock_filter), ("sort", sort),
        ("from", date_from.isoformat() if date_from else ""),
        ("to", date_to.isoformat() if date_to else "")) if v}) + "".join(f"&f={k}" for k in _data_filters(request))
    return render(request, "inventory/product_list.html", {
        "page": page,
        "rows": products_view,
        "q": q,
        "stock_filter": stock_filter,
        "data_filters": [(k, label, k in _data_filters(request)) for k, label, _c in PRODUCT_DATA_FILTERS],
        "active_data_filters": _data_filters(request),
        "sort": sort,
        "date_from": date_from,
        "date_to": date_to,
        "filter_qs": filter_qs,
        "branch": branch,
        "summary": summary,
        "show_cost": show_cost,
        "show_sale": show_sale,
        "fixit_sync_configured": fixit_sync.is_configured(),
        "fixit_sync_enabled": fixit_sync.is_enabled(),
        "sync_notice": (request.GET.get("sync") or "").strip(),
        "sync_n": (request.GET.get("n") or "").strip(),
        "sync_img": (request.GET.get("img") or "").strip(),
        "sync_err": (request.GET.get("err") or "").strip(),
        "sync_branch": (request.GET.get("br") or "").strip(),
        "total_matching": page.paginator.count,
        # أعمدة التصدير المسموحة للموظف ده (اللي مايشوفش التكلفة مايصدّرهاش)
        "export_cols": [
            (k, label, k in _PRODUCT_EXPORT_DEFAULT) for k, label, need in _PRODUCT_EXPORT_COLS
            if need is None or (need == 'cost' and show_cost) or (need == 'sale' and show_sale)],
        "can_delete": _can_bulk_delete_products(request.user),
        "can_import": _can_import_products(request.user),
        "bulk": (request.GET.get("bulk") or "").strip(),
        "bulk_n": {k: request.GET.get(k, "") for k in ("deleted", "archived", "skipped", "restored")},
        # الزرار للأدمن/المدير — ولو الباقة مافيهاش السوق بيطلعله «رقّي باقتك»
        "can_b2b_publish": _can_bulk_delete_products(request.user),
        "b2b_notice": (request.GET.get("b2b") or "").strip(),
        "b2b_n": {k: request.GET.get(f"b2b_{k}", "0") for k in ("sent", "pending", "nostock")},
    })


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
@role_required('admin', 'manager')
@require_POST
def fixit_sync_now(request):
    """زر «تحديث الموقع الآن» — مزامنة كاملة لكل المنتجات (اسم/سعر/صورة/مخزون)
    مع موقع FixIt، في الخلفية عشان الصفحة ترجع فوراً.

    ملحوظة: التحديثات العادية (إضافة/تعديل منتج أو حركة مخزون) بتتزامن تلقائياً
    عبر الـ signals — الزر ده للمزامنة الكاملة/إعادة الرفع عند الحاجة.
    """
    from inventory.services import fixit_sync

    if not fixit_sync.is_configured():
        return redirect(f"{reverse('inventory:product_list')}?sync=notconfigured")
    if not fixit_sync.is_enabled():
        return redirect(f"{reverse('inventory:product_list')}?sync=notbranch")

    prune = request.POST.get("prune") == "1"
    # 🏬 الفرع المختار فوق (زي الإمارات) ⇒ قطعه بس؛ «كل الفروع» ⇒ كل المنتجات زي الأول
    branch = _get_branch_for_user(request.user)
    # نشغّلها synchronously في نفس الطلب (سياق الفرع صح هنا) عشان نرجّع للمستخدم
    # النتيجة الحقيقية: اتبعت كام، اترفض كام وليه — بدل ما نبلع الخطأ في الخلفية.
    from urllib.parse import urlencode
    try:
        res = fixit_sync.push_all_products(prune=prune, branch=branch)
    except Exception as exc:  # noqa: BLE001
        params = urlencode({"sync": "error", "err": str(exc)[:180]})
        return redirect(f"{reverse('inventory:product_list')}?{params}")
    # 🐛 [FIX]: لو الموقع رفض كل الدفعات (زي 401) كانت بتقول «رفض بعضها» — دلوقتي «فشلت بالكامل»
    failed, ok = res.get("batches_failed"), res.get("batches_ok")
    params = {
        "sync": "done" if not failed else ("failed" if not ok else "partial"),
        "n": res.get("items", 0),
        "img": res.get("with_image", 0),
    }
    if branch is not None:
        params["br"] = branch.name[:60]
    if res.get("errors"):
        params["err"] = (res["errors"][0])[:180]
    return redirect(f"{reverse('inventory:product_list')}?{urlencode(params)}")
