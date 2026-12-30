"""🛒 السلة والطلب والدفع للمنتجات اللي عليها سعر (ميداليات وكوستر رمضان 3D).

الخطوات عند العميل: صفحة المنتج «أضف للسلة» ⇒ /ramadan/cart/ (الكميات + بياناته + طريقة الدفع) ⇒ «اطلب»
⇒ /ramadan/order/<كود>/ (المبلغ ورقم فودافون كاش وعنوان إنستاباي + رفع سكرين التحويل).

⚠️ السكرين عمره ما بيأكّد الدفع: الطلب بيفضل «مستني مراجعة التحويل» لحد ما حد من الفريق يتأكد إن الفلوس
وصلت فعلاً ويدوس «الفلوس وصلت» من /superadmin/catalog/orders/.
"""
from __future__ import annotations

import logging
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from clients import catalog_cart, catalog_options
from clients.models import CatalogItem, CatalogOrder
from clients.permissions import platform_owner_required
from clients.services import catalog_request_desk as desk
from clients.services.price_board import GOVERNORATES

from ._shared import _marketplace_auth

logger = logging.getLogger('mouss_tec_core')

ORDER_LIMIT_PER_HOUR = 10
RECEIPT_LIMIT_PER_HOUR = 15
RECEIPT_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.heic', '.pdf')
RECEIPT_MAX = 10 * 1024 * 1024
ATTACHMENT_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.heic', '.pdf', '.ai', '.eps', '.psd', '.svg', '.cdr')
ATTACHMENT_MAX = 15 * 1024 * 1024
GOV_NAMES = [ar for _k, ar, _en in GOVERNORATES]
# الحالات اللي العميل يقدر يرفع فيها سكرين (أو يغيّره)
RECEIPT_OPEN = ('awaiting_payment', 'payment_check')


def payment_accounts():
    """رقم فودافون كاش وعنوان إنستاباي — من إعدادات الموقع (نفس اللي في صفحات الدفع التانية)."""
    return {
        'vodafone': getattr(settings, 'PRINT_MARKET_VODAFONE_CASH_NUMBER', '') or '',
        'instapay': getattr(settings, 'INSTAPAY_HANDLE', '') or '',
        'instapay_link': getattr(settings, 'INSTAPAY_LINK', '') or '',
    }


def _digits(s):
    return ''.join(ch for ch in (s or '').translate(desk._ARABIC_DIGITS) if ch.isdigit())


def _color_label(item, key):
    """اسم اللون بالعربي لو اللون من ألوان المنتج، وإلا فاضي."""
    if key and key in {k for k, _l, _h in catalog_options.item_options(item).get('colors', [])}:
        return catalog_options.COLORS[key][0]
    return ''


def _cart_lines(request):
    """السلة من الـ session ⇒ سطور بسعر النهارده من الداتابيز (والمنتج اللي اتقفل بيتشال)."""
    cart = catalog_cart.get_cart(request)
    codes = [e['code'] for e in cart]
    items = {str(it.item_code): it for it in CatalogItem.objects.select_related('store').filter(
        item_code__in=codes, is_active=True, store__is_active=True)}
    entries, kept = [], []
    for e in cart:
        it = items.get(e['code'])
        if it is None or catalog_cart.item_prices(it) is None:
            continue
        kept.append(e)
        entries.append((it, e['qty'], e['text'], _color_label(it, e['color'])))
    if len(kept) != len(cart):
        catalog_cart.save_cart(request, kept)
    lines, total = catalog_cart.price_lines(entries)
    for i, line in enumerate(lines):
        line['idx'] = i
        line['image'] = line['item'].image
    return lines, total


@require_POST
def cart_add(request, item_code):
    item = get_object_or_404(CatalogItem.objects.select_related('store'), item_code=item_code,
                             is_active=True, store__is_active=True)
    color = (request.POST.get('color') or '').strip()
    if color and color not in {k for k, _l, _h in catalog_options.item_options(item).get('colors', [])}:
        color = ''
    err = catalog_cart.add_to_cart(request, item, request.POST.get('qty'), request.POST.get('text'), color)
    if err:
        request.session['cart_error'] = err
        return redirect(f'/marketplace/catalog/item/{item.item_code}/#buy')
    return redirect('/ramadan/cart/?added=1')


def _notify(order_id, kind):
    """🔔 إيميل + واتساب لصاحب المنصة (نفس قنوات طلبات الأسعار). kind: 'new' أو 'receipt'."""
    try:
        o = CatalogOrder.objects.get(pk=order_id)
        if o.is_test:
            return
        link = f"https://{getattr(settings, 'BASE_DOMAIN', 'mousstec.com')}/superadmin/catalog/orders/?q={o.ref}"
        if kind == 'receipt':
            head = f"💵 العميل رفع سكرين التحويل — {o.ref}"
            tail = "⚠️ اتأكد إن الفلوس وصلت فعلاً قبل ما تدوس «الفلوس وصلت» — السكرين لوحده مش تأكيد."
        else:
            head = f"🛒 طلب جديد من صفحة رمضان 3D — {o.ref}"
            tail = "العميل لسه هيحوّل ويرفع السكرين."
        rows = [f"• {line['title']} × {line['qty']}" + (f" — «{line['text']}»" if line.get('text') else '')
                for line in o.lines]
        lines = [head, f"العميل: {o.name} — {o.phone}", f"المحافظة: {o.governorate}",
                 f"الإجمالي: {o.total_int} ج.م ({o.get_payment_method_display()})", *rows]
        if kind == 'receipt':
            lines.append(f"المحوّل منه: {o.sender_phone}" + (f" · رقم العملية: {o.txn_reference}" if o.txn_reference else ''))
        lines.append(tail)
        body = '\n'.join(lines) + f"\n\n{link}"
        email_ok = None
        to = getattr(settings, 'CATALOG_NOTIFY_EMAIL', '') or getattr(settings, 'SUPPORT_INBOX_EMAIL', '')
        if to:
            try:
                from django.core.mail import EmailMessage
                msg = EmailMessage(subject=f"[Mousstec 🛒] {head}", body=body,
                                   from_email=settings.DEFAULT_FROM_EMAIL, to=[to])
                msg.encoding = 'utf-8'
                email_ok = bool(msg.send(fail_silently=False))
            except Exception as e:  # noqa: BLE001 — الطلب اتسجّل، الإشعار مايوقفهوش
                logger.warning('[CATALOG_ORDER] %s email failed: %s', o.pk, e)
                email_ok = False
        wa_ok = None
        wa_to = getattr(settings, 'CATALOG_NOTIFY_WHATSAPP', '') or getattr(settings, 'SUPPORT_WHATSAPP', '')
        if wa_to:
            try:
                from clients.services.whatsapp_notify import send_platform_whatsapp
                wa_ok = bool(send_platform_whatsapp(wa_to, text=body[:1500]))
            except Exception:  # noqa: BLE001
                logger.warning('[CATALOG_ORDER] %s whatsapp failed', o.pk)
                wa_ok = False
        CatalogOrder.objects.filter(pk=o.pk).update(notified_email=email_ok, notified_whatsapp=wa_ok)
    except Exception:
        logger.exception('[CATALOG_ORDER] notify failed for %s', order_id)


def notify_async(order_id, kind):
    if getattr(settings, 'CATALOG_NOTIFY_SYNC', False):   # الاختبارات
        _notify(order_id, kind)
        return
    import threading

    from django.db import connection

    def _run():
        try:
            _notify(order_id, kind)
        finally:
            connection.close()

    threading.Thread(target=_run, daemon=True).start()


def _log_event(text, order):
    try:
        from clients.models import PlatformEvent
        PlatformEvent.objects.create(event_type='other', tenant_schema='public', tenant_name='Marketplace',
                                     description=text[:250], metadata={'catalog_order': str(order.order_code)})
    except Exception:  # noqa: BLE001
        logger.exception('[CATALOG_ORDER] event log failed')


def _rate_limited(request, prefix, limit):
    from erp_core.client_ip import client_ip
    ip = client_ip(request)
    key = f'{prefix}:{ip or "x"}'
    if cache.get(key, 0) >= limit:
        return ip, True
    cache.set(key, cache.get(key, 0) + 1, 3600)
    return ip, False


def cart_view(request):
    """🛒 السلة: تعديل الكميات/الشيل + بيانات العميل + «اطلب»."""
    customer = _marketplace_auth(request)
    errors = []
    form = {'name': getattr(customer, 'full_name', '') or '',
            'phone': (getattr(customer, 'phone', '') or '').replace('+20', '0'),
            'governorate': '', 'address': '', 'notes': '', 'payment_method': 'instapay'}
    if request.method == 'POST':
        action = request.POST.get('action', '')
        cart = catalog_cart.get_cart(request)
        if action == 'update':
            new = []
            for i, e in enumerate(cart):
                if request.POST.get(f'remove_{i}'):
                    continue
                qty = catalog_cart._clean_qty(request.POST.get(f'qty_{i}', e['qty']))
                if qty > 0:
                    new.append({**e, 'qty': qty})
            catalog_cart.save_cart(request, new)
            return redirect('/ramadan/cart/#cart')
        if action.startswith('remove_'):
            idx = action[len('remove_'):]
            catalog_cart.save_cart(request, [e for i, e in enumerate(cart) if str(i) != idx])
            return redirect('/ramadan/cart/#cart')
        if action == 'checkout':
            form = {k: ' '.join((request.POST.get(k) or '').split()) for k in
                    ('name', 'phone', 'governorate', 'address', 'payment_method')}
            form['notes'] = (request.POST.get('notes') or '').strip()
            lines, total = _cart_lines(request)
            if not lines:
                errors.append(_('السلة فاضية — اختار منتج الأول.'))
            if len(form['name']) < 2:
                errors.append(_('اكتب اسمك عشان نعرف نكلمك.'))
            if not 8 <= len(_digits(form['phone'])) <= 15:
                errors.append(_('رقم الموبايل مش مظبوط — اكتبه زي 01012345678.'))
            if form['governorate'] not in GOV_NAMES:
                errors.append(_('اختار المحافظة.'))
            if len(form['address']) < 5:
                errors.append(_('اكتب العنوان بالتفصيل عشان التوصيل.'))
            if form['payment_method'] not in dict(CatalogOrder.PAYMENT_METHODS):
                errors.append(_('اختار طريقة الدفع.'))
            upload = request.FILES.get('attachment')
            if upload:
                ext = os.path.splitext(upload.name or '')[1].lower()
                if ext not in ATTACHMENT_EXT:
                    errors.append(_('نوع الملف ده مش مدعوم — ابعت صورة أو PDF أو ملف تصميم (AI / PSD / EPS / SVG).'))
                elif upload.size > ATTACHMENT_MAX:
                    errors.append(_('الملف أكبر من ١٥ ميجا — صغّره أو ابعته على الواتساب بعد ما نكلمك.'))
            if not errors:
                ip, limited = _rate_limited(request, 'catalog_order', ORDER_LIMIT_PER_HOUR)
                if limited:
                    errors.append(_('بعتّ طلبات كتير في وقت قصير — استنى شوية وجرّب تاني.'))
            if not errors:
                with transaction.atomic():
                    order = CatalogOrder.objects.create(
                        store=lines[0]['item'].store, customer=customer,
                        name=form['name'][:120], phone=form['phone'][:30], governorate=form['governorate'][:40],
                        address=form['address'][:300], notes=form['notes'][:2000],
                        lines=catalog_cart.snapshot(lines), total=total,
                        payment_method=form['payment_method'], attachment=upload or None, ip_address=ip,
                    )
                    transaction.on_commit(lambda: notify_async(order.pk, 'new'))
                _log_event(f'🛒 طلب شراء {order.ref}: {order.total_int} ج.م — {order.name[:40]}', order)
                catalog_cart.save_cart(request, [])
                mine = request.session.get('catalog_orders') or []
                request.session['catalog_orders'] = ([str(order.order_code)] + mine)[:10]
                return redirect(f'/ramadan/order/{order.order_code}/')
    lines, total = _cart_lines(request)
    return render(request, 'clients/ramadan_shop/cart.html', {
        'lines': lines, 'total': total, 'form': form, 'errors': errors, 'governorates': GOV_NAMES,
        'added': request.GET.get('added') == '1', 'methods': CatalogOrder.PAYMENT_METHODS,
        'needs_logo': any(line['kind'] == 'business' for line in lines),
    })


def order_page(request, order_code):
    """💵 صفحة الطلب: المبلغ وأرقام التحويل + رفع السكرين. اللينك نفسه هو المفتاح (UUID)."""
    order = get_object_or_404(CatalogOrder, order_code=order_code)
    errors = []
    form = {'sender_phone': order.sender_phone or order.phone, 'txn_reference': order.txn_reference}
    if request.method == 'POST':
        if order.status not in RECEIPT_OPEN:
            raise Http404
        form = {k: ' '.join((request.POST.get(k) or '').split()) for k in ('sender_phone', 'txn_reference')}
        method = request.POST.get('payment_method', order.payment_method)
        if method not in dict(CatalogOrder.PAYMENT_METHODS):
            method = order.payment_method
        upload = request.FILES.get('receipt')
        if not upload:
            errors.append(_('ارفع سكرين التحويل.'))
        else:
            ext = os.path.splitext(upload.name or '')[1].lower()
            if ext not in RECEIPT_EXT:
                errors.append(_('ارفع السكرين صورة أو PDF.'))
            elif upload.size > RECEIPT_MAX:
                errors.append(_('الصورة أكبر من ١٠ ميجا.'))
        if not 8 <= len(_digits(form['sender_phone'])) <= 15 and len(form['sender_phone']) < 5:
            errors.append(_('اكتب الرقم أو عنوان إنستاباي اللي حوّلت منه.'))
        if not errors:
            _ip, limited = _rate_limited(request, 'catalog_receipt', RECEIPT_LIMIT_PER_HOUR)
            if limited:
                errors.append(_('بعتّ كتير في وقت قصير — استنى شوية وجرّب تاني.'))
        if not errors:
            order.receipt = upload
            order.sender_phone = form['sender_phone'][:30]
            order.txn_reference = form['txn_reference'][:120]
            order.payment_method = method
            order.receipt_at = timezone.now()
            order.status = 'payment_check'       # ⚠️ مش «paid» — الفريق لازم يتأكد إن الفلوس وصلت
            order.save(update_fields=['receipt', 'sender_phone', 'txn_reference', 'payment_method',
                                      'receipt_at', 'status', 'updated_at'])
            _log_event(f'💵 سكرين تحويل {order.ref}: {order.total_int} ج.م', order)
            transaction.on_commit(lambda: notify_async(order.pk, 'receipt'))
            return redirect(f'/ramadan/order/{order.order_code}/?sent=1')
    steps = [('awaiting_payment', _('اطلب')), ('payment_check', _('حوّل وارفع السكرين')),
             ('paid', _('بنتأكد إن الفلوس وصلت')), ('in_production', _('بنطبع')), ('shipped', _('بنشحن'))]
    order_idx = [k for k, _l in CatalogOrder.STATUS_CHOICES].index(order.status)
    return render(request, 'clients/ramadan_shop/order.html', {
        'order': order, 'errors': errors, 'form': form, 'acc': payment_accounts(),
        'can_upload': order.status in RECEIPT_OPEN, 'sent': request.GET.get('sent') == '1',
        'methods': CatalogOrder.PAYMENT_METHODS, 'cancelled': order.status == 'cancelled',
        'steps': [{'label': label, 'done': i <= order_idx, 'now': key == order.status}
                  for i, (key, label) in enumerate(steps)],
    })


# ─────────────────────────── 👑 السوبر أدمن ───────────────────────────

ADMIN_TRANSITIONS = {
    # الحالة الجديدة ⇐ الحالات اللي ينفع تيجي منها
    'paid': ('awaiting_payment', 'payment_check'),
    'awaiting_payment': ('payment_check',),          # «الفلوس ماوصلتش» — العميل يرفع تاني
    'in_production': ('paid',),
    'shipped': ('paid', 'in_production'),
    'done': ('shipped', 'in_production', 'paid'),
    'cancelled': ('awaiting_payment', 'payment_check', 'paid', 'in_production'),
}


@login_required
@platform_owner_required
def orders_admin(request):
    status = request.GET.get('status', 'open')
    qs = CatalogOrder.objects.all()
    if status == 'open':
        qs = qs.exclude(status__in=('done', 'cancelled'))
    elif status in dict(CatalogOrder.STATUS_CHOICES):
        qs = qs.filter(status=status)
    else:
        status = 'all'
    q = (request.GET.get('q') or '').strip()[:80]
    if q:
        from django.db.models import Q
        cond = Q(name__icontains=q) | Q(address__icontains=q) | Q(txn_reference__icontains=q)
        ref = q.upper().replace('MT-', '')
        if ref.isdigit():
            cond |= Q(pk=int(ref))
        digits = _digits(q)
        if len(digits) >= 4:
            cond |= Q(phone__contains=digits[-9:]) | Q(sender_phone__contains=digits[-9:])
        qs = qs.filter(cond)
    counts = dict(CatalogOrder.objects.filter(is_test=False).values_list('status').annotate(n=Count('id'))
                  .values_list('status', 'n'))
    page = Paginator(qs.order_by('-created_at'), 30).get_page(request.GET.get('page'))
    for o in page.object_list:
        o.wa_number = desk.wa_digits(o.phone)
        o.phone_local = desk.local_phone(o.phone)
        o.receipt_url = o.receipt.url if o.receipt else ''
        o.receipt_is_image = bool(o.receipt) and desk.is_image(o.receipt.name)
        o.attachment_url = o.attachment.url if o.attachment else ''
        o.next_actions = [(k, label) for k, label in CatalogOrder.STATUS_CHOICES
                          if o.status in ADMIN_TRANSITIONS.get(k, ())]
    return render(request, 'clients/saas_admin/catalog_orders.html', {
        'page': page, 'status': status, 'q': q, 'acc': payment_accounts(),
        'tabs': [(k, label, counts.get(k, 0)) for k, label in CatalogOrder.STATUS_CHOICES],
        'to_check': counts.get('payment_check', 0),
    })


@login_required
@platform_owner_required
@require_POST
def order_update(request, order_id):
    order = get_object_or_404(CatalogOrder, pk=order_id)
    fields = ['updated_at']
    new = request.POST.get('status', '')
    if new and order.status in ADMIN_TRANSITIONS.get(new, ()):
        order.status = new
        fields.append('status')
        if new == 'paid':
            order.paid_confirmed_by = request.user
            order.paid_confirmed_at = timezone.now()
            fields += ['paid_confirmed_by', 'paid_confirmed_at']
        _log_event(f'🛒 {order.ref} ⇒ {order.get_status_display()} ({request.user})', order)
    if 'admin_notes' in request.POST:
        order.admin_notes = request.POST.get('admin_notes', '')[:3000]
        fields.append('admin_notes')
    if 'is_test' in request.POST:
        order.is_test = request.POST.get('is_test') == '1'
        fields.append('is_test')
    order.save(update_fields=fields)
    back = request.POST.get('next') or '/superadmin/catalog/orders/'
    return redirect(back if back.startswith('/superadmin/catalog/orders/') else '/superadmin/catalog/orders/')
