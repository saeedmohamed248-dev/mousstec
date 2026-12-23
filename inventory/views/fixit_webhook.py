"""
🛒 استقبال طلبات موقع FixIt الإلكتروني
=======================================
لما عميل يعمل أوردر على الموقع، الموقع يبعت الطلب هنا فيتسجل
كفاتورة بيع (مسودة/عرض سعر) باسم العميل.

الموقع بيبعت `event`:
  • new (أو فاضي) — مسودة جديدة.
  • confirmed     — الأدمن أكّد الطلب: الفاتورة تتعتمد لوحدها (المخزون يتخصم والمبلغ
                    آجل على العميل). مفيش أي خزنة بتتحرك — التحصيل بيتسجّل بإيد الكاشير.
                    لو فيه أي شك (قطعة مش متسجلة، مخزون ناقص، الإجمالي مش مطابق)
                    بتفضل مسودة وبنرجّع السبب للموقع.
  • cancelled     — المسودة تتعلّم ملغية؛ ولو كانت اتعتمدت بنرجّع needs_return
                    (المرتجع قرار محاسب، مابيتعملش لوحده).

  • returned      — مرتجع اتوافق عليه على الموقع ⇒ فاتورة مرتجع هنا (services/fixit_inbound.py).
  • stock_in / product — مخزون جديد (فاتورة شراء) أو سعر جديد، ومن غير طلب.

الرابط: POST /inventory/webhooks/fixit/order/
الحماية: هيدر X-Sync-Secret لازم يساوي FIXIT_SYNC_SECRET.
"""
import json
import logging
import os
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ..models import Branch, Customer, Inventory, Product, SaleInvoice, SaleInvoiceItem
from ..services import fixit_inbound
from erp_core.localization import current_tenant_symbol as _sym

logger = logging.getLogger('mouss_tec_core')


def _secret():
    return getattr(settings, 'FIXIT_SYNC_SECRET', None) or os.environ.get('FIXIT_SYNC_SECRET')


CANCEL_MARK = '❌ اتلغى من الموقع'
_UAE_RE = re.compile(r'إمارات|امارات|uae|dubai|دبي', re.I)


def _money(value):
    try:
        amount = Decimal(str(value if value not in (None, '') else 0))
    except InvalidOperation:
        return Decimal('0')
    return amount if amount.is_finite() else Decimal('0')


def _order_goods_total(order):
    """صافي تمن القطع زي ما العميل هيدفعه: الإجمالي من غير الشحن ورسوم الفيزا."""
    return _money(order.get('total')) - _money(order.get('shipping')) - _money(order.get('cardFee'))


def _branch_for(invoice, needed):
    """فرع الفاتورة لو فيه الكميات كلها، وإلا أول فرع مصري فيه الكل (الجملة/الإمارات لأ)."""
    def covers(branch):
        stock = dict(Inventory.objects.filter(branch=branch, product_id__in=needed)
                     .values_list('product_id', 'quantity'))
        return all((stock.get(pid) or 0) >= qty for pid, qty in needed.items())

    if covers(invoice.branch):
        return invoice.branch
    for branch in Branch.objects.exclude(pk=invoice.branch_id).order_by('id'):
        if not _UAE_RE.search(f"{branch.name} {branch.location or ''}") and covers(branch):
            return branch
    return None


def _post_confirmed(invoice_id, order):
    """يعتمد فاتورة طلب الموقع. بيرجّع '' لو اتعتمدت، أو سبب إنها فضلت مسودة."""
    try:
        with transaction.atomic():
            invoice = (SaleInvoice.objects.select_for_update(of=('self',))
                       .select_related('customer', 'branch').get(pk=invoice_id))
            if invoice.status == 'posted':
                return ''   # اتعتمدت قبل كده (من هنا أو بإيد الكاشير)
            if invoice.status != 'quotation':
                return 'الفاتورة بقت أمر شغل — كمّلها من موس تك'
            if invoice.customer.is_walk_in:
                return 'العميل «نقدي» ومينفعش يتسجّل عليه آجل'
            if '⚠️ قطع مش متسجلة' in (invoice.notes or ''):
                return 'فيه قطع في الطلب مش متسجلة هنا بنفس الـ SKU'
            lines = list(invoice.items.all())
            if not lines:
                return 'الفاتورة من غير أصناف'
            if any(line.get('preorder') for line in order.get('items') or []):
                return 'الطلب فيه قطعة محجوزة من شحنة لسه ماوصلتش'

            goods = _order_goods_total(order)
            if goods <= 0:
                return 'إجمالي الطلب صفر — راجع الخصومات'
            # خصومات الموقع (كوبون/نقاط/كاش باك) بتنزل خصم على الفاتورة علشان الإجمالي يطابق اللي العميل هيدفعه
            invoice.update_total()
            diff = _money(invoice.total_amount) - goods
            if diff > 0 and not invoice.discount and not invoice.tax_percentage:
                invoice.discount = diff
                invoice.save(update_fields=['discount'])
                invoice.update_total()
            if abs(_money(invoice.total_amount) - goods) > 1:
                return f'إجمالي الفاتورة {invoice.total_amount} مش مطابق لطلب الموقع {goods}'

            needed = {}
            for line in lines:
                needed[line.product_id] = needed.get(line.product_id, 0) + line.quantity
            branch = _branch_for(invoice, needed)
            if branch is None:
                return 'المخزون مش مكفّي في فرع واحد'
            invoice.branch = branch
            extra = []
            if _money(order.get('shipping')) > 0:
                extra.append(f"🚚 شحن {order['shipping']} {_sym()} (مش داخل في إجمالي الفاتورة)")
            if _money(order.get('cardFee')) > 0:
                extra.append(f"💳 رسوم فيزا {order['cardFee']} {_sym()} (مش داخلة في إجمالي الفاتورة)")
            extra.append('✅ اتعتمدت تلقائي بعد تأكيد الطلب على الموقع')
            invoice.notes = '\n'.join([invoice.notes or '', *extra]).strip()
            invoice.status = 'posted'
            invoice.save()   # execute_sale: مخزون + آجل على العميل + القيد — وأي رفض بيرجّع كله
        return ''
    except ValidationError as exc:
        return '؛ '.join(getattr(exc, 'messages', None) or [str(exc)])


def _event_response(invoice, order, event, **extra):
    if event == 'confirmed':
        reason = _post_confirmed(invoice.pk, order)
        if reason:
            logger.warning("FixIt order %s stays a draft (#%s): %s", order.get('number'), invoice.pk, reason)
        return JsonResponse({'ok': True, 'invoice_id': invoice.pk, 'posted': not reason,
                             'reason': reason, **extra})
    if event == 'returned':
        result = fixit_inbound.record_return(invoice.pk, order.get('ret') or {})
        if result['reason']:
            logger.warning("FixIt return %s (#%s): %s", order.get('number'), invoice.pk, result['reason'])
        return JsonResponse({'ok': True, 'invoice_id': invoice.pk, **result, **extra})
    if event == 'cancelled':
        invoice.refresh_from_db()
        if invoice.status == 'quotation' and CANCEL_MARK not in (invoice.notes or ''):
            invoice.notes = f"{CANCEL_MARK}\n{invoice.notes or ''}".strip()
            invoice.save(update_fields=['notes'])
        needs_return = invoice.status != 'quotation' and not invoice.return_invoices.exists()
        return JsonResponse({'ok': True, 'invoice_id': invoice.pk, 'needs_return': needs_return, **extra})
    return JsonResponse({'ok': True, 'invoice_id': invoice.pk, **extra})


def _site_branch():
    branch_id = getattr(settings, 'FIXIT_BRANCH_ID', None) or os.environ.get('FIXIT_BRANCH_ID')
    return Branch.objects.filter(pk=branch_id).first() if branch_id else Branch.objects.first()


def _standalone_event(event, data):
    """مخزون جديد أو سعر جديد — مش مربوطين بطلب."""
    try:
        if event == 'product':
            return JsonResponse({'ok': True, **fixit_inbound.update_product(data)})
        branch = _site_branch()
        if not branch:
            return JsonResponse({'error': 'no branch configured'}, status=500)
        return JsonResponse({'ok': True, **fixit_inbound.record_stock_in(data, branch)})
    except ValidationError as exc:
        return JsonResponse({'error': '؛ '.join(getattr(exc, 'messages', None) or [str(exc)])}, status=400)


@csrf_exempt
@require_POST
def fixit_order_webhook(request):
    secret = _secret()
    # 🐛 [FIX]: مقارنة السر بـ != بتسرّب طوله/بدايته بالتوقيت — compare_digest ثابتة الزمن.
    import hmac as _hmac
    if not secret or not _hmac.compare_digest(
            (request.headers.get('X-Sync-Secret') or '').encode(), secret.encode()):
        return JsonResponse({'error': 'unauthorized'}, status=401)

    try:
        order = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'invalid json'}, status=400)

    event = str(order.get('event') or 'new')
    if event in ('stock_in', 'product'):
        return _standalone_event(event, order)

    number = str(order.get('number') or '').strip()
    customer_data = order.get('customer') or {}
    items = order.get('items') or []
    if not number or not customer_data.get('phone') or not items:
        return JsonResponse({'error': 'missing number/customer/items'}, status=400)

    # Idempotency: نفس الطلب ميتسجلش مرتين
    marker = f"[FixIt {number}]"
    existing = (SaleInvoice.objects.filter(notes__contains=marker, is_return=False)
                .order_by('id').first())
    if existing:
        return _event_response(existing, order, event, duplicate=True)
    if event == 'cancelled':
        return JsonResponse({'ok': True, 'invoice_id': None, 'needs_return': False})
    if event == 'returned':   # الطلب ماتسجّلش هنا أصلاً ⇒ مفيش بيع يترجع
        return JsonResponse({'ok': True, 'invoice_id': None, 'return_id': 0, 'posted': False,
                             'reason': 'الطلب ده مش متسجّل في موس تك أصلاً'})

    branch = _site_branch()
    if not branch:
        return JsonResponse({'error': 'no branch configured'}, status=500)

    with transaction.atomic():
        # 🐛 [FIX]: get_or_create بالرقم الخام ('010…') مابيلاقيش العميل المتخزّن
        #    ('+2010…') فبيحاول ينشئه تاني ويقع على قيد التفرّد — طلب عميل قديم
        #    من الموقع كان بيضيع بـ 500.
        customer, _ = Customer.get_or_create_by_phone(
            str(customer_data['phone']).strip(),
            defaults={'name': customer_data.get('name') or 'عميل الموقع'},
        )

        missing = []
        note_lines = [
            f"{marker} طلب من الموقع الإلكتروني 🛒",
            f"الدفع: {order.get('payment', 'cod')} — الإجمالي بالموقع: {order.get('total', '?')} {_sym()}",
            f"العنوان: {customer_data.get('city', '')} {customer_data.get('address', '')}".strip(),
        ]
        # 💵 «عربون والباقي عند الاستلام»: الكاشير لازم يعرف هيحصّل كام من المندوب
        if order.get('payment') == 'deposit':
            note_lines.append(
                f"💵 عربون {order.get('deposit', '?')} {_sym()} (تحويل) — "
                f"الباقي {order.get('balanceDue', '?')} {_sym()} كاش عند الاستلام"
            )
        if order.get('coupon'):
            note_lines.append(f"كوبون: {order['coupon']} (خصم {order.get('discount', 0)} {_sym()})")
        if order.get('notes'):
            note_lines.append(f"ملاحظات العميل: {order['notes']}")

        invoice = SaleInvoice.objects.create(
            invoice_type='sale',
            sales_channel='website',  # 🛒 أوردر من الموقع الإلكتروني
            status='quotation',  # مسودة — تُعتمد يدوياً بعد المراجعة فيخصم المخزون
            customer=customer,
            branch=branch,
            notes='',  # بتتحدث تحت بعد معرفة النواقص
        )

        chosen_pns = []  # 🔢 البارت نمبر اللي العميل اختاره لكل صنف (لو اختار)
        for line in items:
            product = Product.objects.filter(part_number=str(line.get('sku') or '').strip()).first()
            if not product:
                missing.append(f"{line.get('name', '?')} ({line.get('sku', '?')}) ×{line.get('qty', 1)}")
                continue
            SaleInvoiceItem.objects.create(
                invoice=invoice,
                product=product,
                quantity=int(line.get('qty') or 1),
                unit_price=line.get('price') or product.retail_price,
            )
            # لو العميل اختار بارت نمبر مختلف عن الأساسي، نسجّله في الملاحظات
            chosen_pn = str(line.get('partNumber') or '').strip()
            if chosen_pn and chosen_pn != product.part_number:
                chosen_pns.append(f"{product.name}: {chosen_pn}")

        if chosen_pns:
            note_lines.append("🔢 بارت نمبر اللي اختاره العميل: " + " | ".join(chosen_pns))
        if missing:
            note_lines.append("⚠️ قطع مش متسجلة بنفس الـ SKU هنا: " + " | ".join(missing))
        invoice.notes = "\n".join(note_lines)
        invoice.save(update_fields=['notes'])
        invoice.update_total()

    logger.info("FixIt order %s received as invoice #%s (%d items, %d missing)",
                number, invoice.pk, len(items) - len(missing), len(missing))
    return _event_response(invoice, order, event, missing_skus=missing)
