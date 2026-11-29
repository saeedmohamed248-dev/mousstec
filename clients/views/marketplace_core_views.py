"""
🛍️ Marketplace Core — customer-facing marketplace + blind-bidding endpoints.

Covers: marketplace home/sector landings (automotive/printing), customer
register/verify/login/logout, dashboard, service-request CRUD, offer
accept/rate, merchant feed + submit_offer, admin approve/reject. All
endpoints are public-API surface for ``/marketplace/...`` URLs.

Extracted from ``_legacy.py`` (Step 5 of the incremental split). The
package facade (``clients/views/__init__.py``) preserves the URL surface.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import F
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django_tenants.utils import schema_context

from django.db import IntegrityError

from clients.models import (
    Client,
    CustomerNotification,
    MarketplaceCustomer,
    ServiceRequest,
    TenderOffer,
)

from ._shared import (
    _marketplace_auth,
)

logger = logging.getLogger('mouss_tec_core')


# 📎 ملف الشغل المرفق مع الطلب (PDF / تصميم / مضغوط)
REQUEST_FILE_EXTS = ('.pdf', '.ai', '.psd', '.cdr', '.eps', '.svg', '.zip', '.rar', '.docx', '.pptx', '.xlsx', '.png', '.jpg', '.jpeg')
REQUEST_FILE_MAX = 25 * 1024 * 1024


def _request_file_error(f):
    """يرجّع رسالة خطأ لو الملف مش مقبول، أو None."""
    if not f:
        return None
    name = (f.name or '').lower()
    if not name.endswith(REQUEST_FILE_EXTS):
        return "نوع الملف مش مدعوم — ارفع PDF أو ملف تصميم (AI/PSD/CDR) أو ZIP"
    if f.size > REQUEST_FILE_MAX:
        return "حجم الملف أكبر من 25 ميجابايت — اضغطه ZIP أو ابعت لينك في التفاصيل"
    return None


def _b2b_buyer_phone(tenant):
    """Synthetic phone of the MarketplaceCustomer that represents a merchant
    posting B2B requests (see marketplace_merchant_create_request)."""
    return f'+B2B{tenant.id}'


def _request_specs_for(sector):
    from clients.services.request_specs import specs_for
    return specs_for(sector)


def _notify_customer(customer, **kwargs):
    """Best-effort in-app notification — never breaks the main action."""
    if customer is None or (customer.phone or '').startswith('+B2B'):
        return  # merchant proxy accounts have no customer inbox
    try:
        CustomerNotification.objects.create(customer=customer, **kwargs)
    except Exception:
        logger.exception("[MARKETPLACE] notification failed for customer %s", customer.pk)


def _expire_overdue_requests(qs=None):
    """يقفل الطلبات المفتوحة اللي مدتها خلصت ويبلّغ صاحبها.

    🐛 [FIX]: الطلب كان بيتحوّل «منتهي» في صمت (update جماعي من صفحة التاجر) —
       العميل ماكانش يعرف إن طلبه قفل ولا إنه يقدر يعمل طلب جديد.
       التحويل مشروط بـ status='open' عشان طلبين متزامنين مايبعتوش إشعارين.
    """
    qs = ServiceRequest.objects.all() if qs is None else qs
    overdue = list(qs.filter(status='open', expires_at__lte=timezone.now())
                     .select_related('customer')[:200])
    for req in overdue:
        if not ServiceRequest.objects.filter(pk=req.pk, status='open').update(status='expired'):
            continue
        if req.offers_count:
            body = (f'«{req.title[:80]}» قفل وعليه {req.offers_count} عرض — '
                    'لسه تقدر تشوفهم، أو اعمل طلب جديد.')
        else:
            body = (f'«{req.title[:80]}» قفل من غير عروض. جرّب تعمل طلب جديد بتفاصيل '
                    'أكتر أو صور — الطلبات المفصّلة بتجيب عروض أكتر.')
        _notify_customer(
            req.customer, title='⏰ مدة طلبك خلصت', body=body, level='warning', icon='fa-clock',
            action_url=f'/marketplace/request/{req.request_code}/', action_label='تفاصيل الطلب',
        )
    return len(overdue)


def _notify_owner_pending(svc_request):
    from clients.services.owner_notify import notify_owner
    cust = svc_request.customer
    budget = f' — ميزانية {svc_request.max_budget:g} ج.م' if svc_request.max_budget else ''
    notify_owner(f'السوق المفتوح: طلب مستني موافقتك ({svc_request.get_sector_display()})',
                 f'«{svc_request.title[:150]}»{budget}\nمن: {cust.company_name or cust.full_name} — {cust.phone}\n'
                 'المطابع/التجار مش هيشوفوه غير بعد ما توافق.',
                 '/superadmin/marketplace/requests/?status=pending_approval')


def _accepted_offers_cache_key(merchant_id):
    return f'mp_accepted_unseen:{merchant_id}'


def _flag_offer_accepted_for_merchant(offer):
    """🐛 [FIX]: التاجر ماكانش بيعرف إن عرضه اتقبل غير لو فتح صفحة السوق بالصدفة.
    بنعلّم العرض «جديد» عند التاجر (العداد في لوحة الشركة) لحد ما يفتح صفحة السوق."""
    try:
        if not offer.merchant_id:   # بائع السوق بيشوف عروضه المقبولة في لوحته على طول
            return
        key = _accepted_offers_cache_key(offer.merchant_id)
        ids = set(cache.get(key) or [])
        ids.add(offer.pk)
        cache.set(key, list(ids), 60 * 60 * 24 * 30)
    except Exception:
        logger.exception("[MARKETPLACE] could not flag accepted offer %s", offer.pk)


def _accept_tender_offer(offer_code, customer):
    """
    Accept an offer on ``customer``'s request. Shared by the customer
    dashboard and the merchant's own B2B requests. Returns (offer, error_response).

    🐛 [FIX]: كان مفيش قفل على الطلب — ضغطتين متزامنتين كانوا بيقبلوا عرضين
       ويزودوا عداد صفقات التاجرين. دلوقتي select_for_update على الطلب.
    """
    with transaction.atomic():
        offer = TenderOffer.objects.select_related('merchant', 'seller__store').filter(offer_code=offer_code).first()
        if offer is None:
            return None, JsonResponse({"error": "العرض غير موجود"}, status=404)
        svc_request = ServiceRequest.objects.select_for_update().get(pk=offer.service_request_id)
        if svc_request.customer_id != customer.pk:
            return None, JsonResponse({"error": "غير مصرح"}, status=403)
        if svc_request.status not in ('open', 'reviewing'):
            return None, JsonResponse({"error": "هذا الطلب لم يعد مفتوحاً"}, status=400)
        if offer.status != 'pending':
            return None, JsonResponse({"error": "هذا العرض لم يعد متاحاً"}, status=400)

        offer.status = 'accepted'
        offer.save(update_fields=['status'])
        svc_request.offers.exclude(pk=offer.pk).filter(status='pending').update(status='rejected')

        # 🛒 السوق مجاناً في البداية — النسبة من الإعدادات (MARKETPLACE_SERVICE_COMMISSION_PCT)
        from django.conf import settings as _s
        rate = Decimal(str(getattr(_s, 'MARKETPLACE_SERVICE_COMMISSION_PCT', svc_request.platform_commission_rate)))
        commission = (offer.price * rate / Decimal('100')).quantize(Decimal('0.01'))
        svc_request.status = 'accepted'
        svc_request.accepted_offer = offer
        svc_request.platform_commission_earned = commission
        svc_request.accepted_at = timezone.now()
        svc_request.save(update_fields=['status', 'accepted_offer', 'platform_commission_earned', 'accepted_at'])

        MarketplaceCustomer.objects.filter(pk=customer.pk).update(
            total_accepted_offers=F('total_accepted_offers') + 1
        )
        from clients.services.market_seller import bump_deals
        bump_deals(offer)   # شركة أو بائع سوق
    offer.service_request = svc_request
    _flag_offer_accepted_for_merchant(offer)
    # 🐛 [FIX — دورة ناقصة]: الشركة كانت بتعرف بالقبول من عدّاد في لوحتها بس، والعميل بيتقاله
    #    «التاجر هيتواصل معاك» — لو الشركة مافتحتش لوحتها الصفقة بتضيع. إيميل + واتساب فوراً.
    from clients.tasks import notify_merchant_offer_accepted
    oid = offer.pk

    def _dispatch():
        try:
            notify_merchant_offer_accepted.delay(oid)
        except Exception:  # noqa: BLE001 — من غير Celery/Redis نبعت على طول
            notify_merchant_offer_accepted(oid)
    transaction.on_commit(_dispatch)
    return offer, None


# ───────────────────────────────────────────────────────────────────────────
# Endpoint implementations (preserved verbatim from _legacy.py)
# ───────────────────────────────────────────────────────────────────────────

# =====================================================================
# 🛍️ سوق العملاء والمناقصات المجهولة (Customer Marketplace)
# =====================================================================

def marketplace_login_page_url(request, next_url=''):
    """صفحة دخول عميل السوق (تبويب «دخول») — وبعد الدخول يرجع للمكان اللي كان فيه."""
    from urllib.parse import urlencode
    q = {'tab': 'login'}
    nxt = _safe_next(request, next_url)
    if nxt:
        q['next'] = nxt
    # 🐛 [FIX]: عميل المطابع اللي يعمل خروج ويرجع يدخل كان بيتحوّل لصفحة سوق السيارات.
    #    بنفتكر قطاعه في كوكي وقت الخروج (أو من الـ next لو جاي من متجر التصاميم).
    nxt_path = q.get('next', '')
    printing = (request.COOKIES.get('mp_sector') == 'printing'
                or nxt_path.startswith(('/marketplace/design', '/marketplace/printing', '/marketplace/brand')))
    return ('/marketplace/printing/?' if printing else '/marketplace/automotive/?') + urlencode(q)


def _safe_next(request, raw):
    """🐛 [FIX]: ?next= كان بيتجاهل — اللي يدخل من متجر التصاميم كان بيلاقي
    نفسه في اللوحة بدل ما يرجع للمتجر. بنقبل مسار داخلي بس (مش دومين تاني)."""
    raw = str(raw or '').strip()
    if (raw.startswith('/') and not raw.startswith(('//', '/\\'))
            and url_has_allowed_host_and_scheme(raw, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure())):
        return raw
    return ''


def marketplace_home(request):
    """
    الصفحة الرئيسية المحايدة — تخيير المستخدم بين القطاعين.
    لو مسجل، يروح للوحة مباشرة.
    """
    customer = _marketplace_auth(request)
    next_url = _safe_next(request, request.GET.get('next'))
    if customer:
        return redirect(next_url or '/marketplace/dashboard/')
    return render(request, 'clients/marketplace/choose_sector.html', {'next_url': next_url})


def marketplace_automotive(request):
    """صفحة دخول/تسجيل سوق السيارات.

    لو العميل مسجّل بالفعل في القطاع التاني (طباعة)، نعرض الصفحة مع
    notice بدل ما نوديه dashboard صامت — عشان يعرف إنه في سوق تاني وعنده
    خيار يكمل عمل أكاونت ثاني أو يرجع لوحته.
    """
    customer = _marketplace_auth(request)
    if customer and customer.sector == 'automotive':
        return redirect(_safe_next(request, request.GET.get('next')) or '/marketplace/dashboard/')
    context = {'sector': 'automotive'}
    if customer and customer.sector != 'automotive':
        context['cross_sector_notice'] = (
            "أنت مسجّل حالياً في سوق الطباعة والتصميم. "
            "للدخول لسوق السيارات سجّل حساب جديد، أو ارجع للوحتك."
        )
        context['existing_customer_sector'] = customer.sector
    return render(request, 'clients/marketplace/automotive.html', context)


def marketplace_printing(request):
    """صفحة دخول/تسجيل سوق الطباعة والتصميم.

    لو العميل مسجّل بالفعل في قطاع السيارات، نعرض الصفحة مع notice بدل
    redirect صامت — Issue #4: العميل اللي في سوق سيارات كان بيتحوّل
    للوحة من غير ما يفهم إنه دخل سوق تاني.
    """
    customer = _marketplace_auth(request)
    if customer and customer.sector == 'printing':
        return redirect(_safe_next(request, request.GET.get('next')) or '/marketplace/dashboard/')
    context = {'sector': 'printing'}
    if customer and customer.sector != 'printing':
        context['cross_sector_notice'] = (
            "أنت مسجّل حالياً في سوق السيارات. "
            "للدخول لسوق الطباعة والتصميم سجّل حساب جديد، أو ارجع للوحتك."
        )
        context['existing_customer_sector'] = customer.sector
    return render(request, 'clients/marketplace/printing.html', context)


@csrf_exempt
def marketplace_register(request):
    """تسجيل عميل جديد في السوق — خطوة 1.

    🐛 [Issue #4 FIX — car owner signup error]:
    1. MarketplaceCustomer لازم يُكتب في schema='public' فقط (الجدول في
       SHARED_APPS، مش موجود في الـ tenant schemas). الـ view ده ممكن
       يتنادى من tenant subdomain فلازم نلف الـ ORM داخل schema_context.
    2. كنا بنخفي الـ Exception الفعلي ونرجع رسالة عامة، فالعميل بيشوف
       "فشل التسجيل" بدون تفاصيل. دلوقتي بنـ log الـ traceback الكامل
       ونرجع كود مميز للعميل (duplicate_phone vs validation_error vs
       internal_error) عشان الـ UI يقدر يوجّه الرسالة بدقة.
    3. التحقق من الـ phone الموجود ينفّذ بعد الـ normalize عشان نفس
       الرقم بأشكال مختلفة (+20 أو 01) ميـ duplicateـش.
    """
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    # 🛡️ [Anti-abuse 2026-06-11]: حماية مزدوجة ضد signup farming.
    # كان 3/دقيقة فقط — سهل التحايل بـ proxies. دلوقتي:
    #   - 3/دقيقة (سلوك الـ burst الطبيعي)
    #   - 15/ساعة (يمنع scripting طويل المدى من نفس IP)
    # ملاحظة: 15 مش 5 — في مصر CGNAT و WiFi مقاهي بتخلي عيلة أو
    # مكتب صغير يبانوا من نفس IP. 15 يكفي للسلوك العائلي و يقفل الـ bots.
    # الـ hour check قبل الـ minute عشان لو وصل الساعة، الـ minute counter
    # ميتزدش ظلم على اللي محصلش له تسجيل.
    client_ip = request.META.get('HTTP_X_FORWARDED_FOR', request.META.get('REMOTE_ADDR', '')).split(',')[0].strip()

    reg_hour_key = f'otp_reg_hour:{client_ip}'
    reg_hour_count = cache.get(reg_hour_key, 0)
    if reg_hour_count >= 15:
        return JsonResponse({"error": "تجاوزت الحد المسموح من التسجيلات. جرّب لاحقاً."}, status=429)

    reg_rate_key = f'otp_reg_rate:{client_ip}'
    reg_count = cache.get(reg_rate_key, 0)
    if reg_count >= 3:
        return JsonResponse({"error": "طلبات كثيرة. انتظر دقيقة ثم حاول مرة أخرى."}, status=429)

    cache.set(reg_rate_key, reg_count + 1, 60)
    cache.set(reg_hour_key, reg_hour_count + 1, 3600)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "بيانات غير صالحة"}, status=400)

    customer_type = data.get('customer_type', 'individual')
    full_name = data.get('full_name', '').strip()
    company_name = data.get('company_name', '').strip()
    phone = data.get('phone', '').strip()
    password = data.get('password', '')
    job_title = data.get('job_title', '').strip()
    sector = data.get('sector', 'automotive')
    city = data.get('city', '').strip()
    # 🐛 [FIX]: lowercase الإيميل لمنع ازدواجية الحسابات بسبب الحروف الكبيرة
    # ومطابقة سلوك tenant signup (clean_email في TenantSignupForm).
    email = data.get('email', '').strip().lower()

    if not full_name or not phone:
        return JsonResponse({"error": "الاسم ورقم الموبايل مطلوبان"}, status=400)

    # 🛡️ [FIX]: نوحّد قواعد كلمة السر مع tenant signup عبر Django validators
    # (min_length 8، بدون common passwords، مش numeric-only). أحسن من شرط
    # 6 حروف الأعمى — كان أقل بكتير من معايير 2026 الصناعية.
    if not password:
        return JsonResponse({"error": "كلمة المرور مطلوبة"}, status=400)
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError as _PwdVE
    try:
        validate_password(password)
    except _PwdVE as pwd_err:
        return JsonResponse({"error": ' • '.join(pwd_err.messages)}, status=400)

    # 🐛 [FIX]: الإيميل بقى إجباري — هو اللي بيوصل عليه كود «نسيت كلمة السر»،
    # فحساب من غير إيميل كان صاحبه مالوش طريقة يرجعه لو نسي الباسورد.
    if not email:
        return JsonResponse({"error": "البريد الإلكتروني مطلوب — عليه هيوصلك كود استرجاع كلمة السر"},
                            status=400)
    from django.core.validators import validate_email
    from django.core.exceptions import ValidationError as _EmailVE
    try:
        validate_email(email)
    except _EmailVE:
        return JsonResponse({"error": "صيغة البريد الإلكتروني غير صالحة"}, status=400)

    if customer_type not in ('individual', 'company'):
        return JsonResponse({"error": "نوع العميل غير صالح"}, status=400)

    if customer_type == 'company' and not company_name:
        return JsonResponse({"error": "اسم الشركة مطلوب"}, status=400)

    if sector not in ('automotive', 'printing'):
        return JsonResponse({"error": "قطاع غير صالح"}, status=400)

    # Normalize phone — Egyptian format: +20 + 10-digit mobile (starts with 1)
    cleaned_phone = phone
    if not phone.startswith('+'):
        digits = ''.join(c for c in phone if c.isdigit())  # strip dashes/spaces
        digits_no_lead = digits.lstrip('0')
        if len(digits_no_lead) == 10 and digits_no_lead.startswith('1'):
            cleaned_phone = f'+20{digits_no_lead}'
        elif len(digits) == 12 and digits.startswith('201'):
            cleaned_phone = f'+{digits}'
        else:
            cleaned_phone = phone  # keep as-is, fall through to validation

    # ─────────────────────────────────────────────────────────────────────
    # 🐛 [Issue #4 FIX]: المنطق كله لازم يشتغل على schema='public' لأن
    # MarketplaceCustomer جدول مشترك (SHARED_APPS) — لو الـ request جاي من
    # tenant subdomain (والـ search_path بيشمل tenant_schema قبل public)،
    # ممكن يحصل لخبطة على القيود الـ unique أو على signals بتلمس tables
    # في schema غلط. الـ schema_context بيضمن atomicity على public.
    # ─────────────────────────────────────────────────────────────────────
    try:
        with schema_context('public'):
            # تحقق من التكرار بعد الـ normalize
            existing = MarketplaceCustomer.objects.filter(phone=cleaned_phone).first()
            if existing:
                return JsonResponse({
                    "status": "existing",
                    "error": "الرقم مسجل بالفعل. ادخل من تسجيل الدخول.",
                    "message": "الرقم مسجل بالفعل. ادخل من تسجيل الدخول.",
                    "code": "duplicate_phone",
                    "is_existing": True,
                }, status=409)
            # 🐛 [FIX]: إيميل واحد لحساب واحد — وإلا كود الاسترجاع مايعرفش يوصل لمين.
            if MarketplaceCustomer.objects.filter(email__iexact=email, is_deleted=False).exists():
                return JsonResponse({
                    "error": "الإيميل ده مستخدم في حساب تاني. ادخل بيه أو استخدم إيميل تاني.",
                    "code": "duplicate_email",
                }, status=409)

            customer = MarketplaceCustomer(
                customer_type=customer_type,
                full_name=full_name,
                company_name=company_name,
                phone=cleaned_phone,
                email=email,
                job_title=job_title,
                sector=sector,
                city=city,
                is_verified=True,
                last_login_at=timezone.now(),
            )
            customer.set_password(password)
            customer.save()
            # 🎁 Auto-grant 7-day diagnostics trial for car owners only.
            # Printing customers don't need OBD scans.
            if sector == 'automotive':
                try:
                    from clients.models import CustomerDiagnosticsSubscription
                    CustomerDiagnosticsSubscription.grant_trial(customer)
                except Exception as trial_err:
                    logger.warning(
                        "[MARKETPLACE] trial grant failed for %s: %s",
                        cleaned_phone[:6] + '***', trial_err,
                    )
    except Exception as e:
        # ⚠️ نـ log الـ traceback الكامل عشان نقدر نشخّص بدل ما نخمّن.
        import traceback
        logger.error(
            "[MARKETPLACE REGISTER] failed for phone=%s sector=%s err=%s\n%s",
            cleaned_phone[:6] + '***' if cleaned_phone else '', sector, e,
            traceback.format_exc(),
        )
        err_msg = str(e).lower()
        if 'unique' in err_msg or 'duplicate' in err_msg:
            return JsonResponse({
                "error": "الرقم مسجل بالفعل. ادخل من تسجيل الدخول.",
                "code": "duplicate_phone",
            }, status=409)
        return JsonResponse({
            "error": "فشل التسجيل. حاول مرة أخرى أو تواصل مع الدعم.",
            "code": "internal_error",
            "debug": str(e) if settings.DEBUG else None,
        }, status=500)

    logger.info(f"[MARKETPLACE] New customer {cleaned_phone[:6]}*** registered (sector={sector})")
    response = JsonResponse({
        "status": "verified",
        "message": "تم تسجيلك بنجاح!",
        "redirect": _safe_next(request, data.get('next')) or "/marketplace/dashboard/",
        "is_existing": False,
    })
    response.set_cookie(
        'mp_session', str(customer.session_token),
        max_age=60 * 60 * 24 * 30, httponly=True, samesite='Lax',
        secure=not settings.DEBUG,
    )
    return response



@csrf_exempt
def marketplace_verify_otp(request):
    """التحقق من كود OTP — معطل (تم إلغاء OTP)."""
    return JsonResponse({"error": "OTP verification is disabled. Use direct login."}, status=410)


@csrf_exempt
def marketplace_login(request):
    """دخول عميل حالي — برقم الموبايل + كلمة المرور."""
    if request.method == 'GET':
        # 🐛 [FIX]: زرار «دخول» في صفحات سوق قطع الغيار (وأي لينك للعنوان ده) كان بيفتح
        #    {"error": "POST only"} — الفورم نفسه في صفحة سوق السيارات (تبويب الدخول).
        return redirect(marketplace_login_page_url(request, request.GET.get('next')))
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    # 🛡️ Rate limiting — 8 محاولات/دقيقة/IP لمنع brute force
    client_ip = request.META.get('HTTP_X_FORWARDED_FOR', request.META.get('REMOTE_ADDR', '')).split(',')[0].strip()
    rate_key = f'mp_login_rate:{client_ip}'
    cnt = cache.get(rate_key, 0)
    if cnt >= 8:
        return JsonResponse({"error": "محاولات كثيرة. انتظر دقيقة ثم حاول مرة أخرى."}, status=429)
    cache.set(rate_key, cnt + 1, 60)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "بيانات غير صالحة"}, status=400)

    phone = data.get('phone', '').strip()
    password = data.get('password', '')
    if not phone or not password:
        return JsonResponse({"error": "رقم الموبايل وكلمة المرور مطلوبان"}, status=400)

    # Normalize Egyptian phone — same logic as marketplace_register
    cleaned = phone
    if not phone.startswith('+'):
        digits = ''.join(c for c in phone if c.isdigit())
        digits_no_lead = digits.lstrip('0')
        if len(digits_no_lead) == 10 and digits_no_lead.startswith('1'):
            cleaned = f'+20{digits_no_lead}'
        elif len(digits) == 12 and digits.startswith('201'):
            cleaned = f'+{digits}'

    # 🐛 [Issue #4 FIX]: نفس سبب marketplace_register — لازم public schema.
    with schema_context('public'):
        customer = MarketplaceCustomer.objects.filter(phone=cleaned).first()
        if not customer:
            return JsonResponse({"error": "رقم غير مسجل. سجل حساب جديد."}, status=404)

        if customer.is_blocked:
            return JsonResponse({"error": "تم تعليق حسابك. تواصل مع الدعم."}, status=403)
        # 🛡️ Soft-deleted accounts cannot log in — they don't exist from the
        # user's point of view, but their FKs are preserved for audit.
        if getattr(customer, 'is_deleted', False):
            logger.warning(f"[MARKETPLACE] Blocked login on deleted account: {cleaned[:6]}***")
            return JsonResponse({"error": "هذا الحساب غير موجود."}, status=404)

        # 🛡️ يدعم الحسابات القديمة (بدون باسورد)
        if customer.has_usable_password():
            # 🐛 [FIX]: الحد كان على الـ IP بس — تخمين باسورد رقم معيّن من IPs كتير كان مفتوح.
            # دلوقتي ١٠ محاولات غلط لكل رقم في ربع ساعة.
            phone_fail_key = f'mp_login_fail_phone:{cleaned}'
            if cache.get(phone_fail_key, 0) >= 10:
                return JsonResponse({"error": "محاولات كثيرة على الرقم ده. حاول بعد ربع ساعة."}, status=429)
            if not customer.check_password(password):
                if not cache.add(phone_fail_key, 1, 900):
                    try:
                        cache.incr(phone_fail_key)
                    except ValueError:
                        cache.set(phone_fail_key, 1, 900)
                logger.warning(f"[MARKETPLACE] Login failed — wrong password for {cleaned[:6]}***")
                return JsonResponse({"error": "رقم الموبايل أو كلمة المرور غير صحيحة"}, status=403)
            cache.delete(phone_fail_key)
        else:
            # 🐛 [FIX]: حساب قديم من غير باسورد — كان أي حد يعرف الرقم يدخل ويحط باسورد من عنده
            # (استيلاء على الحساب). دلوقتي لازم يثبت إن الموبايل معاه بكود من «نسيت كلمة السر».
            return JsonResponse({
                "error": "حسابك محتاج تعمل له كلمة سر الأول — اضغط «نسيت كلمة السر؟» وهيوصلك كود على موبايلك.",
                "reset_required": True,
                "reset_url": "/marketplace/password/forgot/",
            }, status=403)

        customer.is_verified = True
        customer.session_token = uuid.uuid4()
        customer.last_login_at = timezone.now()
        customer.save(update_fields=['is_verified', 'session_token', 'last_login_at'])
    logger.info(f"[MARKETPLACE] Login OK: {cleaned[:6]}***")
    response = JsonResponse({
        "status": "verified",
        "message": "تم الدخول بنجاح!",
        "redirect": _safe_next(request, data.get('next')) or "/marketplace/dashboard/",
    })
    response.set_cookie(
        'mp_session', str(customer.session_token),
        max_age=60 * 60 * 24 * 30, httponly=True, samesite='Lax',
        secure=not settings.DEBUG,
    )
    return response


def _market_entry(sector):
    """🛍️ زرار «ادخل السوق» في لوحة العميل — بأعداد الكتالوج الحقيقية في قطاعه.

    🐛 [FIX]: العميل كان بيدخل لوحته ومايلاقيش أي طريق واضح للسوق (لينك صغير في آخر الصفحة بس).
    """
    sector = sector if sector in ('printing', 'automotive') else 'printing'
    try:
        from clients.models import CatalogItem, CatalogStore
        items = CatalogItem.objects.filter(store__sector=sector, store__is_active=True, is_active=True).count()
        stores = CatalogStore.objects.filter(sector=sector, is_active=True).count()
    except Exception:
        logger.exception('[MARKETPLACE] market entry counts failed')
        items = stores = 0
    other = 'automotive' if sector == 'printing' else 'printing'
    return {'url': f'/marketplace/catalog/{sector}/', 'items': items, 'stores': stores,
            'other_url': f'/marketplace/catalog/{other}/', 'other': other}


def marketplace_dashboard(request):
    """لوحة العميل — طلباته وعروضه."""
    customer = _marketplace_auth(request)
    if not customer:
        return redirect('/marketplace/')

    requests_qs = customer.requests.all().order_by('-created_at')

    # Auto-expire old requests (+ إشعار للعميل)
    _expire_overdue_requests(requests_qs)

    sector_ui = {
        'automotive': {
            'label': _('سوق السيارات'),
            'icon': 'fa-car',
            'color': '#f59e0b',
            'color_2': '#ef4444',
            'switch_url': '/marketplace/automotive/',
            'title_placeholder': _('مثال: محتاج تغيير زيت BMW 320i'),
            'desc_placeholder': _('اشرح بالتفصيل: نوع العربية، السنة، الموديل، المشكلة...'),
            'images_label': _('أريد صور القطع / الخدمات مع العروض'),
            'greeting': _('محتاج إيه لعربيتك النهاردة؟'),
            'quick_categories': [
                {'icon': 'fa-oil-can',       'label': _('تغيير زيت'),  'q': _('محتاج تغيير زيت')},
                {'icon': 'fa-stethoscope',   'label': _('فحص شامل'),   'q': _('محتاج فحص كهرباء وميكانيكا')},
                {'icon': 'fa-cogs',          'label': _('قطع غيار'),   'q': _('محتاج قطعة غيار:')},
                {'icon': 'fa-bolt',          'label': _('كهرباء'),     'q': _('مشكلة كهرباء في')},
                {'icon': 'fa-car-burst',     'label': _('بدي وفرش'),    'q': _('إصلاح بدي / فرش')},
                {'icon': 'fa-circle-notch',  'label': _('إطارات'),     'q': _('تغيير إطارات / بنشر')},
            ],
            'tips': [
                _('حدد سنة الموديل والـ VIN لو معاك — التجار بيدوا سعر أدق.'),
                _('فعّل "أريد صور" عشان تشوف القطعة قبل ما تشتري.'),
                _('الميزانية القصوى مخفية عن التجار — بتفلتر العروض بس.'),
            ],
        },
        'printing': {
            'label': _('سوق الطباعة والتصميم'),
            'icon': 'fa-palette',
            'color': '#ec4899',
            'color_2': '#8b5cf6',
            'switch_url': '/marketplace/printing/',
            'title_placeholder': _('مثال: محتاج لوجو لمطعم بيتزا'),
            'desc_placeholder': _('اشرح بالتفصيل: الألوان، الستايل، المقاسات، الكمية...'),
            'images_label': _('أريد تصميمات / صور مع العروض'),
            'greeting': _('إيه اللي هنبدع فيه النهاردة؟'),
            'quick_categories': [
                {'icon': 'fa-pen-nib',     'label': _('لوجو'),         'q': _('محتاج تصميم لوجو لـ')},
                {'icon': 'fa-image',       'label': _('فلاير/بوستر'),   'q': _('محتاج فلاير أو بوستر لـ')},
                {'icon': 'fa-id-card',     'label': _('كروت شخصية'),    'q': _('محتاج كروت شخصية')},
                {'icon': 'fa-shirt',       'label': _('تيشرت/مج'),     'q': _('محتاج طباعة تيشرت / مج')},
                {'icon': 'fa-flag',        'label': _('بنرات/يفط'),     'q': _('محتاج بنر / يفطة')},
                {'icon': 'fa-share-nodes', 'label': _('سوشيال ميديا'), 'q': _('محتاج تصميمات سوشيال ميديا لـ')},
            ],
            'tips': [
                _('لو عندك ألوان أو لوجو موجود — ارفعهم في الـ Brand Profile مرة وعمرها يستخدمهم AI.'),
                _('متجر تصاميم AI بيوفر تصميم في ثواني — جربه قبل ما تطلب من مصمم.'),
                _('حدد المقاسات والكمية في التفاصيل عشان السعر يبقى دقيق.'),
            ],
        },
    }.get(customer.sector, {
        'label': _('السوق'), 'icon': 'fa-store', 'color': '#10b981', 'color_2': '#059669',
        'switch_url': '/marketplace/',
        'title_placeholder': _('عنوان الطلب'), 'desc_placeholder': _('تفاصيل الطلب...'),
        'images_label': _('أريد صور مع العروض'), 'greeting': _('محتاج إيه؟'),
        'quick_categories': [], 'tips': [],
    })

    # Sidebar enrichment per sector
    side_widgets = {}
    if customer.sector == 'printing':
        free_remaining = customer.free_designs_remaining
        paid_remaining = sum(p.designs_remaining for p in
                             customer.design_purchases.filter(status='paid')
                             if p.is_usable)
        side_widgets['credits'] = {
            'free': free_remaining,
            'paid': paid_remaining,
            'total': free_remaining + paid_remaining,
        }
        side_widgets['recent_designs'] = list(
            customer.designs.order_by('-created_at')[:6]
        )

    market = _market_entry(customer.sector)  # 🐛 [FIX]: «٤٢٠+ تاجر» كان ثابت — دلوقتي عدد المتاجر الفعلي

    # Smart next action — sector-aware nudge based on data
    next_action = None
    if requests_qs.filter(status='open', offers_count=0).exists():
        cnt = requests_qs.filter(status='open', offers_count=0).count()
        next_action = {
            'icon': 'fa-lightbulb',
            'title': _('عندك %(n)s طلب مفتوح بدون عروض') % {'n': cnt},
            'desc': _('جرب تعدّل العنوان أو تضيف صور — الطلبات المفصّلة بتجيب عروض أكتر.'),
            'action_url': '#requests',
            'action_label': _('مراجعة طلباتي'),
        }
    elif requests_qs.filter(status='accepted', accepted_offer__isnull=False).exists():
        accepted = requests_qs.filter(status='accepted').first()
        next_action = {
            'icon': 'fa-handshake',
            'title': _('فيه طلب وافقت على عرضه — تواصل مع التاجر'),
            'desc': accepted.title,
            'action_url': f'/marketplace/request/{accepted.request_code}/',
            'action_label': _('عرض التفاصيل'),
        }
    elif not requests_qs.exists():
        next_action = {
            'icon': 'fa-rocket',
            'title': _('ابدأ أول طلب لك'),
            'desc': (_('اطلب عرض سعر من %(n)s متجر في السوق — مجاناً.') % {'n': market['stores']} if market['stores'] else _('اطلب عروض أسعار من تجار السوق — مجاناً.')),
            'action_url': '#new-request',
            'action_label': _('اعمل طلب الآن'),
        }

    context = {
        'customer': customer,
        'requests': requests_qs[:20],
        'stats': {
            'total': requests_qs.count(),
            'open': requests_qs.filter(status='open').count(),
            'pending_approval': requests_qs.filter(status='pending_approval').count(),
            'accepted': requests_qs.filter(status='accepted').count(),
            'completed': requests_qs.filter(status='completed').count(),
        },
        'sector_ui': sector_ui,
        'request_specs': _request_specs_for(customer.sector),
        'market': market,
        'side_widgets': side_widgets,
        'next_action': next_action,
    }
    return render(request, 'clients/marketplace/dashboard.html', context)


@csrf_exempt
def marketplace_create_request(request):
    """إنشاء طلب خدمة / مناقصة جديدة."""
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول أولاً"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    urgency = request.POST.get('urgency', 'normal')
    wants_images = request.POST.get('wants_images') == 'true'
    max_budget = request.POST.get('max_budget', '').strip()

    # Validation
    if not title or len(title) < 5:
        return JsonResponse({"error": "العنوان يجب أن يكون 5 أحرف على الأقل"}, status=400)
    if len(title) > 300:
        return JsonResponse({"error": "العنوان طويل جداً (300 حرف كحد أقصى)"}, status=400)
    # 📋 المواصفات الأساسية إجبارية حسب القطاع (الكمية/المقاس/الخامة… أو الماركة/الموديل/السنة…)
    from clients.services.request_specs import SpecError, build_specs
    try:
        specs = build_specs(customer.sector, request.POST, has_file=any(
            request.FILES.get(k) for k in ('attachment_file', 'attachment_1', 'attachment_2')))
    except SpecError as e:
        return JsonResponse({"error": str(e)}, status=400)
    if not description or len(description) < 10:
        return JsonResponse({"error": "اكتب تفاصيل إضافية (10 أحرف على الأقل) — أي حاجة تساعد الشركة تفهم طلبك"}, status=400)
    if specs:
        description = f'{specs}\n\n📝 تفاصيل إضافية:\n{description}'
    if len(description) > 5000:
        return JsonResponse({"error": "التفاصيل طويلة جداً (5000 حرف كحد أقصى)"}, status=400)
    if urgency not in ('normal', 'soon', 'urgent'):
        urgency = 'normal'

    # Parse budget safely
    budget_value = None
    if max_budget:
        try:
            budget_value = Decimal(max_budget)
            # 🐛 [FIX]: «Infinity» كانت بتعدّي التحقق وتوقع في الحفظ برسالة «فشل إنشاء الطلب».
            if not budget_value.is_finite():
                raise ValueError
            if budget_value < 0:
                return JsonResponse({"error": "الميزانية لا يمكن أن تكون سالبة"}, status=400)
        except (ValueError, Exception):
            return JsonResponse({"error": "الميزانية يجب أن تكون رقم صحيح"}, status=400)

    # Validate file sizes (max 5 MB each)
    for fkey in ('attachment_1', 'attachment_2'):
        f = request.FILES.get(fkey)
        if f and f.size > 5 * 1024 * 1024:
            return JsonResponse({"error": f"حجم الصورة {fkey} أكبر من 5 ميجابايت"}, status=400)
    file_err = _request_file_error(request.FILES.get('attachment_file'))
    if file_err:
        return JsonResponse({"error": file_err}, status=400)

    # Rate limit: max 10 open requests per customer at a time
    # 🐛 [FIX]: الطلبات المستنية موافقة الإدارة ماكانتش بتتحسب — العميل كان يقدر يبعت عدد مفتوح.
    open_count = customer.requests.filter(status__in=('pending_approval', 'open', 'reviewing')).count()
    if open_count >= 10:
        return JsonResponse({"error": "وصلت للحد الأقصى من الطلبات المفتوحة (10). أغلق طلبات أولاً."}, status=429)

    # Expiry based on urgency
    expiry_map = {'urgent': 1, 'soon': 3, 'normal': 7}
    days = expiry_map.get(urgency, 7)

    try:
        svc_request = ServiceRequest.objects.create(
            customer=customer,
            sector=customer.sector,
            title=title,
            description=description,
            urgency=urgency,
            wants_images=wants_images,
            customer_city=customer.city or '',
            max_budget=budget_value,
            status='pending_approval',  # ينتظر موافقة الإدارة أولاً
            is_approved=False,
            expires_at=timezone.now() + timedelta(days=days),
        )
    except Exception as e:
        logger.error(f"[MARKETPLACE] Failed to create request for {customer.phone}: {e}")
        return JsonResponse({"error": "فشل إنشاء الطلب. حاول مرة أخرى."}, status=500)

    # Handle attachments
    if request.FILES.get('attachment_1'):
        svc_request.attachment_1 = request.FILES['attachment_1']
    if request.FILES.get('attachment_2'):
        svc_request.attachment_2 = request.FILES['attachment_2']
    if request.FILES.get('attachment_file'):
        svc_request.attachment_file = request.FILES['attachment_file']
    if any(request.FILES.get(k) for k in ('attachment_1', 'attachment_2', 'attachment_file')):
        svc_request.save()

    # Update stats
    MarketplaceCustomer.objects.filter(pk=customer.pk).update(total_requests=F('total_requests') + 1)

    # 🔔 لا نرسل إشعارات للتجار — الطلب ينتظر موافقة الإدارة أولاً
    # 🐛 [FIX — دورة ناقصة]: بس صاحب المنصة ماكانش بيتبلّغ — الطلب يفضل مستني لحد ما يفتح اللوحة بالصدفة.
    _notify_owner_pending(svc_request)

    return JsonResponse({
        "status": "success",
        "message": "تم إرسال طلبك بنجاح! سيتم مراجعته من الإدارة قبل عرضه للتجار.",
        "request_code": str(svc_request.request_code),
    })


def marketplace_request_detail(request, request_code):
    """تفاصيل طلب + العروض المقدمة (للعميل)."""
    customer = _marketplace_auth(request)
    if not customer:
        return redirect('/marketplace/')

    svc_request = get_object_or_404(ServiceRequest, request_code=request_code, customer=customer)
    offers = list(svc_request.offers.select_related('merchant', 'seller__store').order_by('price'))
    # ⭐ عدد تقييمات كل تاجر — التقييم الافتراضي ٥ لتاجر جديد مايتعرضش كأنه تقييم حقيقي
    from clients.services.market_seller import review_counts
    rated = review_counts(offers)
    for o in offers:
        o.merchant_reviews = rated.get(o.provider_key, 0)
        # رقم واتساب دولي (مصري: 01xxxxxxxxx ⇒ 201xxxxxxxxx) لزرار «واتساب» بعد القبول
        digits = ''.join(ch for ch in (o.provider_phone or '') if ch.isdigit())
        if digits.startswith('0') and len(digits) == 11:
            digits = '20' + digits[1:]
        o.whatsapp_number = digits

    context = {
        'customer': customer,
        'svc_request': svc_request,
        'offers': offers,
        'questions': list(svc_request.questions.all()),
        'q_flash': request.GET.get('q', ''),
    }
    return render(request, 'clients/marketplace/request_detail.html', context)


@csrf_exempt
def marketplace_accept_offer(request, offer_code):
    """قبول عرض من تاجر."""
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    offer, err = _accept_tender_offer(offer_code, customer)
    if err:
        return err

    return JsonResponse({
        "status": "success",
        "message": "تم قبول العرض بنجاح! سيتم التواصل معك من التاجر.",
        "merchant_name": offer.provider_name,
        "merchant_phone": offer.provider_phone,
        "merchant_address": offer.merchant_address,
    })


@csrf_exempt
def marketplace_rate_offer(request, offer_code):
    """تقييم العرض بعد الانتهاء."""
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "بيانات غير صالحة"}, status=400)
    # 🐛 [FIX]: body زي `[1]` كان بيوقع الصفحة بـ 500 (data.get على list).
    if not isinstance(data, dict):
        return JsonResponse({"error": "بيانات غير صالحة"}, status=400)

    offer = get_object_or_404(TenderOffer, offer_code=offer_code, status='accepted')
    if offer.service_request.customer != customer:
        return JsonResponse({"error": "غير مصرح"}, status=403)
    # 🐛 [FIX]: الـ API كان بيقبل تقييم متكرر لنفس العرض (والصفحة بس اللي مخبية الزرار)
    #    — يعني تقييم التاجر يتلعب فيه بإعادة الإرسال.
    # 🐛 [FIX]: الطلب اللي اتقفل «مكتمل» تلقائي (العميل ماقيّمش في المدة) لسه ينفع يتقيّم مرة واحدة.
    if offer.customer_rating is not None or offer.service_request.status not in ('accepted', 'completed'):
        return JsonResponse({"error": "الطلب ده اتقيّم قبل كده"}, status=400)

    try:
        rating = int(data.get('rating', 0))
    except (TypeError, ValueError):
        return JsonResponse({"error": "التقييم يجب أن يكون من 1 إلى 5"}, status=400)
    review = str(data.get('review') or '').strip()[:2000]

    if rating < 1 or rating > 5:
        return JsonResponse({"error": "التقييم يجب أن يكون من 1 إلى 5"}, status=400)

    offer.customer_rating = rating
    offer.customer_review = review
    offer.save(update_fields=['customer_rating', 'customer_review'])

    # Mark request completed (اللي اتقفل تلقائي بيفضل بتاريخ قفله)
    offer.service_request.status = 'completed'
    offer.service_request.completed_at = offer.service_request.completed_at or timezone.now()
    offer.service_request.save(update_fields=['status', 'completed_at'])

    # Update merchant rating
    from clients.services.market_seller import refresh_rating
    refresh_rating(offer)   # تقييم الشركة أو بائع السوق

    return JsonResponse({"status": "success", "message": "شكراً لتقييمك!"})


# ------------------------------------------------------------------
# 🏪 Merchant-facing views (for tenants/merchants to see requests and submit offers)
# ------------------------------------------------------------------

def marketplace_merchant_feed(request):
    """
    عرض الطلبات المفتوحة للتجار — يدعم filtering مرن + diagnostics.
    Query params:
      ?show=all       → اعرض كل القطاعات (مش بس قطاعك)
      ?include_expired=1 → اعرض الطلبات المنتهية
      ?include_offered=1 → اعرض الطلبات اللي قدمت فيها عروض
    """
    if not request.user.is_authenticated:
        return redirect('/secure-portal/')

    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return redirect('/')

    industry = tenant.industry  # automotive or printing
    show_all_sectors = request.GET.get('show') == 'all'
    include_expired = request.GET.get('include_expired') == '1'
    include_offered = request.GET.get('include_offered') == '1'

    # 🔍 Auto-expire any requests past their expiry date (lazy cleanup)
    _expire_overdue_requests()

    # العروض اللي اتقبلت من آخر زيارة — بنعرضها كـ «جديد» وبنصفّر العداد
    new_accepted_ids = set(cache.get(_accepted_offers_cache_key(tenant.pk)) or [])
    cache.delete(_accepted_offers_cache_key(tenant.pk))

    # Base query — all open requests (never the merchant's own B2B requests)
    qs = (ServiceRequest.objects.select_related('customer').prefetch_related('questions')
          .exclude(customer__phone=_b2b_buyer_phone(tenant))
          .order_by('-created_at'))

    if not include_expired:
        qs = qs.filter(status='open', is_approved=True, expires_at__gt=timezone.now())

    if not show_all_sectors:
        qs = qs.filter(sector=industry)

    # Exclude requests the merchant already offered on (unless explicitly asked)
    already_offered_ids = list(TenderOffer.objects.filter(merchant=tenant)
                               .values_list('service_request_id', flat=True))
    if not include_offered:
        qs = qs.exclude(id__in=already_offered_ids)

    # Diagnostic counters — show why the feed may look empty
    diagnostics = {
        'total_in_db': ServiceRequest.objects.count(),
        'open_in_db': ServiceRequest.objects.filter(status='open').count(),
        'open_in_my_sector': ServiceRequest.objects.filter(sector=industry, status='open').count(),
        'expired_in_my_sector': ServiceRequest.objects.filter(sector=industry, status='expired').count(),
        'i_already_offered_count': len(already_offered_ids),
        'my_industry': industry,
        'show_all_sectors': show_all_sectors,
        'include_expired': include_expired,
        'include_offered': include_offered,
    }

    # 🐛 [FIX]: التاجر كان بيطلب B2B من السوق ومفيش أي مكان يشوف فيه
    #    العروض اللي جاتله أو يقبل واحد منها — الدورة كانت بتقف عند النشر.
    my_b2b_requests = list(
        ServiceRequest.objects.filter(customer__phone=_b2b_buyer_phone(tenant))
        .prefetch_related('offers', 'offers__merchant', 'offers__seller__store')
        .order_by('-created_at')[:30]
    )
    for r in my_b2b_requests:
        r.sorted_offers = sorted(
            (o for o in r.offers.all() if o.status != 'withdrawn'), key=lambda o: o.price,
        )

    context = {
        'requests': qs[:50],
        'tenant': tenant,
        # 🐛 [FIX]: لما العميل يقبل العرض كان بيتقاله "التاجر هيتواصل معاك"،
        #    لكن التاجر ماكانش بيشوف أي بيانات للعميل — التمبلت دلوقتي بيعرض
        #    الاسم/الموبايل/المدينة للعروض المقبولة بس.
        'my_offers': TenderOffer.objects.filter(merchant=tenant)
                                       .select_related('service_request', 'service_request__customer')
                                       .order_by('-created_at')[:20],
        'my_b2b_requests': my_b2b_requests,
        'new_accepted_ids': new_accepted_ids,
        'b2b_buyer_phone': _b2b_buyer_phone(tenant),
        'total_open_count': qs.count(),
        'diagnostics': diagnostics,
    }
    return render(request, 'clients/marketplace/merchant_feed.html', context)


@csrf_exempt
def marketplace_submit_offer(request, request_code):
    """تقديم عرض سعر من تاجر على طلب عميل."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"error": "مستأجر غير صالح"}, status=400)

    svc_request = get_object_or_404(ServiceRequest, request_code=request_code, status='open', is_approved=True)

    if svc_request.sector != tenant.industry:
        return JsonResponse({"error": "هذا الطلب ليس في قطاعك"}, status=403)
    if svc_request.expires_at and svc_request.expires_at <= timezone.now():
        return JsonResponse({"error": "الطلب ده انتهت مدته"}, status=400)
    if svc_request.customer.phone == _b2b_buyer_phone(tenant):
        return JsonResponse({"error": "مينفعش تقدّم عرض على طلبك"}, status=400)

    if TenderOffer.objects.filter(service_request=svc_request, merchant=tenant).exists():
        return JsonResponse({"error": "لقد قدمت عرضاً بالفعل على هذا الطلب"}, status=400)

    price = request.POST.get('price', '').strip()
    description = request.POST.get('description', '').strip()
    estimated_days = request.POST.get('estimated_days', '1').strip()
    warranty_days = request.POST.get('warranty_days', '0').strip()
    merchant_city = request.POST.get('merchant_city', '').strip()
    merchant_address = request.POST.get('merchant_address', '').strip()

    if not price or not description or not merchant_city:
        return JsonResponse({"error": "السعر والتفاصيل والمدينة مطلوبين"}, status=400)

    try:
        price_val = Decimal(price)
        if not price_val.is_finite() or price_val <= 0:
            raise ValueError
        price_val = price_val.quantize(Decimal('0.01'))
    except (ValueError, Exception):
        return JsonResponse({"error": "سعر غير صالح"}, status=400)
    # 🐛 [FIX]: int() على قيمة فاضية/نصية كان بيرجع 500.
    try:
        estimated_days_val = int(estimated_days or 1)
        warranty_days_val = int(warranty_days or 0)
    except (TypeError, ValueError):
        return JsonResponse({"error": "مدة التنفيذ والضمان لازم يكونوا أرقام"}, status=400)
    if not (1 <= estimated_days_val <= 365) or not (0 <= warranty_days_val <= 3650):
        return JsonResponse({"error": "مدة التنفيذ أو الضمان خارج الحدود المسموحة"}, status=400)
    for fkey in ('image_1', 'image_2', 'image_3', 'file_attachment'):
        f = request.FILES.get(fkey)
        if f and f.size > 10 * 1024 * 1024:
            return JsonResponse({"error": "حجم الملف المرفق أكبر من 10 ميجا"}, status=400)

    # Check if images are required
    if svc_request.wants_images and not request.FILES.get('image_1'):
        return JsonResponse({"error": "العميل يطلب صور مع العرض. يرجى إرفاق صورة واحدة على الأقل."}, status=400)

    try:
        with transaction.atomic():
            offer = TenderOffer.objects.create(
                service_request=svc_request,
                merchant=tenant,
                price=price_val,
                description=description[:5000],
                estimated_days=estimated_days_val,
                warranty_days=warranty_days_val,
                merchant_city=merchant_city[:100],
                merchant_address=merchant_address[:300],
            )
    except IntegrityError:
        # unique_together (request, merchant) — a double click raced the check above.
        return JsonResponse({"error": "لقد قدمت عرضاً بالفعل على هذا الطلب"}, status=400)

    # Handle images
    if request.FILES.get('image_1'):
        offer.image_1 = request.FILES['image_1']
    if request.FILES.get('image_2'):
        offer.image_2 = request.FILES['image_2']
    if request.FILES.get('image_3'):
        offer.image_3 = request.FILES['image_3']
    if request.FILES.get('file_attachment'):
        offer.file_attachment = request.FILES['file_attachment']
    if any(request.FILES.get(k) for k in ('image_1', 'image_2', 'image_3', 'file_attachment')):
        offer.save()

    # Update offers count
    ServiceRequest.objects.filter(pk=svc_request.pk).update(offers_count=F('offers_count') + 1)

    # 📧 العميل يوصله العرض على الإيميل كمان — مش بس إشعار جوه لوحته
    from clients.services.offer_email import email_customer_new_offer
    email_customer_new_offer(offer)

    # 🐛 [FIX]: العميل ماكانش بيعرف إن فيه عرض جديد إلا لو فتح الطلب بنفسه.
    _notify_customer(
        svc_request.customer,
        title='💬 عرض سعر جديد على طلبك',
        body=f'«{svc_request.title[:80]}» — عرض بسعر {price_val} من تاجر في {merchant_city[:40]}.',
        level='info', icon='fa-tags',
        action_url=f'/marketplace/request/{svc_request.request_code}/', action_label='شوف العروض',
    )

    return JsonResponse({
        "status": "success",
        "message": "تم تقديم عرضك بنجاح! ستتلقى إشعار عند قبول العميل.",
    })


@csrf_exempt
def marketplace_logout(request):
    """
    تسجيل خروج عميل السوق.
    🛡️ يبطل الـ session token في الداتابيز + يحذف الكوكي.
    """
    # Invalidate session token in database (prevents reuse of stolen cookies)
    customer = _marketplace_auth(request)
    if customer:
        customer.session_token = uuid.uuid4()  # Rotate token so old one is invalid
        customer.save(update_fields=['session_token'])

    response = redirect('/marketplace/')
    response.delete_cookie('mp_session')
    if customer and customer.sector in ('automotive', 'printing'):
        response.set_cookie('mp_sector', customer.sector, max_age=60 * 60 * 24 * 365, samesite='Lax')
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response


# ------------------------------------------------------------------
# 🔔 Notification endpoints for merchant dashboard
# ------------------------------------------------------------------

def marketplace_merchant_feed_count(request):
    """
    عداد الطلبات المفتوحة في قطاع التاجر التي لم يقدم عرض عليها بعد.
    يستخدم في الـ polling badge على dashboard الشركة.
    """
    if not request.user.is_authenticated:
        return JsonResponse({"new_count": 0, "authenticated": False})

    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"new_count": 0})

    industry = tenant.industry
    open_requests = ServiceRequest.objects.filter(
        sector=industry,
        status='open',
        expires_at__gt=timezone.now(),
    )
    already_offered = TenderOffer.objects.filter(merchant=tenant).values_list('service_request_id', flat=True)
    new_count = (open_requests.filter(is_approved=True)
                 .exclude(id__in=already_offered)
                 .exclude(customer__phone=_b2b_buyer_phone(tenant))
                 .count())

    accepted_unseen = len(cache.get(_accepted_offers_cache_key(tenant.pk)) or [])
    return JsonResponse({
        # العداد بيشمل العروض اللي اتقبلت ولسه التاجر ماشافهاش
        "new_count": new_count + accepted_unseen,
        "accepted_unseen": accepted_unseen,
        "industry": industry,
        "authenticated": True,
    })


@csrf_exempt
def marketplace_merchant_create_request(request):
    """
    🆕 السماح للتجار بإنشاء طلبات B2B (مثلاً: مطبعة تطلب 10 آلاف تيشرت من مصنع).
    التاجر يبقى مجهول للتجار التانية، زي ما العميل النهائي مجهول.
    """
    if not request.user.is_authenticated:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"error": "مستأجر غير صالح"}, status=400)

    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    urgency = request.POST.get('urgency', 'normal')
    target_sector = request.POST.get('target_sector', tenant.industry)
    max_budget = request.POST.get('max_budget', '').strip()
    wants_images = request.POST.get('wants_images') == 'true'

    if not title or len(title) < 5:
        return JsonResponse({"error": "العنوان قصير جداً"}, status=400)
    if not description or len(description) < 10:
        return JsonResponse({"error": "التفاصيل قصيرة جداً"}, status=400)
    if target_sector not in ('automotive', 'printing'):
        return JsonResponse({"error": "قطاع غير صالح"}, status=400)
    if urgency not in ('normal', 'soon', 'urgent'):
        urgency = 'normal'

    budget_value = None
    if max_budget:
        try:
            budget_value = Decimal(max_budget)
            if not budget_value.is_finite() or budget_value < 0:
                raise ValueError
        except Exception:
            return JsonResponse({"error": "الميزانية رقم غير صالح"}, status=400)

    # 🔗 ربط الطلب بـ MarketplaceCustomer التابع للشركة (يُنشأ تلقائياً لو ما اتعملش قبل كده)
    # الفكرة: التاجر يحجز نفسه كـ "buyer" في النظام علشان يقدم طلبات
    merchant_buyer, _ = MarketplaceCustomer.objects.get_or_create(
        phone=f'+B2B{tenant.id}',  # phone صناعي للتمييز
        defaults={
            'customer_type': 'company',
            'full_name': tenant.owner_name or tenant.name,
            'company_name': tenant.name,
            'sector': target_sector,
            'city': '',
            'is_verified': True,
            'job_title': 'B2B Buyer',
        },
    )

    expiry_map = {'urgent': 1, 'soon': 3, 'normal': 7}
    days = expiry_map.get(urgency, 7)

    try:
        svc_request = ServiceRequest.objects.create(
            customer=merchant_buyer,
            sector=target_sector,
            title=f"[B2B] {title}",
            description=description,
            urgency=urgency,
            wants_images=wants_images,
            customer_city='',
            max_budget=budget_value,
            status='pending_approval',
            is_approved=False,
            expires_at=timezone.now() + timedelta(days=days),
        )
    except Exception as e:
        logger.error(f"[B2B REQUEST] Failed for {tenant.name}: {e}")
        return JsonResponse({"error": "فشل إنشاء الطلب"}, status=500)

    # 🔔 لا نرسل إشعارات للتجار — ينتظر موافقة الإدارة أولاً (وصاحب المنصة بيتبلّغ)
    _notify_owner_pending(svc_request)

    return JsonResponse({
        "status": "success",
        "message": "تم إرسال طلبك! سيتم مراجعته من الإدارة قبل عرضه للتجار.",
        "request_code": str(svc_request.request_code),
    })


@csrf_exempt
def marketplace_merchant_accept_offer(request, offer_code):
    """التاجر يقبل عرض على طلب B2B هو اللي نشره."""
    if not request.user.is_authenticated:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)
    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"error": "مستأجر غير صالح"}, status=400)
    merchant_buyer = MarketplaceCustomer.objects.filter(phone=_b2b_buyer_phone(tenant)).first()
    if merchant_buyer is None:
        return JsonResponse({"error": "غير مصرح"}, status=403)

    offer, err = _accept_tender_offer(offer_code, merchant_buyer)
    if err:
        return err
    return JsonResponse({
        "status": "success",
        "message": "تم قبول العرض! تواصل مع التاجر المورّد.",
        "merchant_name": offer.provider_name,
        "merchant_phone": offer.provider_phone,
        "merchant_address": offer.merchant_address,
    })


# ------------------------------------------------------------------
# ✏️ Customer: Edit their own request (only if still pending or open)
# ------------------------------------------------------------------

@csrf_exempt
def marketplace_edit_request(request, request_code):
    """تعديل طلب من صاحبه (فقط لو لسه pending_approval أو open)."""
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    svc_request = get_object_or_404(ServiceRequest, request_code=request_code, customer=customer)

    if svc_request.status not in ('pending_approval', 'open', 'rejected_by_admin'):
        return JsonResponse({"error": "لا يمكن تعديل الطلب بعد قبول عرض أو انتهاء الطلب"}, status=400)
    for fkey in ('attachment_1', 'attachment_2'):
        f = request.FILES.get(fkey)
        if f and f.size > 5 * 1024 * 1024:
            return JsonResponse({"error": "حجم الصورة أكبر من 5 ميجابايت"}, status=400)
    file_err = _request_file_error(request.FILES.get('attachment_file'))
    if file_err:
        return JsonResponse({"error": file_err}, status=400)

    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    urgency = request.POST.get('urgency', '').strip()

    if title:
        if len(title) < 5:
            return JsonResponse({"error": "العنوان قصير جداً"}, status=400)
        svc_request.title = title[:300]
    if description:
        if len(description) < 10:
            return JsonResponse({"error": "التفاصيل قصيرة جداً"}, status=400)
        svc_request.description = description[:5000]
    if urgency and urgency in ('normal', 'soon', 'urgent'):
        svc_request.urgency = urgency

    # Handle attachment updates
    if request.FILES.get('attachment_1'):
        svc_request.attachment_1 = request.FILES['attachment_1']
    if request.FILES.get('attachment_2'):
        svc_request.attachment_2 = request.FILES['attachment_2']
    if request.FILES.get('attachment_file'):
        svc_request.attachment_file = request.FILES['attachment_file']

    # If it was already open (approved) or rejected, editing sends it back for
    # (re-)approval — a rejected request can be fixed and resubmitted.
    if svc_request.status in ('open', 'rejected_by_admin'):
        svc_request.status = 'pending_approval'
        svc_request.is_approved = False

    svc_request.save()

    msg = "تم تعديل الطلب بنجاح."
    if svc_request.status == 'pending_approval':
        msg += " سيتم مراجعته مرة أخرى من الإدارة."

    return JsonResponse({"status": "success", "message": msg})


# ------------------------------------------------------------------
# 🚫 Customer: Cancel their own request
# ------------------------------------------------------------------

@csrf_exempt
def marketplace_cancel_request(request, request_code):
    """إلغاء طلب من صاحبه — قبل ما يقبل أي عرض.

    🐛 [FIX]: حالة «ملغي بواسطة العميل» كانت موجودة في الموديل بس مفيش أي طريقة
       للعميل يلغي طلب — الطلب كان بيفضل ظاهر للتجار وبيستقبل عروض لحد ما ينتهي،
       وبياكل من حد الـ ١٠ طلبات المفتوحة.
    """
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    with transaction.atomic():
        svc_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(), request_code=request_code, customer=customer,
        )
        if svc_request.status not in ('pending_approval', 'open', 'reviewing', 'rejected_by_admin'):
            return JsonResponse({"error": "مينفعش تلغي الطلب بعد قبول عرض أو انتهائه"}, status=400)
        svc_request.status = 'cancelled'
        svc_request.save(update_fields=['status'])
        svc_request.offers.filter(status='pending').update(status='rejected')

    return JsonResponse({"status": "success", "message": "تم إلغاء الطلب."})


# ------------------------------------------------------------------
# ❓ «اسأل العميل» قبل تقديم العرض
# ------------------------------------------------------------------

def marketplace_merchant_ask(request, request_code):
    """شركة السيستم تسأل العميل عن تفاصيل الطلب (JSON — من فيد السوق المفتوح)."""
    from clients.services.request_questions import QuestionError, ask
    if not request.user.is_authenticated:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)
    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"error": "مستأجر غير صالح"}, status=400)
    svc_request = get_object_or_404(ServiceRequest.objects.select_related('customer'), request_code=request_code)
    if svc_request.sector != tenant.industry:
        return JsonResponse({"error": "هذا الطلب ليس في قطاعك"}, status=403)
    if svc_request.customer.phone == _b2b_buyer_phone(tenant):
        return JsonResponse({"error": "ده طلبك"}, status=400)
    try:
        q = ask(svc_request, request.POST.get('question', ''), merchant=tenant)
    except QuestionError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"status": "success", "question": q.question,
                         "message": "سؤالك وصل للعميل على الإيميل وفي لوحته — هيوصلك إيميل لما يرد."})


def marketplace_answer_question(request, question_id):
    """العميل يرد على سؤال شركة من صفحة طلبه."""
    from clients.models import RequestQuestion
    from clients.services.request_questions import QuestionError, answer
    customer = _marketplace_auth(request)
    if not customer:
        return redirect('/marketplace/')
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)
    q = get_object_or_404(RequestQuestion.objects.select_related('service_request', 'merchant', 'seller'),
                          pk=question_id, service_request__customer=customer)
    code = q.service_request.request_code
    try:
        answer(q, customer, request.POST.get('answer', ''))
    except QuestionError:
        return redirect(f'/marketplace/request/{code}/?q=short#questions')
    return redirect(f'/marketplace/request/{code}/?q=sent#questions')
