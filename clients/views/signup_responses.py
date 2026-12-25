"""🧾 ردود صفحة التسجيل — اتنقلت من auth_views.py (الملف كان عدّى حد الحجم).

- محل جديد ⇒ صفحة «تم التأسيس»: بيدخل سيستمه على طول (أو لينك على الشاشة لو الإيميل
  ماوصلش)، وحدث التسجيل بيتبعت لبيكسل الإعلانات. ده قرار سعيد يوم ٢٥ ديسمبر.
- إيميل عنده محل بالفعل ⇒ صفحة «بعتنالك لينك على إيميلك» المحايدة: مفيش محل تاني،
  ولا رابط ولا توكن للمحل القديم على الشاشة.
"""
from __future__ import annotations

import os

from django.conf import settings
from django.shortcuts import render
from django.urls import reverse


def set_signup_language_cookie(request, resp):
    """🐛 [QA] كوكي اللغة على الدومين الأساسي — الجرّاج يفتح بلغة التسجيل مش لغة المتصفح."""
    try:
        _bd = (os.getenv('BASE_DOMAIN') or 'mousstec.com').strip('.')
        _sl = getattr(request, 'LANGUAGE_CODE', '') or settings.LANGUAGE_CODE
        resp.set_cookie('django_language', _sl, max_age=365 * 24 * 3600, domain=_bd,
                        samesite='Lax', secure=request.is_secure())
    except Exception:  # noqa: BLE001 — الكوكي مايوقفش التسجيل لو حصل أي حاجة
        pass
    return resp


class _RepeatSignup(Exception):
    """الإيميل عنده محل بالفعل — مفيش محل تاني بيتعمل."""

    def __init__(self, tenant):
        super().__init__('repeat signup')
        self.tenant = tenant


def _neutral_pay_url(sub_intent_ctx):
    """زرار «أكمل اشتراكك» للزائر اللي جاي من صفحة الأسعار.

    🐛 بيتبني من اختيار الباقة اللي في الطلب نفسه — مش من المحل — عشان يبقى
    **نفس الرابط** في حالة «تسجيل جديد» وحالة «الإيميل عنده محل».
    """
    plan = (sub_intent_ctx.get('sub_intent_plan') or '').strip()
    coupon_live = bool(sub_intent_ctx.get('sub_intent_coupon_live'))
    coupon = (sub_intent_ctx.get('sub_intent_coupon') or '').strip()
    if not plan and not (coupon_live and coupon):
        return ''
    from urllib.parse import urlencode
    q = {}
    if plan:
        q['plan'] = plan
        q['billing_period'] = sub_intent_ctx.get('sub_intent_billing') or 'monthly'
    if coupon_live and coupon:
        q['coupon'] = coupon
    return f"{reverse('saas_pricing')}?{urlencode(q)}"


def _signup_industry(request):
    """القطاع اللي في الطلب — براند الصفحة بس. نفس القيمة في كل ردود التسجيل
    عشان الصفحة تبقى متطابقة حرفياً بين «تسجيل جديد» و«الإيميل عنده محل»."""
    industry = (request.POST.get('industry') or '').strip()
    return industry if industry in ('automotive', 'printing') else ''


def _neutral_signup_response(request, email, industry, sub_intent_ctx):
    """صفحة «بعتنالك لينك على إيميلك» — نفس المخرجات بالحرف في الحالتين.

    ⚠️ ممنوع يتحط هنا أي حاجة تختلف بين «تسجيل جديد» و«الإيميل عنده محل»:
    رابط المحل، توكن الدخول، اسم الشركة، عدّاد تحويل. أي فرق في الرد بيخلّي
    فورم التسجيل أداة يعرف بيها حد مين عنده حساب.
    """
    _resp = render(request, 'clients/signup_neutral.html', {
        'email': email,
        'industry': industry,          # براند الصفحة (PRINT للمطابع) — نفس القيمة في الحالتين
        'pay_continue_url': _neutral_pay_url(sub_intent_ctx),
    })
    return set_signup_language_cookie(request, _resp)


def signup_success_response(request, *, data, company_name, industry, tenant, admin_user,
                            schema_name, tenant_host, login_url, verify_url, email_sent,
                            ev_gate, sub_intent_plan, sub_intent_billing,
                            live_intent_coupon, sub_intent_ctx):
    """صفحة «تم التأسيس» للمحل الجديد."""
    from clients.services import email_verification as ev
    from clients.views.auth_views import _with_request_port

    # 🐛 [FIX]: بعد التأسيس العميل كان بيقف على صفحة «تم التأسيس» بس.
    #    من غير قفل الإيميل ⇒ توكن دخول مباشر لشركته (auto-login بيوديه
    #    على لوحة قطاعه: السيارات /system/dashboard/ أو المطابع).
    enter_url = ''
    if not email_sent and not ev_gate:
        import time as _time
        from django.core import signing as _signing
        _tok = _signing.dumps({'schema_name': schema_name, 'user_id': admin_user.id,
                               'created': int(_time.time()), 'signup': 1},
                              salt='tenant-auto-login-token')
        _proto = 'https' if request.is_secure() else request.scheme
        enter_url = f"{_proto}://{_with_request_port(tenant_host, request)}/auto-login/?token={_tok}"

    # 💳 جاي من صفحة الأسعار باختيار باقة، أو بكود شغّال من الإعلان ⇒ مسار إتمام الاشتراك
    #    على المتجر الجديد، والكود بيتكتب لوحده في صفحة الدفع.
    pay_continue_url = ''
    if sub_intent_plan or live_intent_coupon is not None:
        from urllib.parse import urlencode
        from clients.views.subscription_views import pay_token_for
        _q = {'shop': schema_name, 'pt': pay_token_for(schema_name)}
        if sub_intent_plan:
            _q['plan'] = sub_intent_plan
        if sub_intent_billing and sub_intent_plan:
            _q['billing_period'] = sub_intent_billing
        if live_intent_coupon is not None:
            _q['coupon'] = live_intent_coupon.code
        pay_continue_url = f"{reverse('saas_pricing')}?{urlencode(_q)}"

    _resp = render(request, 'clients/signup_success.html', {
        'company_name': company_name,
        'industry': industry,  # 🎨 براند الصفحة (PRINT للمطابع)
        # 📣 نفس event_id اللي اتبعت من السيرفر ⇒ فيسبوك بيحسب التسجيل مرة واحدة
        'pixel_event_id': f'reg-{tenant.pk}' if tenant is not None else '',
        # الرابط بيفعّل الشركة ويدخّل كمالك — مايظهرش لو اتبعت على الإيميل
        'target_url': '' if email_sent else (enter_url or verify_url),
        'email_sent': email_sent,
        # /login/ بيودّي كل قطاع للوحته (مش /secure-portal/ الفنية)
        'display_url': login_url,
        'admin_email': data['email'],
        'verification_pending': True,
        # ✉️ مهلة الـ ٤٨ ساعة (وضع auto والإيميل شغّال) — بيدخل دلوقتي ويأكّد بعدين
        'verify_grace_hours': (ev.GRACE_HOURS if tenant is not None
                               and tenant.email_verify_deadline else 0),
        'pay_continue_url': pay_continue_url,
        **sub_intent_ctx,
    })
    return set_signup_language_cookie(request, _resp)
