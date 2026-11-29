"""💳 توجيه إشعارات Paymob لصاحبها حسب رقم الطلب (قطع / تشخيص / BMW ECU / روبوتات / Social / Omni).

اتفصلت من subscription_views عشان الملف مايعدّيش حد الحجم. paymob_callback هناك بيتحقق من
التوقيع الأول وبعدين بينادي _route_feature_callback.
"""
import json
from decimal import Decimal

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from billing.services.paymob import paymob_cache
from clients.models import Client


def _bmw_ecu_card_payment(request, order_id, meta):
    """💳 رسوم BMW ECU بالكارت (الشغل اتعمل قبل الدفع) — مفيش حاجة تتفعّل، بس الدفعة
    لازم تتسجّل للمحاسبة والعميل يرجع لصفحة نجاح.

    🐛 [FIX]: الإشعار ماكانش ليه صاحب: الفلوس تتخصم، مفيش أي أثر، والعميل يشوف «اترفض»."""
    from clients.models import PlatformEvent
    data = request.GET.dict() if request.method == 'GET' else (json.loads(request.body or b'{}') or {})
    obj = data.get('obj') if isinstance(data.get('obj'), dict) else {}
    success = str(data.get('success', obj.get('success', 'false'))).lower() == 'true'
    if not success:
        return redirect(reverse('payment_failed') + '?reason=payment_declined')
    if request.method == 'GET':   # رجوع المتصفح — التسجيل بييجي في إشعار الـ POST
        return redirect(reverse('payment_success') + '?type=service')
    try:
        paid_cents = int(obj.get('amount_cents') or 0)
        expected = int((Decimal(str(meta.get('amount') or '0')) * 100).to_integral_value())
    except (TypeError, ValueError, ArithmeticError):
        paid_cents, expected = 0, 1
    ref = f"paymob {obj.get('id', '')} / order {order_id}"
    if PlatformEvent.objects.filter(event_type='payment', description__contains=ref).exists():
        return JsonResponse({'status': 'duplicate'})
    tenant = Client.objects.filter(schema_name=meta.get('tenant_schema') or '').first()
    PlatformEvent.objects.create(
        event_type='payment', tenant_schema=meta.get('tenant_schema') or '',
        tenant_name=getattr(tenant, 'name', ''),
        description=(f"💳 رسوم BMW ECU اتدفعت بالكارت — VIN {meta.get('vin')} "
                     f"({meta.get('authorization_ref')}) — {paid_cents / 100:.2f} ج.م — {ref}"
                     + ('' if paid_cents >= expected else f" ⚠️ أقل من المطلوب ({expected / 100:.2f})")),
        metadata={'source': 'bmw_ecu', **{k: str(v) for k, v in meta.items()}, 'paid_cents': paid_cents},
    )
    return JsonResponse({'status': 'ok'})


def _route_feature_callback(request, order_id):
    """🐛 [FIX]: Paymob بيبعت كل إشعارات الحساب على رابط واحد (المضبوط في الداشبورد —
    PAYMOB_SETUP.md) و create_iframe_url بيتجاهل callback_url. فدفع القطع والتشخيص
    (و Social Studio / Omnichannel) كان بيوصل هنا ويرجع «اترفض» من غير تفعيل —
    الفلوس تتخصم والطلب يفضل مستني. بنسلّم الإشعار لصاحبه حسب رقم الطلب."""
    if not order_id:
        return None
    order_id = str(order_id)
    from clients.models import PartOrder
    if (paymob_cache.get(f'paymob_part_order_{order_id}')
            or PartOrder.objects.filter(paymob_order_id=order_id).exists()):
        from clients.views.parts_marketplace_views import parts_paymob_callback
        return parts_paymob_callback(request)

    if paymob_cache.get(f'paymob_diag_{order_id}'):
        if request.method == 'GET':   # رجوع المتصفح — التفعيل بييجي في إشعار الـ POST
            return redirect('/marketplace/diagnostics/?payment=1')
        from clients.views.customer_diagnostics_views import diagnostics_paymob_callback
        return diagnostics_paymob_callback(request)

    robot = paymob_cache.get(f'paymob_robot_{order_id}')
    if not robot and request.method == 'POST':
        # الكاش ساعتين بس — merchant_order_id (موقّع) فيه رقم الطلب: robot_<pk>_<uuid>
        try:
            mo = str(((json.loads(request.body or b'{}').get('obj') or {}).get('order') or {}).get('merchant_order_id') or '')
        except (ValueError, AttributeError):
            mo = ''
        if mo.startswith('robot_') and mo.split('_')[1].isdigit():
            robot = {'order_pk': int(mo.split('_')[1])}
    if robot:   # 🤖 متجر الروبوتات (/robots/)
        from robot_store.services import handle_paymob
        return handle_paymob(request, order_id, robot)

    bmw = paymob_cache.get(f'paymob_bmwecu_{order_id}')
    if bmw:
        return _bmw_ecu_card_payment(request, order_id, bmw)

    for prefix, module, page in (('paymob_social', 'social_ads.views', '/social-studio/'),
                                 ('paymob_omni', 'omnichannel.dashboard_views', '/omnichannel/')):
        meta = paymob_cache.get(f'{prefix}_{order_id}')
        if not meta:
            continue
        if request.method == 'GET':
            tenant = Client.objects.filter(pk=meta.get('client_pk')).only('schema_name').first()
            if tenant is None:
                return redirect('/')
            base = getattr(settings, 'BASE_DOMAIN', 'mousstec.com')
            return redirect(f"https://{tenant.schema_name.replace('_', '-')}.{base}{page}")
        from importlib import import_module
        return import_module(module).paymob_callback(request)
    return None
