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


def amount_for(product, kind, quantity):
    """المطلوب دفعه أونلاين دلوقتي: الشراء = السعر × الكمية (الاشتراك الشهري = أول شهر)،
    الحجز = العربون × الكمية، عرض السعر = 0."""
    if kind == 'buy' and product.can_buy:
        return product.price_egp * quantity
    if kind == 'preorder' and product.deposit_egp:
        return product.deposit_egp * quantity
    return Decimal('0')


def notify_new_order(order):
    from clients.services.owner_notify import notify_owner
    kind = order.get_kind_display()
    notify_owner(
        f'🤖 طلب روبوت جديد ({kind}) — {order.product.name}',
        (f'{order.full_name} — {order.phone} — {order.email}\n'
         f'{order.company or ""} {order.city or ""} {order.country or ""}\n'
         f'الكمية: {order.quantity} — المطلوب دفعه: {order.amount_egp} ج.م\n{order.notes}'),
        path=f'/admin/robot_store/robotorder/{order.pk}/change/',
    )


def _email_customer(order, subject, body):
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
                 path=f'/admin/robot_store/robotorder/{order.pk}/change/')
    confirm_to_customer(order)
    return JsonResponse({'status': 'ok'})
