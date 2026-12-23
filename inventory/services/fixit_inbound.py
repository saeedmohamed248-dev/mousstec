"""
📥 اللي بيجي من موقع FixIt غير الطلبات: مرتجع بيع · مخزون جديد · تعديل سعر
=========================================================================
قاعدة الفلوس هنا: **مفيش خزنة بتتحرك من الموقع أبداً**.
  • مرتجع محتاج يرد كاش من خزنة، أو فيه أي فرق ⇒ مسودة بالسبب، والمحاسب يعتمدها.
  • المخزون الجديد = فاتورة شراء على حساب المورد (آجل). بتتعتمد لوحدها لو صاحب المتجر هو
    اللي أكّدها والتكلفة موجودة، وإلا بتفضل مسودة.

كل حاجة ليها مفتاح (`ret.id` / `ref`) فالإعادة مابتسجّلش مرتين.
"""
import logging
import re
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from inventory.models import (
    Product, PurchaseInvoice, PurchaseInvoiceItem, SaleInvoice, Vendor,
)
from inventory.services.invoice_service import InvoiceService

logger = logging.getLogger('mouss_tec_core')

SITE_VENDOR = 'مشتريات موقع FixIt'
_KEY_RE = re.compile(r'[^A-Za-z0-9_-]')
_CATEGORY = {   # فئة الموقع ← تصنيف القطعة هنا (عكس PART_CATEGORY_TO_FIXIT)
    'كهرباء وإشعال': 'electrical', 'محرك': 'engine', 'فرامل': 'brakes', 'عفشة وتعليق': 'suspension',
    'تبريد': 'cooling', 'وقود': 'fuel', 'فلاتر وصيانة': 'filters', 'هيكل وإكسسوارات': 'body',
}


def _money(value):
    try:
        amount = Decimal(str(value if value not in (None, '') else 0))
    except InvalidOperation:
        return Decimal('0')
    return amount.quantize(Decimal('0.01')) if amount.is_finite() else Decimal('0')


def _qty(value):
    try:
        return max(0, int(Decimal(str(value or 0))))
    except (InvalidOperation, ValueError, OverflowError):
        return 0


def _reason(exc):
    return '؛ '.join(getattr(exc, 'messages', None) or [str(exc)])


def return_mark(rid):
    return f'[FixIt-RET {rid}]'


def return_id_of(notes):
    """مفتاح مرتجع الموقع من ملاحظات الفاتورة ('' لو المرتجع اتعمل هنا)."""
    found = re.search(r'\[FixIt-RET ([A-Za-z0-9_-]+)\]', notes or '')
    return found.group(1) if found else ''


# =====================================================================
# ↩️ مرتجع بيع اتوافق عليه على الموقع
# =====================================================================
def _match_lines(invoice, items):
    """بنود الموقع (sku + كمية) ← سطور الفاتورة الأصلية بالمتبقّي منها."""
    rows = InvoiceService.get_returnable_items(invoice)
    picked = {}
    for item in items:
        sku, need = str(item.get('sku') or '').strip(), _qty(item.get('qty'))
        if not sku or not need:
            raise ValidationError(f"القطعة «{item.get('name') or sku or '؟'}» من غير SKU أو كمية")
        for row in rows:
            line = row['item']
            if line.product.part_number != sku or need <= 0:
                continue
            take = min(need, row['remaining'] - picked.get(line.pk, 0))
            if take > 0:
                picked[line.pk] = picked.get(line.pk, 0) + take
                need -= take
        if need > 0:
            raise ValidationError(f"«{item.get('name') or sku}»: الكمية مش موجودة في الفاتورة أو اترجعت قبل كده")
    if not picked:
        raise ValidationError('المرتجع من غير قطع')
    return [{'item_id': pk, 'quantity': qty} for pk, qty in picked.items()]


def _why_draft(ret, data):
    """'' لو ينفع يتعتمد لوحده، أو سبب إنه لازم المحاسب يشوفه."""
    if ret.paid_amount > 0:
        return f'هيترد {ret.paid_amount} كاش — اختار الخزنة واعتمده'
    if data.get('method') != 'cash':
        return 'العميل خد رصيد على الموقع أو استبدال، مش فلوس — راجع حسابه قبل الاعتماد'
    if not data.get('restock'):
        return 'القطعة مارجعتش المخزون على الموقع (تالفة؟) — راجعها قبل الاعتماد'
    if abs(ret.total_amount - _money(data.get('amount'))) > 1:
        return f"قيمة المرتجع هنا {ret.total_amount} والموقع رجّع {_money(data.get('amount'))}"
    return ''


def record_return(invoice_id, data):
    """بيرجّع dict: return_id (0 = ماتسجّلش) · posted · reason."""
    rid = _KEY_RE.sub('', str(data.get('id') or ''))[:40]
    if not rid:
        return {'return_id': 0, 'posted': False, 'reason': 'المرتجع من غير مفتاح'}
    try:
        with transaction.atomic():
            invoice = (SaleInvoice.objects.select_for_update(of=('self',))
                       .select_related('customer', 'branch').get(pk=invoice_id))
            done = invoice.return_invoices.filter(notes__contains=return_mark(rid)).first()
            if done:
                return {'return_id': done.pk, 'posted': done.status == 'posted',
                        'reason': '' if done.status == 'posted' else 'لسه مسودة — محتاج اعتماد'}
            if invoice.status != 'posted':
                return {'return_id': 0, 'posted': False,
                        'reason': f'الفاتورة #{invoice.pk} هنا لسه ماتعتمدتش، فمفيش حاجة تترجع. الغي المسودة'}
            ret = InvoiceService.create_return_invoice(
                invoice, return_items=_match_lines(invoice, data.get('items') or []),
                note=f"{return_mark(rid)} {str(data.get('reason') or '').strip()[:200]}".strip())
            reason = _why_draft(ret, data)
            if reason:
                ret.notes = f'{ret.notes}\n📝 {reason}'[:900]
                ret.save(update_fields=['notes'])
        ret_id = ret.pk
    except ValidationError as exc:
        return {'return_id': 0, 'posted': False, 'reason': _reason(exc)}
    if reason:
        return {'return_id': ret_id, 'posted': False, 'reason': reason}
    # الاعتماد لوحده: لو رفض، المسودة بتفضل موجودة بالسبب
    try:
        with transaction.atomic():
            ret = SaleInvoice.objects.select_for_update().get(pk=ret_id)
            if ret.status != 'posted':
                ret.status = 'posted'
                ret.save()   # execute_sale: المخزون يرجع + المبلغ يتشال من حساب العميل
    except ValidationError as exc:
        return {'return_id': ret_id, 'posted': False, 'reason': _reason(exc)}
    return {'return_id': ret_id, 'posted': True, 'reason': ''}


# =====================================================================
# 📦 مخزون جديد (من مدير البوتات أو لوحة الموقع)
# =====================================================================
def _product_for(item):
    sku = str(item.get('sku') or '').strip()[:100]
    product = Product.objects.filter(part_number=sku).first()
    if product:
        return product
    models = [str(m).strip().upper()[:12] for m in (item.get('models') or []) if str(m).strip()][:20]
    year = re.search(r'(19[89]|20[0-3])\d', str(item.get('car') or ''))
    return Product.objects.create(
        part_number=sku, name=str(item.get('name') or sku).strip()[:200],
        condition='used' if item.get('condition') == 'used' else 'new',
        part_category=_CATEGORY.get(item.get('category'), ''),
        car_model=(', '.join(models) or str(item.get('car') or '').strip() or '-')[:100],
        car_year=year.group(0) if year else '-', chassis_compatibility=models or None,
        retail_price=_money(item.get('price')), purchase_price=_money(item.get('cost')),
    )


def record_stock_in(data, branch):
    """فاتورة شراء واحدة بكل القطع. بيرجّع purchase_id · posted · reason."""
    ref = _KEY_RE.sub('', str(data.get('ref') or ''))[:40]
    items = [i for i in (data.get('items') or [])[:20] if isinstance(i, dict)]
    if not ref or not items:
        raise ValidationError('المخزون الجديد من غير مفتاح أو قطع')
    # الفحص كله قبل أي حفظ: إشارة المنتج بتبعته للموقع فوراً حتى لو الباقي اترفض
    for item in items:
        sku = str(item.get('sku') or '').strip()
        if not sku or not _qty(item.get('qty')):
            raise ValidationError(f"«{item.get('name') or '؟'}» من غير كمية أو SKU")
        if item.get('existing') and not Product.objects.filter(part_number=sku).exists():
            raise ValidationError(f'القطعة {sku} مش موجودة هنا')
    mark = f'FixIt-IN {ref}'   # bidding_ref مابيستخدمش غير مع is_b2b_secured، فهو مكان المفتاح
    reason = ''
    with transaction.atomic():
        # 🔒 نفس المفتاح في نفس اللحظة (إعادة محاولة) يستنى الأول يخلص
        type(branch).objects.select_for_update().get(pk=branch.pk)
        inv = PurchaseInvoice.objects.filter(bidding_ref=mark).first()
        if inv is None:
            name = next((str(i.get('vendor')).strip()[:200] for i in items if i.get('vendor')), '') or SITE_VENDOR
            vendor = (Vendor.objects.filter(name__iexact=name).order_by('pk').first()
                      or Vendor.objects.create(name=name, company_details='اتسجّل من موقع FixIt'))
            inv = PurchaseInvoice.objects.create(vendor=vendor, branch=branch, status='draft', bidding_ref=mark)
            for item in items:
                qty, cost = _qty(item.get('qty')), _money(item.get('cost'))
                if cost <= 0:
                    reason = f"«{item.get('name')}» من غير تكلفة — اكتبها واعتمد الفاتورة"
                product = _product_for(item)
                price = _money(item.get('price'))
                if price > 0 and price != product.retail_price:
                    product.retail_price = price
                    product.save(update_fields=['retail_price'])
                PurchaseInvoiceItem.objects.create(invoice=inv, product=product, quantity=qty,
                                                   cost_price=max(cost, Decimal('0.01')))
            inv.update_total()
    if inv.status == 'posted':
        return {'purchase_id': inv.pk, 'posted': True, 'reason': ''}
    if not data.get('post'):
        reason = reason or f"سجّلها {str(data.get('by') or 'موظف')[:40]} — راجعها واعتمدها"
    if reason:
        return {'purchase_id': inv.pk, 'posted': False, 'reason': reason}
    try:
        with transaction.atomic():
            inv = PurchaseInvoice.objects.select_for_update().get(pk=inv.pk)
            inv.status = 'posted'
            inv.save()   # execute_purchase: المخزون يزيد + آجل للمورد، من غير خزنة
    except ValidationError as exc:
        return {'purchase_id': inv.pk, 'posted': False, 'reason': _reason(exc)}
    return {'purchase_id': inv.pk, 'posted': True, 'reason': ''}


def update_product(data):
    """💲 سعر البيع من الموقع (صاحب المتجر أكّده بزرار)."""
    product = Product.objects.filter(part_number=str(data.get('sku') or '').strip()).first()
    price = _money(data.get('price'))
    if product is None:
        raise ValidationError('القطعة مش موجودة في موس تك بنفس الـ SKU')
    if price <= 0:
        raise ValidationError('السعر مش صالح')
    if product.retail_price != price:
        product.retail_price = price
        product.save(update_fields=['retail_price'])   # الإشارة بتبعت المنتج للموقع بالسعر الجديد
    return {'product_id': product.pk}
