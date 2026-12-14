"""🤖 طلبات متجر الروبوتات: إنشاء الطلب، الدفع بـ Paymob، والإشعارات."""
import json
import logging
from decimal import Decimal

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import RobotOrder

logger = logging.getLogger('mouss_tec_core')
CACHE_PREFIX = 'paymob_robot'


def base_url():
    return (getattr(settings, 'PRINT_MARKET_BASE_URL', '') or 'https://mousstec.com').rstrip('/')


def quote(product, kind='preorder', quantity=1, design=None, addon_keys=(), settings=None):
    """💰 حسبة الطلب: {'hardware', 'monthly', 'pay_now'} — نفس الحسبة في الصفحة (JS) وعند الحفظ.

    hardware = سعر الروبوت + زيادة الديزاين (لكل روبوت).
    monthly  = اشتراك موس الأساسي + الإضافات المختارة (لكل روبوت).
    pay_now  = الشراء: hardware × الكمية · الحجز: نسبة العربون من hardware (أو عربون ثابت لو مفيش سعر) ·
               عرض السعر: 0.
    """
    from .models import RobotAddon, RobotStoreSettings
    s = settings or RobotStoreSettings.load()
    q = max(1, int(quantity or 1))
    design_extra = (design.price_egp if design is not None else Decimal('0')) or Decimal('0')
    hardware = (product.price_egp + design_extra) if product.price_egp else Decimal('0')
    addons = list(RobotAddon.objects.filter(key__in=list(addon_keys), is_active=True))
    monthly = (product.monthly_egp or Decimal('0')) + sum((a.monthly_egp or Decimal('0')) for a in addons)
    if kind == 'buy' and product.can_buy:
        pay_now = hardware * q
    elif kind == 'preorder' and hardware and s.deposit_percent:
        pay_now = (hardware * q * Decimal(s.deposit_percent) / 100).quantize(Decimal('1'))
    elif kind == 'preorder' and product.deposit_egp:
        pay_now = product.deposit_egp * q
    else:
        pay_now = Decimal('0')
    return {'hardware': hardware, 'monthly': monthly, 'pay_now': pay_now, 'addons': addons}


def amount_for(product, kind, quantity, design=None, addon_keys=()):
    """المطلوب دفعه أونلاين دلوقتي (راجع quote)."""
    return quote(product, kind, quantity, design, addon_keys)['pay_now']


def admin_link(order):
    """🔗 مكان الطلب في السوبر أدمن (/superadmin/robots/) — اللينك اللي في إشعار صاحب المنصة.

    🐛 [FIX]: الإشعار كان بيودّي لـ /admin/robot_store/... ودي «مصيدة البوتات» (admin_honeypot) ⇒
    صاحب المنصة يدوس على اللينك من الإيميل/الواتساب يلاقي «403 Forbidden» بدل الطلب.
    """
    return f'/superadmin/robots/?tab=orders#order-{order.pk}'


def notify_new_order(order):
    from clients.services.owner_notify import notify_owner
    kind = order.get_kind_display()
    extra = ''
    if order.design_id:
        extra += f'الديزاين: {order.design.name}\n'
    if order.addons:
        extra += f'الإضافات: {order.addons}\n'
    if order.monthly_egp:
        extra += f'الاشتراك الشهري: {order.monthly_egp} ج.م\n'
    notify_owner(
        f'🤖 طلب روبوت جديد ({kind}) — {order.product.name}',
        (f'{order.full_name} — {order.phone} — {order.email}\n'
         f'{order.company or ""} {order.city or ""} {order.country or ""}\n'
         f'الكمية: {order.quantity} — المطلوب دفعه: {order.amount_egp} ج.م\n{extra}{order.notes}'),
        path=admin_link(order),
    )


def _email_customer(order, subject, body):
    if not order.email:   # الإيميل اختياري — من غيره بنأكد بالتليفون/واتساب
        return

    def go():
        try:
            send_mail(subject, body, None, [order.email], fail_silently=True)
        except Exception:  # noqa: BLE001
            logger.exception('[ROBOTS] customer email failed')
    transaction.on_commit(go)


def confirm_to_customer(order):
    p = order.product
    if order.kind == 'quote':
        body = (f'أهلاً {order.full_name}،\n\nوصلنا طلب عرض السعر لـ {order.quantity} × {p.name}. '
                f'فريق Mouss Tec هيبعتلك العرض خلال يوم عمل.\n')
    elif order.status == 'paid':
        body = (f'أهلاً {order.full_name}،\n\nدفعتك ({order.paid_egp} ج.م) وصلت لـ {p.name}. '
                f'هنكلمك على {order.phone} نرتّب التسليم.\n')
    elif order.kind == 'buy':
        body = (f'أهلاً {order.full_name}،\n\nطلب شراء {p.name} وصلنا. '
                f'هنكلمك على {order.phone} نأكد الدفع والتسليم.\n')
    elif p.status == 'coming_soon':
        body = (f'أهلاً {order.full_name}،\n\nاهتمامك بـ {p.name} اتسجّل. '
                f'هنبلغك أول ما ينزل.\n')
    else:
        body = (f'أهلاً {order.full_name}،\n\nحجزك لـ {p.name} اتسجّل. '
                f'هنكلمك على {order.phone} نأكد التفاصيل.\n')
    if order.kind != 'quote' and p.status != 'coming_soon':
        from .models import RobotStoreSettings
        body += f'\n{RobotStoreSettings.load().delivery_note}\n'
    body += f'\nرقم الطلب: {str(order.code)[:8]}\n{base_url()}{p.get_absolute_url()}\n\n— فريق Mouss Tec'
    _email_customer(order, f'🤖 Mouss Tec Robots — {p.name}', body)


def start_payment(order):
    """يرجّع رابط صفحة الدفع، أو يرفع RuntimeError برسالة للعميل."""
    from billing.services.paymob import create_iframe_url
    url = create_iframe_url(
        amount_egp=order.amount_egp, customer_phone=order.phone, customer_name=order.full_name,
        customer_email=order.email, order_ref=f'robot_{order.pk}',
        item_name=f'Mouss Tec Robot — {order.product.name_en or order.product.slug}'[:50],
        metadata={'order_code': str(order.code)}, cache_key_prefix=CACHE_PREFIX,
    )
    order.status = 'awaiting_payment'
    order.save(update_fields=['status'])
    return url


def handle_paymob(request, order_id, meta):
    """💳 نتيجة Paymob لطلب روبوت (التوقيع اتراجع قبلها في paymob_callback)."""
    from django.http import JsonResponse
    from django.shortcuts import redirect

    qs = RobotOrder.objects.select_related('product')
    order = (qs.filter(code=meta['order_code']).first() if meta.get('order_code')
             else qs.filter(pk=meta.get('order_pk')).first())
    if order is None:
        logger.error('[ROBOTS] paymob order %s: no robot order for %s', order_id, meta)
        return JsonResponse({'error': 'order'}, status=404) if request.method == 'POST' else redirect('/robots/')
    data = request.GET.dict() if request.method == 'GET' else (json.loads(request.body or b'{}') or {})
    obj = data.get('obj') if isinstance(data.get('obj'), dict) else {}
    success = str(data.get('success', obj.get('success', 'false'))).lower() == 'true'
    thanks = f'/robots/order/{order.code}/'
    if request.method == 'GET':
        return redirect(thanks + ('' if success else '?payment=failed'))
    if not success:
        return JsonResponse({'status': 'declined'})
    try:
        paid_cents = int(obj.get('amount_cents') or data.get('amount_cents') or 0)
    except (TypeError, ValueError):
        paid_cents = 0
    with transaction.atomic():
        order = RobotOrder.objects.select_for_update().select_related('product').get(pk=order.pk)
        if order.status == 'paid':
            return JsonResponse({'status': 'duplicate'})
        # 🐛 [FIX]: لما الكاش يخلص، رقم طلب الروبوت بيتقري من merchant_order_id وده مش موقّع —
        #    فدفعة واحدة قديمة كانت ممكن تتعاد وتعلّم طلب روبوت تاني «مدفوع». كل دفعة Paymob لطلب واحد.
        if RobotOrder.objects.filter(paymob_order_id=str(order_id)).exclude(pk=order.pk).exists():
            logger.error('[ROBOTS] paymob order %s already paid another robot order (target=%s)',
                         order_id, order.pk)
            return JsonResponse({'status': 'duplicate'})
        if paid_cents < int((order.amount_egp * 100).to_integral_value()):
            logger.error('[ROBOTS] amount mismatch order=%s paid=%s', order.pk, paid_cents)
            return JsonResponse({'status': 'amount_mismatch'}, status=400)
        order.status = 'paid'
        order.paid_egp = Decimal(paid_cents) / 100
        order.paid_at = timezone.now()
        order.paymob_order_id = str(order_id)
        order.save(update_fields=['status', 'paid_egp', 'paid_at', 'paymob_order_id'])
    from clients.services.owner_notify import notify_owner
    notify_owner(f'💳 دفعة روبوت وصلت — {order.product.name}',
                 f'{order.full_name} — {order.phone} — {order.paid_egp} ج.م ({order.get_kind_display()})',
                 path=admin_link(order))
    confirm_to_customer(order)
    # 📣 الدفعة وصلت ⇒ «Purchase» بالمبلغ لفيسبوك — ده اللي حملة الروبوت تتحسّن عليه
    try:
        from clients.services import meta_capi
        meta_capi.send_contact('Purchase', event_id=f'rob-pay-{order.code}', email=order.email,
                               phone=order.phone, external_id=f'robot-order-{order.pk}',
                               value=order.paid_egp, currency='EGP',
                               source_url=f'{base_url()}{order.product.get_absolute_url()}')
    except Exception:
        logger.exception('[META_CAPI] robot Purchase failed for %s', order.pk)
    return JsonResponse({'status': 'ok'})
