"""
Onboarding, login routing, account recovery, and the public landing pages.
"""
from __future__ import annotations

import logging
import os
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection, models, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.utils.translation import gettext as _t
from django_tenants.utils import get_public_schema_name, schema_context

from clients.forms import TenantSignupForm
from clients.views.market_login_hint import market_account_login_url
from clients.models import Client, DesignPackage, Domain
from clients.services.existing_workspace import (
    existing_workspace_for_email,
    send_existing_workspace_email,
)

logger = logging.getLogger('mouss_tec_core')
User = get_user_model()
ADMIN_URL = os.getenv('ADMIN_URL', 'secure-portal')

# ⏳ توكن الدخول من صفحة «تم التأسيس» (مش توكن الدخول الموحّد اللي بيفضل ٥ دقايق).
SIGNUP_LOGIN_TOKEN_MAX_AGE = 30 * 60


def _warm_tenant_tls(host: str) -> None:
    """يطلب https://<host>/healthz/ في الخلفية عشان Caddy يطلّع شهادة الدومين الجديد قبل ما
    العميل يوصله. أي فشل بيتجاهل — ده تسريع بس، والصفحة نفسها بتستنى الدومين يرد."""
    import sys
    if (getattr(settings, 'DEBUG', False) or not host or 'localhost' in host
            or sys.argv[1:2] == ['test']):   # الاختبارات مالهاش نت
        return
    import threading
    import urllib.request

    def _hit():
        for _ in range(3):
            try:
                urllib.request.urlopen(f'https://{host}/healthz/', timeout=20).read(16)
                return
            except Exception:  # noqa: BLE001
                continue
    threading.Thread(target=_hit, daemon=True).start()


# =====================================================================
# 🛡️ Auth security helpers (rate-limit, throttle, client IP)
# =====================================================================
def _is_safe_path(url: str) -> bool:
    """مسار داخلي بس (/system/...). 🐛 [FIX]: الفحص القديم (يبدأ بـ / ومش //)
    كان بيعدّي «/\\evil.com» — والمتصفح بيفتحه كـ //evil.com (open redirect بعد الدخول)."""
    from django.utils.http import url_has_allowed_host_and_scheme
    return bool(url) and url.startswith('/') and url_has_allowed_host_and_scheme(url, allowed_hosts=None)


def _client_ip(request) -> str:
    xff = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '0.0.0.0')


def _with_request_port(domain: str, request) -> str:
    """Carry the incoming request's non-standard port onto a tenant domain.

    The Domain model stores the bare host (``shop.localhost``) with no port.
    In production the request arrives on 80/443 so nothing changes. But in
    local dev the runserver is on :8000, and a cross-subdomain auto-login
    redirect to the bare host lands on port 80 → ERR_CONNECTION_REFUSED.
    We append the current request's port only when it's non-standard and the
    target domain doesn't already carry one. Production is untouched.
    """
    if ':' in domain:
        return domain
    host = request.get_host()  # e.g. "auto-garage-test.localhost:8000"
    port = host.rsplit(':', 1)[1] if ':' in host else ''
    if port and port not in ('80', '443'):
        return f"{domain}:{port}"
    return domain


def _throttle(key: str, limit: int, window: int) -> tuple[bool, int]:
    """Cache-backed sliding-window throttle.

    Returns (blocked, retry_after_seconds). Uses `cache.add` + `incr` so it
    is atomic across workers on Redis/Memcached. Falls back to a coarse
    counter if the backend doesn't support incr.
    """
    try:
        added = cache.add(key, 1, timeout=window)
        if added:
            return False, 0
        try:
            count = cache.incr(key)
        except ValueError:
            cache.set(key, 1, timeout=window)
            return False, 0
        if count > limit:
            return True, window
        return False, 0
    except Exception:
        # Never let cache backend take down the login flow.
        return False, 0


# =====================================================================
# 🏢 محرك التخليق الآلي للمؤسسات المعزولة (Automated Onboarding Engine)
# =====================================================================
# =====================================================================
# 🔁 التسجيل التاني بنفس الإيميل — محل واحد بس، ورد واحد في الحالتين
# =====================================================================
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
    # 🐛 [QA] كوكي اللغة على الدومين الأساسي — الجرّاج يفتح بلغة التسجيل مش لغة المتصفح.
    try:
        _bd = (os.getenv('BASE_DOMAIN') or 'mousstec.com').strip('.')
        _sl = getattr(request, 'LANGUAGE_CODE', '') or settings.LANGUAGE_CODE
        _resp.set_cookie('django_language', _sl, max_age=365 * 24 * 3600, domain=_bd,
                         samesite='Lax', secure=request.is_secure())
    except Exception:  # noqa: BLE001 — الكوكي مايوقفش التسجيل لو حصل أي حاجة
        pass
    return _resp


def register_new_tenant_saas(request):
    """
    محرك التأسيس السحابي (SaaS Onboarding Engine) مزود بنواة ضخ البيانات الذكية (Smart Seeding).
    """
    # 💳 نية الاشتراك القادمة من صفحة الأسعار: الزائر الجديد يختار باقة + طريقة
    #    دفع في /pricing/ ثم يُحوّل هنا للتسجيل. لازم نحافظ على اختياره طوال
    #    التسجيل عشان نكمّل الدفع بعده مباشرةً. قبل الإصلاح كانت هذه القيم تُهمَل
    #    تماماً — فالعميل يسجّل ثم يقف بلا أي مسار لإتمام الاشتراك والدفع
    #    ("اشتراك جديد مش بيدخل").
    _intent_src = request.POST if request.method == 'POST' else request.GET
    _allowed_billing = {'monthly', 'quarterly', 'semi_annual', 'annual'}
    _allowed_methods = {'vodafone_cash', 'instapay', 'paymob'}
    sub_intent_plan = (_intent_src.get('plan') or '').strip()
    sub_intent_billing = (_intent_src.get('billing_period') or '').strip()
    if sub_intent_billing not in _allowed_billing:
        sub_intent_billing = 'monthly'
    sub_intent_method = (_intent_src.get('payment_method') or '').strip()
    if sub_intent_method not in _allowed_methods:
        sub_intent_method = ''
    # 🎟️ كود إحالة (?ref=) أو خصم (?coupon=) — بيتحفظ على الشركة ويتطبّق تلقائياً على أول دفعة
    sub_intent_coupon = ''.join(ch for ch in (_intent_src.get('ref') or _intent_src.get('coupon') or '')
                                if ch.isalnum() or ch in '-_').upper()[:40]
    # 🎟️ جاي من رابط إعلان بكود (اتحفظ في كوكي) وداس «ابدأ مجاناً» من غير ما يختار باقة ⇒ الكود
    #    يفضل معاه. ومعاه ميعاد نهايته عشان «هيتطبّق على أول دفعة» متبقاش وعد مفتوح لكود يوم واحد.
    from clients.services.link_coupon import COOKIE as _COUPON_COOKIE, clean_code as _clean_coupon, live_coupon
    if not sub_intent_coupon and request.method != 'POST':
        sub_intent_coupon = _clean_coupon(request.COOKIES.get(_COUPON_COOKIE))
    try:
        _live_intent_coupon = live_coupon(sub_intent_coupon) if sub_intent_coupon else None
    except Exception:                       # صفحة التسجيل متقعش عشان كود
        logger.exception("[SIGNUP] coupon lookup failed code=%r", sub_intent_coupon)
        _live_intent_coupon = None
    sub_intent_ctx = {
        'sub_intent_plan': sub_intent_plan,
        'sub_intent_billing': sub_intent_billing,
        'sub_intent_method': sub_intent_method,
        'sub_intent_coupon': sub_intent_coupon,
        'sub_intent_coupon_ends': getattr(_live_intent_coupon, 'ends_at', None),
        'sub_intent_coupon_min': getattr(_live_intent_coupon, 'min_months', 1),
        # 🐛 [FIX]: «الكود X هيتطبّق على أول دفعة» كانت بتظهر حتى لكود غلط أو خلص
        'sub_intent_coupon_live': _live_intent_coupon is not None,
    }

    if request.method == 'POST':
        # 🛡️ IP throttle: 5 signups / hour / IP — يمنع بناء tenants عشوائية.
        ip = _client_ip(request)
        blocked, _ = _throttle(f"signup_ip:{ip}", limit=5, window=3600)
        if blocked:
            form = TenantSignupForm(request.POST)
            form.add_error(None, "🚫 محاولات تسجيل كثيرة من نفس الجهاز. حاول بعد ساعة.")
            return render(request, 'clients/signup_register.html', {'form': form, **sub_intent_ctx})

        form = TenantSignupForm(request.POST)

        # 🔁 «الإيميل ده عنده محل؟» — الفحص بيحصل **قبل** التحقق من الفورم عن قصد:
        #    لو الإيميل مسجّل، الرد لازم يبقى واحد مهما كان اللي في الطلب (اسم محل
        #    تاني، أو رابط بقى محجوز من التسجيل الأول). أي تحقق قبل كده بيرجّع
        #    صفحة مختلفة («الرابط محجوز») — وده نفسه تسريب.
        _email_posted = (request.POST.get('email') or '').strip().lower()
        if _email_posted:
            _existing_tenant = existing_workspace_for_email(_email_posted)
            if _existing_tenant is not None:
                # ✉️ إيميل واحد كل ساعة لنفس العنوان — الفورم مايتحولش لأداة إغراق.
                _mail_blocked, _ = _throttle(f"signup_repeat:{_email_posted}", limit=1, window=3600)
                if not _mail_blocked:
                    send_existing_workspace_email(_email_posted, _existing_tenant)
                return _neutral_signup_response(request, _email_posted,
                                                _signup_industry(request), sub_intent_ctx)

        if form.is_valid():
            data = form.cleaned_data
            # 📧 الإيميل بعد التطهير — مفتاح فحص «عنده محل؟»
            email_norm = (data.get('email') or '').strip().lower()
            company_name = data['company_name']
            industry = data.get('industry', 'automotive')
            business_type = data.get('business_type', 'service_center')

            # 🔗 الرابط اللي العميل كتبه (الفورم بيتحقق منه) — كان بيتجاهل ويتاخد من اسم الشركة.
            wanted = data.get('subdomain') or ''
            subdomain_slug = (wanted or slugify(company_name)).replace('-', '_')
            if not subdomain_slug:
                subdomain_slug = f"mt_{secrets.token_hex(3)}"
            if subdomain_slug[0].isdigit():
                subdomain_slug = f"tenant_{subdomain_slug}"

            schema_name = subdomain_slug
            success = False
            attempts = 0

            # 🐛 [FIX]: صفحة التسجيل متاحة على أي subdomain (حتى جوه شركة قائمة) و
            #    django-tenants بيرفض إنشاء شركة والاتصال على سكيمة شركة
            #    («Can't create tenant outside the public schema») — فكان بيطلع
            #    «تعذر بناء مساحة العمل». الإنشاء دايماً من السكيمة العامة.
            tenant = None
            from clients.services import email_verification as _ev
            _ev_gate = _ev.verification_required()
            with schema_context(get_public_schema_name()):
                while not success and attempts < 10:
                    try:
                        with transaction.atomic():
                            # 🔒 قفل على الإيميل + إعادة الفحص جوه نفس المعاملة:
                            #    ضغطتين ورا بعض على «سجّل» مايعملوش محلين. القفل
                            #    معاملة-محدود فبيتحرر لوحده، والتاني بيستنى الأول
                            #    ما يخلّص وبيشوف الصف اللي اتعمل.
                            with connection.cursor() as _cur:
                                _cur.execute(
                                    "SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)",
                                    [f"signup-email:{email_norm}"],
                                )
                            _dup_tenant = existing_workspace_for_email(email_norm)
                            if _dup_tenant is not None:
                                raise _RepeatSignup(_dup_tenant)

                            # 🎁 خلال التجربة بنديهم أعلى باقة (empire / print_enterprise)
                            # عشان يجرّبوا كل features. لما يدفعوا، بيختاروا الباقة اللي تناسبهم.
                            default_plan = 'print_enterprise' if industry == 'printing' else 'empire'

                            # 🌐 دولة المستأجر تُشتق من موقع التسجيل: من يسجّل عبر
                            #    ae.mousstec.com يطلع حساب إماراتي (AED) تلقائياً،
                            #    وأي دومين آخر → مصري (EGP). العملة/الضريبة تُشتق منها.
                            from erp_core.regions import region_from_request
                            signup_country = region_from_request(request)['country']

                            tenant = Client.objects.create(
                                schema_name=schema_name,
                                name=company_name,
                                owner_name=data.get('full_name', company_name),
                                email=data['email'],
                                phone=data.get('phone', ''),
                                industry=industry,
                                business_type=business_type,
                                # 💎 نوع النشاط اتشال من التسجيل ⇒ كارت «اختار نوع نشاطك» جوه السيستم
                                business_type_confirmed=data.get('business_type_chosen', True),
                                plan=default_plan,
                                country=signup_country,
                                signup_coupon=sub_intent_coupon,
                                # 🔒 القفل بالإيميل بس لو SIGNUP_EMAIL_VERIFICATION=required؛
                                # غير كده الشركة فعّالة فوراً وصاحبها يدخل على طول.
                                is_active=not _ev_gate,
                                email_verify_deadline=_ev.grace_deadline(),
                            )

                            from clients.services.market_seller import link_upgrade
                            link_upgrade(request, tenant)   # 🏪 بائع سوق بيرقّي ⇒ الشركة تتربط بمتجره
                            with schema_context(schema_name):
                                # 🐛 [FIX]: full_name قد يجي فاضي بعد strip — نمنع IndexError.
                                full_name_safe = (data.get('full_name') or company_name).strip()
                                name_parts = full_name_safe.split(' ', 1) if full_name_safe else [company_name]
                                admin_user, created = User.objects.get_or_create(
                                    username=data['email'],
                                    defaults={
                                        'email': data['email'],
                                        'first_name': name_parts[0],
                                        'last_name': name_parts[1] if len(name_parts) > 1 else '',
                                        'is_staff': True,
                                        'is_superuser': True,
                                    },
                                )
                                admin_user.set_password(data['password'])
                                admin_user.first_name = name_parts[0]
                                admin_user.last_name = name_parts[1] if len(name_parts) > 1 else ''
                                admin_user.is_staff = True
                                admin_user.is_superuser = True
                                admin_user.save()

                                try:
                                    # 👤 مالك الشركة لازم يبقى role='admin' بصلاحيات كاملة.
                                    # الـ inventory signal (post_save على User) بيـ auto-create
                                    # EmployeeProfile بـ role='cashier' الافتراضي قبل ما نوصل
                                    # هنا، فـ get_or_create يرجع الموجود من غير ما يحدّث.
                                    # update_or_create يضمن الـ role الصح حتى لو موجود مسبقاً.
                                    from inventory.models import EmployeeProfile, Branch
                                    branch = Branch.objects.filter(name="الفرع الرئيسي").first()
                                    EmployeeProfile.objects.update_or_create(
                                        user=admin_user,
                                        defaults={
                                            'role': 'admin',
                                            'branch': branch,
                                            'can_edit_posted_invoices': True,
                                        },
                                    )
                                except Exception as profile_err:
                                    # لو table الـ EmployeeProfile مش موجود (مطابع) — تجاهل بصمت
                                    logger.warning(f"⚠️ [SIGNUP]: EmployeeProfile setup skipped — {profile_err}")

                            base_domain = os.getenv('BASE_DOMAIN', 'mousstec.com')
                            url_safe_slug = schema_name.replace('_', '-')
                            Domain.objects.get_or_create(
                                domain=f"{url_safe_slug}.{base_domain}",
                                defaults={'tenant': tenant, 'is_primary': True},
                            )

                            # 💳 سجل اشتراك ابتدائي — لازم يتعمل من signup عشان يظهر في
                            # لوحة الإدارة الذكية (TenantSubscription admin)، وعلشان نظام
                            # الفوترة و الـ entitlements يقدر يقرأ منه. غير مفعّل افتراضياً
                            # — الأدمن بيفعّل الباقة يدوياً أو لما العميل يدفع.
                            # 🎁 [Trial Fix]: لازم نـ link الـ Plan الفعلي عشان
                            # effective_entitlements يرجّع features الـ empire/enterprise
                            # خلال التجربة. بدون كده الـ EntitlementService.has() = False
                            # على كل feature → العميل يلاقي كل حاجة مقفولة.
                            from clients.models import TenantSubscription, Plan
                            from clients.services.plan_mapping import resolve_plan_slug
                            trial_plan_slug = resolve_plan_slug(default_plan)
                            trial_plan_obj = (
                                Plan.objects.filter(slug=trial_plan_slug, is_active=True).first()
                                if trial_plan_slug else None
                            )
                            TenantSubscription.objects.get_or_create(
                                tenant=tenant,
                                defaults={
                                    'plan': trial_plan_obj,
                                    'is_active': False,
                                },
                            )

                            # 📣 الشركة جت من أنهي إعلان/حملة + حدث «تسجيل» لفيسبوك (بعد الـ commit)
                            from clients.services import attribution, meta_capi
                            attribution.save_for_tenant(tenant, request)
                            meta_capi.send('CompleteRegistration', tenant, event_id=f'reg-{tenant.pk}',
                                           source_url=request.build_absolute_uri())
                            # 🔔 «زبون دخل المحل» — إيميل فوري لصاحب المنصة يكلّمه في أول ساعة
                            from clients.services import sales_alerts
                            transaction.on_commit(lambda t=tenant: sales_alerts.new_signup(t))

                        success = True

                    except _RepeatSignup as _dup:
                        # 🔁 الإيميل ده عنده محل — مفيش محل تاني، ومفيش لمس للمحل القديم.
                        #    الإيميل بيروح على العنوان نفسه بس، والرد زي أي تسجيل بالحرف.
                        send_existing_workspace_email(email_norm, _dup.tenant)
                        return _neutral_signup_response(request, email_norm,
                                                        _signup_industry(request), sub_intent_ctx)

                    except Exception as e:
                        if "already exists" in str(e).lower() or "unique constraint" in str(e).lower():
                            attempts += 1
                            schema_name = f"{subdomain_slug}_{secrets.token_hex(2)}"
                        else:
                            logger.error(f"🔴 [SaaS PROVISIONING CRASH]: {str(e)}")
                            form.add_error(None, _t("🛑 عذراً، تعذر بناء مساحة العمل. يرجى المحاولة لاحقاً."))
                            return render(request, 'clients/signup_register.html', {'form': form, **sub_intent_ctx})

            if success:
                url_safe_final = schema_name.replace('_', '-')
                base_domain = os.getenv('BASE_DOMAIN', 'mousstec.com')
                # رابط صفحة دخول المحل الجديد — مكانه بقى الإيميل مش الشاشة
                login_url = f"https://{url_safe_final}.{base_domain}/login/"
                # 🔥 أول زيارة للدومين الجديد هي اللي بتطلّع شهادة HTTPS بتاعته (Caddy on-demand)
                _warm_tenant_tls(f"{url_safe_final}.{base_domain}")

                # 🔒 تأكيد الإيميل (clients/services/email_verification.py): لو الإرسال
                #    متظبط الرابط بيروح على الإيميل بس — قبل كده كان بيظهر هنا ويتفتح
                #    لوحده (أي حد يسجّل بإيميل مش بتاعه). لو مش متظبط/فشل ⇒ على الشاشة.
                from clients.services import email_verification as ev
                verify_token = ev.make_token(schema_name, admin_user.id, data['email'])
                # الرابط على الدومين الرئيسي (لو التسجيل اتعمل من جوه شركة)
                public_host = request.get_host()
                if getattr(getattr(request, 'tenant', None), 'schema_name',
                           get_public_schema_name()) != get_public_schema_name():
                    _port = public_host.partition(':')[2]
                    public_host = base_domain + (f':{_port}' if _port else '')
                verify_url = ev.verify_url(request, verify_token, host=public_host)
                email_sent = False
                if ev.verification_required():
                    email_sent = ev.send_verification_email(
                        data['email'], company=company_name, url=verify_url,
                        name=data['full_name'], login_url=login_url)
                    if not email_sent:
                        logger.error("[SIGNUP] verification email to %s failed", data['email'])
                else:
                    # 🚀 محاولة في الخلفية (منافذ SMTP محظورة على أغلب السحابات وبتعلّق الطلب).
                    import threading
                    threading.Thread(
                        target=ev.send_verification_email, args=(data['email'],),
                        kwargs={'company': company_name, 'url': verify_url,
                                'name': data['full_name'], 'login_url': login_url},
                        daemon=True,
                    ).start()

                # 🐛 [FIX]: الرد بقى **واحد** في الحالتين — تسجيل جديد أو إيميل
                #    عنده محل. الشاشة مابتقولش أي حاجة عن المحل (لا رابط، لا توكن)،
                #    والفرق كله في الإيميل اللي بيروح لصاحب العنوان بس.
                return _neutral_signup_response(request, email_norm,
                                                _signup_industry(request), sub_intent_ctx)
            else:
                form.add_error(None, _t("🛑 فشل التأسيس: الأسماء مقفلة، جرب اسماً مختلفاً."))
    else:
        # من غير ?industry= (جاي من صفحة السيارات/المطابع) مفيش مجال مختار — العميل بيختار بنفسه.
        initial_industry = request.GET.get('industry', '')
        if initial_industry not in ('automotive', 'printing'):
            initial_industry = ''
        default_btype = {'automotive': 'service_center', 'printing': 'print_shop'}.get(initial_industry, '')
        from clients.services.market_seller import signup_initial   # 🏪 بائع بيرقّي ⇒ بياناته متعبّية
        form = TenantSignupForm(initial=signup_initial(request, {'industry': initial_industry, 'business_type': default_btype}))

    return render(request, 'clients/signup_register.html', {'form': form, **sub_intent_ctx})

# =====================================================================
# 🌍 Smart post-login redirect
# =====================================================================
@login_required(login_url='/secure-portal/login/')
def smart_post_login_redirect(request):
    """Universal post-login landing for tenant users.

    Per business requirement (Week 4 polish): EVERY tenant user — regardless
    of role (admin, manager, sales, cashier, accountant, stock, tech, engineer,
    hr) — lands on `/system/dashboard/` after login. The dashboard itself
    surfaces only role-appropriate KPIs / tiles via strict template-level
    `{% if %}` gates. This removes the previous role-based workspace splits.

    Precedence:
      1. Superuser on public schema → /superadmin/
      2. Tenant (printing industry)  → admin URL (sector divergence preserved)
      3. ANY tenant user (automotive) → /system/dashboard/
      4. Public schema, non-admin     → /login/
    """
    tenant = getattr(request, 'tenant', None)
    schema = getattr(connection, 'schema_name', 'public')

    if request.user.is_superuser and schema == 'public':
        return redirect('/superadmin/')

    if tenant and schema != 'public':
        return redirect(_tenant_landing_url(request.user, tenant))

    return redirect('/login/')


def _tenant_landing_url(user, tenant):
    """أول صفحة للمستخدم بعد الدخول على شركته — حسب قطاعها.

    🐛 [FIX]: الدخول الموحّد (/login/ ← /auto-login/) كان بيودّي الكل على
    /system/dashboard/ — وده قسم السيارات، فصاحب المطبعة كان بيدخل على صفحة
    «404 — هذا القسم غير متوفر لحسابك» بعد كل تسجيل دخول. الدالة دي هي
    المرجع الوحيد للوجهة (بيستخدمها /auth/redirect/ و/auto-login/).
    """
    admin_url = os.getenv('ADMIN_URL', 'secure-portal')
    # 💬 شركات «الأتمتة فقط» → لوحة الأتمتة (نفس منطق الصفحة الرئيسية)
    try:
        from omnichannel.models import TenantChannelConfig
        omni = TenantChannelConfig.objects.filter(tenant=tenant, standalone_mode=True).first()
        if omni is not None:
            return '/omnichannel/console/' if omni.subscription_is_valid else '/omnichannel/'
    except Exception:
        pass

    # Printing tenants live in a different sector entirely — keep them
    # on their existing admin landing.
    if getattr(tenant, 'industry', 'automotive') == 'printing':
        # 🆕 Role-based fast landing — if the user is a Designer
        # (has an Employee + Designer profile or HR Employee w/ designer
        # role), route them straight to /hr/designer/ for the fast
        # dashboard instead of the heavy admin index.
        try:
            from hr.models import Employee
            emp = Employee.objects.filter(user=user, is_active=True).first()
            if emp is not None and not user.is_superuser:
                # المصمم → اللوحة السريعة
                if emp.department == 'design':
                    return '/hr/designer/'
                # HR Manager أو قسم HR → لوحة المدير
                if emp.is_hr_manager or emp.department == 'hr':
                    return '/hr/manager/'
                # الباقي (printing/sales/accounting) → الـ admin
                # (مستقبلاً ممكن نعمل لوحات لكل قسم)
        except Exception:
            # Don't break login if HR module is unavailable — fall through
            pass
        return f'/{admin_url}/'

    # 🎯 [Unified Landing Policy] All automotive-tenant users land here.
    # No more per-role workspace branching — the dashboard handles RBAC.
    return '/system/dashboard/'


def _find_user_across_tenants(identifier: str):
    """
    يدوّر على كل tenant active/trial ويلاقي User بنفس الإيميل (أو username).
    بيرجع dict {'tenant': Client, 'user_id': int} أو None.

    🚀 تحسين: نتذكر الـ mapping (email → tenant) في الكاش لمدة 12 ساعة
    عشان نوقف الـ O(N tenants) loop في كل محاولة دخول. الكاش يبقى صالح
    طول ما الـ user مش متنقل بين tenants — وهو نادر جداً.
    """
    cache_key = f"login_lookup:{identifier}"
    cached = cache.get(cache_key)
    if cached:
        try:
            t = Client.objects.filter(
                schema_name=cached['schema_name'], status__in=['active', 'trial']
            ).only('id', 'schema_name', 'name', 'status').first()
            if t:
                with transaction.atomic():
                    with schema_context(t.schema_name):
                        if User.objects.filter(pk=cached['user_id'], is_active=True).exists():
                            return {'tenant': t, 'user_id': cached['user_id']}
        except Exception:
            pass
        cache.delete(cache_key)

    tenants = (
        Client.objects.exclude(schema_name='public')
        .filter(status__in=['active', 'trial'])
        .only('id', 'schema_name', 'name', 'status')
    )
    for t in tenants:
        try:
            # 🛡️ atomic لكل مستأجر: لو schema شركة تالفة/نص-مهاجَرة رمت خطأ،
            # الـ savepoint بيترول-باك ويسيب الاتصال سليم للمستأجر اللي بعده،
            # فمحاولة الدخول ماتنكسرش بسبب شركة واحدة معطوبة.
            with transaction.atomic():
                with schema_context(t.schema_name):
                    u = (
                        User.objects.filter(email__iexact=identifier, is_active=True).first()
                        or User.objects.filter(username__iexact=identifier, is_active=True).first()
                    )
                    if u:
                        cache.set(cache_key, {'schema_name': t.schema_name, 'user_id': u.id}, timeout=43200)
                        return {'tenant': t, 'user_id': u.id}
        except Exception:
            continue
    return None


def _phone_variants(identifier: str) -> list[str]:
    """01012345678 / +201012345678 / 201012345678 / 1012345678 ⇒ كل الصيغ اللي ممكن تكون متسجّلة."""
    import re
    if '@' in identifier:
        return []
    raw = re.sub(r'[^\d+]', '', identifier)
    digits = raw.lstrip('+')
    if digits.startswith('00'):
        digits = digits[2:]
    if not digits.isdigit() or len(digits) < 9:
        return []
    local = '0' + digits[2:] if digits.startswith('20') else (digits if digits.startswith('0') else '0' + digits)
    intl = '20' + local[1:]
    return list(dict.fromkeys([raw, digits, local, intl, '+' + intl]))


def _find_owner_by_phone(identifier: str, password: str):
    """دخول برقم موبايل الشركة: حساب المالك (إيميل الشركة) في الشركة اللي رقمها ده وكلمة سرها صح."""
    variants = _phone_variants(identifier)
    if not variants or not password:
        return None
    tenants = (Client.objects.exclude(schema_name='public').filter(status__in=['active', 'trial'], phone__in=variants)
               .only('id', 'schema_name', 'name', 'status', 'email'))
    for t in tenants:
        if not t.email:
            continue
        try:
            with transaction.atomic():
                with schema_context(t.schema_name):
                    u = User.objects.filter(email__iexact=t.email, is_active=True).first()
                    if u and u.check_password(password):
                        return {'tenant': t, 'user_id': u.id}
        except Exception:
            continue
    return None


def _build_login_url_for_tenant(request, tenant) -> str | None:
    """يبني الـ URL الكامل لصفحة login شركة معينة (يستخدم Domain أو fallback subdomain)."""
    domain = Domain.objects.filter(tenant=tenant).first()
    if domain:
        host = domain.domain
    else:
        safe_slug = tenant.schema_name.replace('_', '-')
        request_host = request.get_host()
        host_parts = request_host.split('.')
        base_host = '.'.join(host_parts[-2:]) if len(host_parts) > 2 else request_host
        host = f"{safe_slug}.{base_host}"
    return f"{request.scheme}://{host}/{ADMIN_URL}/login/"


@never_cache
@ensure_csrf_cookie
def client_login_finder(request):
    """غلاف آمن لصفحة الدخول — يمنع أي استثناء غير متوقع من تحويلها لصفحة 500.

    صفحة الدخول نقطة حرجة؛ أي عطل عابر (قاعدة بيانات، كاش، schema شركة تالفة،
    خطأ في lookup بين المستأجرين… إلخ) كان بيطلّع للمستخدم صفحة "500 - Internal
    Server Error" الجافة. هنا بنمسك أي استثناء، نسجّله في اللوج بالـ traceback
    الكامل (عشان السوبر أدمن يشوف السبب الحقيقي في SystemErrorLog/اللوج)،
    ونرجّع للمستخدم رسالة ودّية يقدر يعيد المحاولة بعدها.
    """
    try:
        return _client_login_finder_impl(request)
    except Exception:
        logger.exception("🚨 [LOGIN] client_login_finder crashed — serving safe fallback page")
        friendly = 'حدث خطأ مؤقت أثناء محاولة تسجيل الدخول. برجاء المحاولة مرة أخرى بعد لحظات، ولو استمرت المشكلة تواصل مع الدعم.'
        try:
            last_email = request.POST.get('email', '').strip().lower()
        except Exception:
            last_email = ''
        # المستوى الأول: نحاول نرجّع نفس صفحة الدخول برسالة ودّية.
        try:
            return render(request, 'clients/login_finder.html', {
                'error': friendly,
                'last_email': last_email,
            })
        except Exception:
            # المستوى الثاني: لو القالب نفسه هو مصدر العطل (زي خطأ صياغة/
            # {% trans %} من غير load) — القالب مش هيتصيّر تاني، فبنرجّع صفحة
            # HTML بسيطة قائمة بذاتها بلا أي اعتماد على template engine.
            # ده بيضمن إن صفحة الدخول ما تطلّعش 500 أبداً مهما حصل.
            logger.exception("🚨 [LOGIN] login_finder.html itself failed to render — using template-free fallback")
            from django.utils.html import escape
            from django.http import HttpResponse
            html = (
                '<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
                '<title>تسجيل الدخول | Mouss Tec</title>'
                '<style>body{font-family:system-ui,-apple-system,"Segoe UI",Tahoma,sans-serif;'
                'background:#0f172a;color:#e2e8f0;display:flex;min-height:100vh;margin:0;'
                'align-items:center;justify-content:center;text-align:center;padding:24px}'
                '.card{max-width:420px;background:#1e293b;border:1px solid #334155;'
                'border-radius:16px;padding:32px}a.btn{display:inline-block;margin-top:20px;'
                'background:linear-gradient(135deg,#7c3aed,#4f46e5);color:#fff;text-decoration:none;'
                'padding:12px 28px;border-radius:10px;font-weight:800}</style></head>'
                '<body><div class="card"><h1 style="font-size:20px;margin:0 0 12px">تسجيل الدخول</h1>'
                f'<p style="color:#f59e0b;font-weight:700">{escape(friendly)}</p>'
                '<a class="btn" href="/login/">إعادة المحاولة</a></div></body></html>'
            )
            # 200 (مش 500) عشان المستخدم يشوف صفحة سليمة ويعيد المحاولة.
            return HttpResponse(html)


def _client_login_finder_impl(request):
    """
    صفحة دخول موحّدة بأسلوب Odoo:
    - يدخل المستخدم email + password → النظام يلاقي شركته ويسجّل دخوله مباشرة
      عبر redirect موقّع للـ subdomain (auto-login).
    - لو ادخل phone/email بدون password → fallback للسلوك القديم (يلاقي الشركة
      ويعرضله رابط دخولها).
    """
    error = None
    # 🐛 [FIX]: صفحة «احفظ رابط حسابك» بقت /login/ — اللي داخل بالفعل ويفتحها كان بيلاقي فورم
    #    الدخول تاني. على دومين الشركة بيروح على طول للوحة قطاعه.
    if (request.method == 'GET' and getattr(request.user, 'is_authenticated', False)
            and getattr(getattr(request, 'tenant', None), 'schema_name', get_public_schema_name())
            != get_public_schema_name()):
        return redirect('smart_post_login_redirect')
    if request.method == 'POST':
        identifier = request.POST.get('email', '').strip().lower()
        # 🐛 [FIX]: ما نـ strip() الـ password — لو فيه مسافة في الآخر مقصودة
        # هنكسر الدخول. Django check_password بيقارن byte-by-byte.
        password = request.POST.get('password', '')

        if not identifier:
            return render(request, 'clients/login_finder.html', {'error': _t('أدخل البريد أو رقم الموبايل')})

        # 🛡️ Rate-limit: 10 محاولات / 5 دقايق لكل IP + 5 لكل email
        # يحمي من brute-force على الـ universal login.
        ip = _client_ip(request)
        ip_blocked, _ = _throttle(f"login_ip:{ip}", limit=10, window=300)
        email_blocked, _ = _throttle(f"login_email:{identifier}", limit=5, window=300)
        if ip_blocked or email_blocked:
            return render(request, 'clients/login_finder.html', {
                'error': _t('🚫 محاولات دخول كثيرة. حاول بعد 5 دقايق أو استرجع حسابك.'),
                'last_email': identifier,
            })

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # المسار الأساسي (Odoo-style): email + password → دخول تلقائي
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        if password:
            # 🎯 لو إحنا على دومين شركة معيّنة (subdomain)، نجرّبها الأول.
            # ده بيمنع اللخبطة لما نفس الإيميل موجود في أكثر من شركة —
            # الدخول من fixit-02e0.mousstec.com يفضّل fixit_02e0 نفسها بدل
            # ما يقع على أول شركة عشوائية بنفس الإيميل.
            match = None
            current_tenant = getattr(request, 'tenant', None)
            if current_tenant is not None and getattr(current_tenant, 'schema_name', 'public') != 'public':
                try:
                    with schema_context(current_tenant.schema_name):
                        cu = (
                            User.objects.filter(email__iexact=identifier, is_active=True).first()
                            or User.objects.filter(username__iexact=identifier, is_active=True).first()
                        )
                        if cu and cu.check_password(password):
                            match = {'tenant': current_tenant, 'user_id': cu.id}
                except Exception:
                    match = None
            if match is None:
                match = _find_user_across_tenants(identifier)
            if match is None:
                # 🐛 [FIX]: الخانة مكتوب فيها «الإيميل أو 01xxxxxxxxx» بس الدخول بالموبايل + كلمة السر
                #    كان بيقول «لا يوجد حساب» — الموبايل متسجّل على الشركة (Client.phone) مش على المستخدم.
                match = _find_owner_by_phone(identifier, password)
            if match:
                tenant = match['tenant']
                user_id = match['user_id']

                # تحقّق من كلمة السر داخل schema الشركة
                password_ok = False
                with schema_context(tenant.schema_name):
                    try:
                        u = User.objects.get(pk=user_id, is_active=True)
                        password_ok = u.check_password(password)
                    except User.DoesNotExist:
                        password_ok = False

                if not password_ok:
                    return render(request, 'clients/login_finder.html', {
                        'error': _t('كلمة السر غير صحيحة. حاول مرة أخرى أو استرجع حسابك.'),
                        'last_email': identifier,
                    })

                # 🔐 MFA challenge — لو المستخدم مفعّل 2FA، نوجّهه للـ challenge
                # قبل ما نديله auto-login token. السيكرت مش بيخرج من schema الـ tenant.
                mfa_required = False
                try:
                    with schema_context(tenant.schema_name):
                        from inventory.models import UserMFA
                        mfa_required = UserMFA.objects.filter(
                            user_id=user_id, is_enabled=True
                        ).exists()
                except Exception:
                    mfa_required = False

                if mfa_required:
                    next_url_raw = (request.POST.get('next') or request.GET.get('next') or '').strip()
                    if not _is_safe_path(next_url_raw):
                        next_url_raw = ''
                    from clients.views.mfa_views import issue_mfa_challenge
                    chal_token = issue_mfa_challenge(tenant, user_id, next_url_raw)
                    return redirect(f'/account/mfa/challenge/?token={chal_token}')

                # 🔒 Email-verification gate — يمنع دخول tenants لم تُؤكَّد
                # بعد. نعرض زرّ resend بدل ما نسيب المستخدم تايه.
                if not tenant.is_active:
                    from clients.services import email_verification as ev
                    if not ev.verification_required():
                        # 🐛 [FIX]: من غير إرسال إيميلات الرابط بيظهر على شاشة التسجيل بس — العميل اللي
                        #    قفلها كان بيتقفل برا حسابه («ابعت الرابط» بيبعت إيميل مابيوصلش). كلمة السر
                        #    الصح بتثبت إنه صاحب الحساب زي الرابط بالظبط ⇒ تفعيل ودخول.
                        tenant.is_active = True
                        with schema_context(get_public_schema_name()):
                            tenant.save(update_fields=['is_active'])
                if not tenant.is_active:
                    return render(request, 'clients/login_finder.html', {
                        'error': _t('إيميلك لسه مش متفعّل. ابعت الرابط من جديد.'),
                        'last_email': identifier,
                        'verification_required': True,
                        'verify_email': identifier,
                    })

                # ✅ توقيع توكن دخول مؤقت (120 ثانية) + redirect للـ subdomain
                from django.core import signing
                import time
                # 🐛 [Bug #2 FIX] Preserve ?next=… across the cross-tenant
                # login round-trip. Without this, every click on a tile from
                # an expired session sends the user to /system/dashboard/
                # instead of their intended target — felt like a "logout".
                next_url = (
                    request.POST.get('next')
                    or request.GET.get('next')
                    or ''
                ).strip()
                # Only honor safe same-host paths to block open-redirect abuse.
                if not _is_safe_path(next_url):
                    next_url = ''
                token = signing.dumps({
                    'schema_name': tenant.schema_name,
                    'user_id': user_id,
                    'created': int(time.time()),
                    'next': next_url,
                }, salt='tenant-auto-login-token')

                domain = Domain.objects.filter(tenant=tenant).first()
                if not domain:
                    return render(request, 'clients/login_finder.html', {
                        'error': _t('خطأ في إعدادات نطاق الشركة. اتصل بالدعم.'),
                    })
                protocol = 'https' if request.is_secure() else request.scheme
                host = _with_request_port(domain.domain, request)
                target_url = f"{protocol}://{host}/auto-login/?token={token}"
                return redirect(target_url)

            # مفيش user بنفس الإيميل في أي شركة — 🐛 [FIX]: ولو حساب سوق داخل من «دخول الشركات» ⇒ رابط دخول السوق (market_login_hint)
            return render(request, 'clients/login_finder.html', {
                'error': _t('لا يوجد حساب بهذا البريد أو كلمة السر غير صحيحة.'), 'last_email': identifier,
                'market_login_url': market_account_login_url(identifier)})

        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        # Fallback (بدون password): البحث القديم بإيميل/موبايل الشركة
        # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        tenant = Client.objects.filter(email__iexact=identifier).exclude(schema_name='public').first()
        if not tenant:
            tenant = Client.objects.filter(phone=identifier).exclude(schema_name='public').first()
        if not tenant:
            tenant = Client.objects.filter(
                models.Q(name__icontains=identifier) | models.Q(schema_name=identifier)
            ).exclude(schema_name='public').first()

        if tenant:
            return render(request, 'clients/login_finder.html', {
                'found_tenant': tenant,
                'login_url': _build_login_url_for_tenant(request, tenant),
            })

        error = _t("لا يوجد حساب مرتبط بهذا البريد أو رقم الموبايل. تأكد من البيانات أو أنشئ حساباً جديداً.")
    return render(request, 'clients/login_finder.html', {'error': error})

# =====================================================================
# 🚪 Auto-Login على الـ Tenant Subdomain (نتيجة universal login من public)
# =====================================================================
def tenant_auto_login(request):
    """
    GET /auto-login/?token=xxx
    يُستدعى من الـ subdomain بعد ما المستخدم نجح في universal login على
    الـ public. يتحقق من التوكن ويسجّل دخول المستخدم الفعلي (مش admin
    impersonation) ثم يوجّهه للوحة المناسبة.
    """
    from django.contrib.auth import login as auth_login, logout as auth_logout
    from django.core import signing

    # 🐛 [FIX]: أي مشكلة في التوكن كانت بتودّي على لوحة Django الفنية (/secure-portal/login/) —
    #    صاحب شركة لسه مسجّل بيشوف صفحة إنجليزي غريبة ويقفل. دلوقتي على صفحة الدخول العادية
    #    بتاعة الشركة مع رسالة «ادخل بإيميلك وكلمة السر».
    login_url = '/login/'
    token = request.GET.get('token', '').strip()
    if not token:
        return redirect(login_url)

    try:
        data = signing.loads(token, salt='tenant-auto-login-token', max_age=300)
    except signing.SignatureExpired:
        # 🐛 [FIX]: توكن صفحة «تم التأسيس» كان بيعيش ٥ دقايق بس — اللي بيقرا الصفحة أو
        #    بيستنى شهادة HTTPS الدومين الجديد كان بيوصل والتوكن خلص. توكن التسجيل (signup)
        #    بس بياخد مهلة أطول؛ توكن الدخول الموحّد زي ما هو.
        try:
            data = signing.loads(token, salt='tenant-auto-login-token', max_age=SIGNUP_LOGIN_TOKEN_MAX_AGE)
        except signing.BadSignature:
            data = None
        if not data or not data.get('signup'):
            return redirect(f'{login_url}?msg=token_expired')
    except signing.BadSignature:
        return redirect(f'{login_url}?msg=token_expired')

    schema_name = data.get('schema_name')
    user_id = data.get('user_id')
    current_schema = getattr(connection, 'schema_name', 'public')

    # لازم نكون على الـ subdomain الصحيح
    if not schema_name or current_schema == 'public' or current_schema != schema_name:
        return redirect(login_url)

    # نظّف الـ session قبل الدخول (نفس منطق impersonate_login لمنع تسرّب جلسة)
    if request.user.is_authenticated:
        auth_logout(request)
    request.session.flush()

    try:
        user = User.objects.get(pk=user_id, is_active=True)
    except User.DoesNotExist:
        return redirect(login_url)

    auth_login(request, user, backend='clients.backends.CaseInsensitiveEmailBackend')

    # 🐛 [Bug #2 FIX] Honor the `next` URL the user originally clicked.
    # Safe-path validation already happened at sign time, but defence in depth.
    next_url = (data.get('next') or '').strip()
    if _is_safe_path(next_url):
        return redirect(next_url)

    # 🧭 [UX FIX]: صاحب الشركة (staff/superuser) كان بيتوجّه للوحة Django
    #    الخام بقوائمها الإنجليزي، بدل لوحة الشغل الحقيقية (/system/dashboard/)
    #    اللي فيها زرار «لوحة التحكم الكاملة» للي محتاجها — والمطابع على لوحتها.
    return redirect(_tenant_landing_url(user, getattr(request, 'tenant', None)))


def owner_auto_login(request):
    """
    GET /account/owner-login/?token=xxx  (على الدومين العام mousstec.com)
    دخول مباشر للسوبر أدمن بدون باسورد — لتفادي مشاكل الـ autofill/القفل.
    التوكن بيتولّد من أمر `owner_login_link` على السيرفر، صالح 10 دقائق،
    وبيسجّل دخول مستخدم is_superuser فقط على السكيمة العامة.
    """
    from django.contrib.auth import login as auth_login, logout as auth_logout
    from django.core import signing

    token = request.GET.get('token', '').strip()
    if not token:
        return redirect(f'/{ADMIN_URL}/login/')
    try:
        data = signing.loads(token, salt='owner-auto-login', max_age=600)
    except (signing.BadSignature, signing.SignatureExpired):
        return redirect(f'/{ADMIN_URL}/login/?msg=token_expired')

    # لازم نكون على الدومين العام (public)
    if getattr(connection, 'schema_name', 'public') != 'public':
        return redirect(f'/{ADMIN_URL}/login/')

    if request.user.is_authenticated:
        auth_logout(request)
    request.session.flush()

    try:
        user = User.objects.get(pk=data.get('user_id'), is_active=True, is_superuser=True)
    except User.DoesNotExist:
        return redirect(f'/{ADMIN_URL}/login/')

    auth_login(request, user, backend='clients.backends.CaseInsensitiveEmailBackend')
    return redirect(f'/{ADMIN_URL}/')

# =====================================================================
# 📰 Landing pages
# =====================================================================
def landing_starting_price(request):
    """💰 أقل سعر شهري لباقة مدفوعة — بيظهر فوق في الصفحة الرئيسية («الباقات تبدأ من …»)
    عشان الزائر يشوف رقم من غير ما يروح صفحة الأسعار.

    نفس حساب صفحة الأسعار بالظبط (Plan.price_for_period بالعرض المؤقت لو شغّال)،
    والموقع الإماراتي بيعرض سعر الدرهم بس (لو مفيش سعر درهم مابنعرضش رقم — الاشتراك هناك
    عن طريق الدعم). أي مشكلة في القاعدة ⇒ None والصفحة تكمّل عادي من غير الرقم.
    """
    try:
        from clients.models import Plan
        from erp_core.regions import region_from_request
        region = region_from_request(request)
        is_ae = region['country'] == 'AE'
        best = None
        for plan in Plan.objects.filter(is_active=True, monthly_price__gt=0):
            base = plan.monthly_price
            if is_ae:
                base = getattr(plan, 'monthly_price_aed', 0) or 0
                if base <= 0:
                    continue
            price = plan.price_for_period(1, base)
            if price > 0 and (best is None or price < best):
                best = price
        if best is None:
            return None
        # 🐛 [FIX]: رمز العملة بلغة الصفحة — region['currency_symbol'] بلغة الدولة (عربي)،
        #    فالموقع الإنجليزي كان بيعرض «249 ج.م» بدل «249 EGP».
        from django.utils.translation import get_language
        from erp_core.localization import currency_symbol
        lang = 'en' if (get_language() or 'ar').startswith('en') else 'ar'
        return {'amount': best, 'symbol': currency_symbol(region['currency'], lang)}
    except Exception:
        logger.exception('[LANDING] starting price lookup failed')
        return None


def mousstec_landing_page(request):
    from erp_core.seo import jsonld, organization_ld
    return render(request, 'clients/landing.html', {
        'seo_jsonld': jsonld(organization_ld()),
        'starting_price': landing_starting_price(request),
    })


def set_region(request):
    """🌍 يبدّل دولة المنصة (مصر/الإمارات) على *نفس الدومين* عبر كوكي، ثم
    يرجّع لنفس الصفحة. بديل موثوق لتبديل الـ subdomain اللي بيحتاج DNS/شهادة.

    مثال: /set-region/?to=AE&next=/pricing/
    """
    from django.http import HttpResponseRedirect
    from django.utils.http import url_has_allowed_host_and_scheme
    from erp_core.regions import MT_REGION_COOKIE, _VALID_COUNTRIES

    to = (request.GET.get('to') or request.POST.get('to') or '').strip().upper()
    nxt = request.GET.get('next') or request.POST.get('next') or '/'
    # امنع open-redirect: لازم يكون مسار داخلي على نفس الـ host.
    if not url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        nxt = '/'
    resp = HttpResponseRedirect(nxt)
    if to in _VALID_COUNTRIES:
        resp.set_cookie(
            MT_REGION_COOKIE, to,
            max_age=60 * 60 * 24 * 365,  # سنة
            samesite='Lax',
            secure=getattr(settings, 'CSRF_COOKIE_SECURE', False),
        )
    return resp


def automotive_landing_page(request):
    """صفحة تعريفية كاملة بقطاع السيارات — مميزات، أسعار، وطريقة التسجيل"""
    return render(request, 'clients/auto_landing.html')


def _learn_page(request, sector):
    """🎓 تعليم السيستم — فيديوهات قصيرة لكل جزء في القطاع (clients/tutorials.py).

    عامة (من غير تسجيل دخول) عشان تتعرض في صفحة القطاع. لو المستخدم داخل من شركته
    كل درس بيبان جنبه «افتح الشاشة وجرّب» اللي بتوديه للشاشة اللي في الفيديو.
    """
    from clients.tutorials import SECTORS, lessons_for
    in_app = request.user.is_authenticated and connection.schema_name != get_public_schema_name()
    return render(request, 'clients/learn.html', {
        'lessons': lessons_for(sector), 'sector': SECTORS[sector], 'in_app': in_app,
    })


def automotive_learn_page(request):
    """🎓 تعليم السيستم لمراكز الصيانة ومحلات قطع الغيار."""
    return _learn_page(request, 'automotive')


def printing_learn_page(request):
    """🎓 تعليم السيستم للمطابع واستوديوهات التصميم."""
    return _learn_page(request, 'printing')


def printing_landing_page(request):
    """صفحة تعريفية كاملة بقطاع المطابع والتصميم.

    كروت باقات التصاميم بتيجي من DesignPackage model، مفصولة بـ target_audience:
      • customer_packages → باقات الأفراد (الجزء العلوي)
      • designer_packages → باقات المصممين والاستوديوهات (الجزء السفلي)
    أي تعديل من Super Admin يظهر فوراً — مفيش hardcoded.
    """
    base_qs = DesignPackage.objects.filter(is_active=True).order_by('sort_order', 'designs_count')

    customer_packages = list(base_qs.filter(target_audience='customer'))
    designer_packages = list(base_qs.filter(target_audience='designer'))

    # Featured fallback: لو مفيش is_featured متعبّى نعتبر التاني من ضمن 3 أو الـ middle = الأكثر طلباً
    def _mark_popular(pkgs):
        if not pkgs:
            return
        if any(p.is_featured for p in pkgs):
            return  # عند الأدمن control كامل
        if len(pkgs) >= 3:
            pkgs[len(pkgs) // 2].is_featured = True  # in-memory only

    _mark_popular(customer_packages)
    _mark_popular(designer_packages)

    return render(request, 'clients/print_landing.html', {
        'customer_packages': customer_packages,
        'designer_packages': designer_packages,
    })

# =====================================================================
# 🔑 استرجاع كلمة السر / العثور على الحساب (Password Recovery)
# =====================================================================
def account_recovery(request):
    """
    نظام استرجاع الحساب متعدد الخطوات:
    الخطوة 1: البحث بالموبايل أو الإيميل → عرض الحساب
    الخطوة 2: إرسال كود تحقق (OTP) عبر الإيميل
    الخطوة 3: إعادة تعيين كلمة السر
    """
    context = {'step': 'search'}

    if request.method == 'POST':
        step = request.POST.get('step', 'search')

        if step == 'search':
            query = request.POST.get('query', '').strip()
            if not query:
                context['error'] = _t('أدخل رقم الموبايل أو البريد الإلكتروني')
                return render(request, 'clients/account_recovery.html', context)

            # 🛡️ Rate-limit OTP send: 3 طلبات / 10 دقايق / IP + 3 / tenant.
            ip = _client_ip(request)
            ip_blocked, _ = _throttle(f"recovery_ip:{ip}", limit=3, window=600)
            if ip_blocked:
                context['error'] = _t('🚫 طلبات استرجاع كثيرة. حاول بعد 10 دقايق.')
                return render(request, 'clients/account_recovery.html', context)

            tenant = None
            matched_user = None

            tenant = Client.objects.filter(phone=query).exclude(schema_name='public').first()

            if not tenant:
                tenant = Client.objects.filter(email__iexact=query).exclude(schema_name='public').first()

            if not tenant:
                tenant = Client.objects.filter(schema_name=query).exclude(schema_name='public').first()

            if not tenant:
                tenant = Client.objects.filter(name__icontains=query).exclude(schema_name='public').first()

            if not tenant:
                context['error'] = _t('لا يوجد حساب مرتبط بهذا الرقم أو البريد. تأكد من البيانات أو أنشئ حساباً جديداً.')
                return render(request, 'clients/account_recovery.html', context)

            # 🛡️ Resend cooldown: لو فيه OTP فعّال للـ tenant خلال آخر 60ث،
            # ما نـ regenerate-ش (يمنع flood للإيميل + خداع OTP enumeration).
            cache_key = f"recovery_otp_{tenant.schema_name}"
            existing_otp = cache.get(cache_key)
            if existing_otp:
                otp_code = existing_otp
            else:
                otp_code = f"{secrets.randbelow(900000) + 100000}"
                cache.set(cache_key, otp_code, timeout=600)
                # reset attempt counter for new OTP
                cache.delete(f"recovery_otp_attempts_{tenant.schema_name}")

            # 🚀 Auto-resolve المستخدم الفعلي (owner أولاً ثم superuser ثم أول
            # نشط) — بدل ما نعرض list of users في صفحة الـ reset (privacy leak).
            matched_user = None
            try:
                with schema_context(tenant.schema_name):
                    matched_user = (
                        User.objects.filter(email__iexact=tenant.email, is_active=True).first()
                        or User.objects.filter(email__iexact=query, is_active=True).first()
                        or User.objects.filter(is_superuser=True, is_active=True).order_by('id').first()
                        or User.objects.filter(is_active=True).order_by('id').first()
                    )
            except Exception:
                matched_user = None
            if matched_user:
                cache.set(
                    f"recovery_target_user_{tenant.schema_name}",
                    matched_user.id, timeout=900,
                )

            recovery_email = tenant.email
            if not recovery_email and matched_user:
                recovery_email = matched_user.email

            email_sent = False
            if recovery_email and getattr(settings, 'EMAIL_HOST', ''):
                try:
                    # 🐛 UTF-8 encoding عشان الـ subject/body عربي يوصل صح عبر SMTP
                    from django.core.mail import EmailMessage
                    msg = EmailMessage(
                        subject='كود استرجاع حسابك | Mouss Tec',
                        body=f'كود التحقق الخاص بك هو: {otp_code}\n\nصالح لمدة 10 دقائق.\n\nMouss Tec',
                        from_email=None,
                        to=[recovery_email],
                    )
                    msg.encoding = 'utf-8'
                    msg.send(fail_silently=True)
                    email_sent = True
                except Exception as e:
                    logger.warning(f"[RECOVERY] Failed to send OTP email: {e}")

            masked_email = ''
            if recovery_email:
                parts = recovery_email.split('@')
                if len(parts) == 2:
                    name = parts[0]
                    masked_name = name[:2] + '***' + (name[-1] if len(name) > 2 else '')
                    masked_email = f"{masked_name}@{parts[1]}"

            context = {
                'step': 'verify',
                'tenant_name': tenant.name,
                'tenant_schema': tenant.schema_name,
                'masked_email': masked_email if email_sent else '',
                'otp_hint': '',
                'email_sent': email_sent,
            }
            return render(request, 'clients/account_recovery.html', context)

        elif step == 'verify':
            schema_name = request.POST.get('tenant_schema', '')
            otp_input = request.POST.get('otp', '').strip()
            cache_key = f"recovery_otp_{schema_name}"
            correct_otp = cache.get(cache_key)

            tenant = Client.objects.filter(schema_name=schema_name).first()
            if not tenant:
                context['error'] = _t('خطأ في البيانات. حاول مرة أخرى.')
                return render(request, 'clients/account_recovery.html', context)

            # 🛡️ Attempt counter — 5 محاولات max لكل OTP، بعدها نـ invalidate.
            attempts_key = f"recovery_otp_attempts_{schema_name}"
            attempts = cache.get(attempts_key, 0)
            if attempts >= 5:
                cache.delete(cache_key)
                cache.delete(attempts_key)
                context = {
                    'step': 'search',
                    'error': _t('🚫 محاولات تحقق كثيرة. اطلب كود جديد.'),
                }
                return render(request, 'clients/account_recovery.html', context)

            if not correct_otp or otp_input != correct_otp:
                cache.set(attempts_key, attempts + 1, timeout=600)
                context = {
                    'step': 'verify',
                    'tenant_name': tenant.name,
                    'tenant_schema': schema_name,
                    'error': _t('كود التحقق خاطئ. متبقي %(n)s محاولات.') % {'n': 4 - attempts},
                }
                return render(request, 'clients/account_recovery.html', context)

            reset_token = secrets.token_urlsafe(32)
            cache.set(f"recovery_reset_{schema_name}", reset_token, timeout=600)
            cache.delete(cache_key)
            cache.delete(attempts_key)

            # 🔒 Privacy: ما نـ expose قائمة المستخدمين. نـ resolve المستخدم
            # المحدّد من خطوة الـ search (auto-pick: owner/superuser/أول نشط).
            target_user_id = cache.get(f"recovery_target_user_{schema_name}")
            target_username = ''
            if target_user_id:
                try:
                    with schema_context(schema_name):
                        u = User.objects.get(pk=target_user_id, is_active=True)
                        target_username = u.get_full_name() or u.username
                except Exception:
                    target_user_id = None

            if not target_user_id:
                context = {
                    'step': 'search',
                    'error': _t('تعذّر تحديد الحساب. ابدأ من جديد.'),
                }
                return render(request, 'clients/account_recovery.html', context)

            context = {
                'step': 'reset',
                'tenant_name': tenant.name,
                'tenant_schema': schema_name,
                'reset_token': reset_token,
                'target_user_id': target_user_id,
                'target_username': target_username,
            }
            return render(request, 'clients/account_recovery.html', context)

        elif step == 'reset':
            schema_name = request.POST.get('tenant_schema', '')
            reset_token = request.POST.get('reset_token', '')
            # 🔒 لا نثق بـ user_id من الفورم — نقرأه من الكاش المرتبط بالـ OTP
            # المعتمد. يمنع المهاجم من إعادة تعيين كلمة سر أي مستخدم بمجرد
            # امتلاك reset_token صالح.
            user_id = cache.get(f"recovery_target_user_{schema_name}")
            new_password = request.POST.get('new_password', '')
            confirm_password = request.POST.get('confirm_password', '')

            correct_token = cache.get(f"recovery_reset_{schema_name}")
            if not correct_token or reset_token != correct_token:
                context['error'] = _t('انتهت صلاحية الجلسة. ابدأ من جديد.')
                return render(request, 'clients/account_recovery.html', context)

            # 🔒 موحّد: نفس validators بتاعت signup + change-password
            from django.contrib.auth.password_validation import validate_password
            from django.core.exceptions import ValidationError as _VE
            try:
                validate_password(new_password)
            except _VE as e:
                tenant = Client.objects.filter(schema_name=schema_name).first()
                context = {
                    'step': 'reset',
                    'tenant_name': tenant.name if tenant else '',
                    'tenant_schema': schema_name,
                    'reset_token': reset_token,
                    'error': ' • '.join(e.messages),
                }
                return render(request, 'clients/account_recovery.html', context)

            if new_password != confirm_password:
                tenant = Client.objects.filter(schema_name=schema_name).first()
                context = {
                    'step': 'reset',
                    'tenant_name': tenant.name if tenant else '',
                    'tenant_schema': schema_name,
                    'reset_token': reset_token,
                    'error': _t('كلمة السر وتأكيدها غير متطابقتين.'),
                }
                return render(request, 'clients/account_recovery.html', context)

            if not user_id:
                context['error'] = _t('انتهت صلاحية الجلسة. ابدأ من جديد.')
                return render(request, 'clients/account_recovery.html', context)

            try:
                with schema_context(schema_name):
                    user = User.objects.get(id=user_id)
                    user.set_password(new_password)
                    user.save()
                    # 🔒 إبطال كل sessions القديمة للمستخدم بعد إعادة التعيين.
                    try:
                        from django.contrib.sessions.models import Session
                        from django.utils import timezone
                        now = timezone.now()
                        for s in Session.objects.filter(expire_date__gt=now):
                            data = s.get_decoded()
                            if str(data.get('_auth_user_id', '')) == str(user.id):
                                s.delete()
                    except Exception as sess_err:
                        logger.warning(f"[RECOVERY] session purge skipped: {sess_err}")

                cache.delete(f"recovery_reset_{schema_name}")
                cache.delete(f"recovery_target_user_{schema_name}")
                # invalidate the email→tenant memoize for safety
                if user.email:
                    cache.delete(f"login_lookup:{user.email.lower()}")

                tenant = Client.objects.filter(schema_name=schema_name).first()
                safe_slug = schema_name.replace('_', '-')
                request_host = request.get_host()
                host_parts = request_host.split('.')
                base_host = '.'.join(host_parts[-2:]) if len(host_parts) > 2 else request_host
                login_url = f"{request.scheme}://{safe_slug}.{base_host}/{ADMIN_URL}/login/"

                context = {
                    'step': 'success',
                    'tenant_name': tenant.name if tenant else '',
                    'login_url': login_url,
                    'username': user.username,
                }
                return render(request, 'clients/account_recovery.html', context)

            except User.DoesNotExist:
                context['error'] = _t('المستخدم غير موجود.')
            except Exception as e:
                logger.error(f"[RECOVERY] Password reset failed: {e}")
                context['error'] = _t('حدث خطأ. حاول مرة أخرى.')

    return render(request, 'clients/account_recovery.html', context)

# =====================================================================
# 🔐 تغيير كلمة السر للمستخدم المسجل دخوله (Logged-in Password Change)
# =====================================================================
@login_required
def change_password(request):
    """
    تغيير كلمة سر المستخدم نفسه. يتطلب كلمة السر القديمة (Re-auth) لمنع
    الاستيلاء على حساب لو فضل المستخدم سايب جهازه مفتوح. بعد التغيير:
      • update_session_auth_hash يحافظ على جلسة المستخدم الحالي.
      • نـ purge كل sessions تانية للمستخدم (logout other devices).
    """
    from django.contrib.auth import update_session_auth_hash
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    ctx = {}
    if request.method == 'POST':
        old_pw = request.POST.get('old_password', '')
        new_pw = request.POST.get('new_password', '')
        confirm = request.POST.get('confirm_password', '')

        # 🛡️ Throttle: 5 محاولات / 15 دقيقة (يمنع تخمين كلمة السر القديمة)
        ip = _client_ip(request)
        blocked, _ = _throttle(f"chpw:{request.user.id}:{ip}", limit=5, window=900)
        if blocked:
            ctx['error'] = '🚫 محاولات كثيرة. حاول بعد 15 دقيقة.'
            return render(request, 'clients/change_password.html', ctx)

        if not request.user.check_password(old_pw):
            ctx['error'] = 'كلمة السر الحالية غير صحيحة.'
            return render(request, 'clients/change_password.html', ctx)

        if new_pw != confirm:
            ctx['error'] = 'كلمة السر الجديدة وتأكيدها غير متطابقتين.'
            return render(request, 'clients/change_password.html', ctx)

        if old_pw and new_pw == old_pw:
            ctx['error'] = 'كلمة السر الجديدة لازم تختلف عن القديمة.'
            return render(request, 'clients/change_password.html', ctx)

        try:
            validate_password(new_pw, user=request.user)
        except ValidationError as e:
            ctx['error'] = ' • '.join(e.messages)
            return render(request, 'clients/change_password.html', ctx)

        request.user.set_password(new_pw)
        request.user.save()
        update_session_auth_hash(request, request.user)

        # 🔒 Logout other sessions
        try:
            from django.contrib.sessions.models import Session
            from django.utils import timezone
            current_key = request.session.session_key
            now = timezone.now()
            for s in Session.objects.filter(expire_date__gt=now):
                if s.session_key == current_key:
                    continue
                data = s.get_decoded()
                if str(data.get('_auth_user_id', '')) == str(request.user.id):
                    s.delete()
        except Exception as sess_err:
            logger.warning(f"[CHPW] session purge skipped: {sess_err}")

        if request.user.email:
            cache.delete(f"login_lookup:{request.user.email.lower()}")

        ctx['success'] = '✅ تم تغيير كلمة السر بنجاح. باقي الأجهزة اتعملها logout.'

    return render(request, 'clients/change_password.html', ctx)

# =====================================================================
# ✉️ تأكيد الإيميل بعد التسجيل (Email Verification Gate)
# =====================================================================
def verify_email(request):
    """
    GET /account/verify-email/?token=...
    يفعّل الـ tenant بعد ما العميل يضغط الرابط في إيميله.
    """
    from django.core import signing
    token = request.GET.get('token', '').strip()
    if not token:
        return render(request, 'clients/verify_email_result.html', {
            'ok': False, 'message': _t('الرابط غير صالح.'),
        })

    try:
        from clients.services import email_verification as ev
        data = signing.loads(token, salt=ev.SALT, max_age=ev.MAX_AGE)
    except signing.SignatureExpired:
        return render(request, 'clients/verify_email_result.html', {
            'ok': False, 'message': _t('انتهت صلاحية الرابط. اطلب رابطاً جديداً.'),
            'expired': True, 'email': '',
        })
    except signing.BadSignature:
        return render(request, 'clients/verify_email_result.html', {
            'ok': False, 'message': _t('الرابط غير صحيح أو تم العبث به.'),
        })

    schema_name = data.get('schema_name')
    tenant = Client.objects.filter(schema_name=schema_name).first()
    if not tenant:
        return render(request, 'clients/verify_email_result.html', {
            'ok': False, 'message': _t('الحساب غير موجود.'),
        })

    # django-tenants بيرفض تعديل شركة من سكيمة شركة تانية (لو الرابط اتفتح
    # على subdomain شركة) — التعديل من السكيمة العامة (جوه mark_verified).
    ev.mark_verified(tenant)

    # 🚪 Auto-login token (نفس آلية signup الأصلية)
    from django.core import signing as _s
    import time
    auto_token = _s.dumps({
        'schema_name': schema_name,
        'user_id': data.get('user_id'),
        'created': int(time.time()),
    }, salt='tenant-auto-login-token')

    base_domain = os.getenv('BASE_DOMAIN', 'mousstec.com')
    url_safe = schema_name.replace('_', '-')
    # 🐛 [FIX]: كان https ثابت ومن غير البورت ⇒ في التطوير (:8000) الدخول بيقع.
    _proto = 'https' if request.is_secure() else request.scheme
    target_url = f"{_proto}://{_with_request_port(f'{url_safe}.{base_domain}', request)}/auto-login/?token={auto_token}"

    return render(request, 'clients/verify_email_result.html', {
        'ok': True,
        'tenant_name': tenant.name,
        'target_url': target_url,
    })


def resend_verification(request):
    """POST /account/verify-email/resend/  body: email"""
    if request.method != 'POST':
        return redirect('/login/')

    email = request.POST.get('email', '').strip().lower()
    if not email:
        return redirect('/login/?msg=verify_missing_email')

    # 🛡️ Throttle: 3 إعادات / ساعة / إيميل
    blocked, _ = _throttle(f"verify_resend:{email}", limit=3, window=3600)
    if blocked:
        return render(request, 'clients/verify_email_result.html', {
            'ok': False, 'message': _t('🚫 طلبات كثيرة. حاول بعد ساعة.'),
        })

    # 🐛 [FIX]: بعد مهلة الـ ٤٨ ساعة الشركة فعّالة بس مأكّدتش — لازم تقدر تطلب الرابط برضه
    tenant = (Client.objects.filter(email__iexact=email)
              .filter(models.Q(is_active=False) | models.Q(email_verify_deadline__isnull=False))
              .first())
    if not tenant:
        # Don't leak whether the email is registered — generic OK
        return render(request, 'clients/verify_email_result.html', {
            'ok': True, 'message': _t('لو الإيميل مسجل، هتلاقي الرابط في صندوق الوارد.'),
            'tenant_name': '', 'target_url': '',
        })

    admin_user = None
    try:
        with schema_context(tenant.schema_name):
            admin_user = User.objects.filter(email__iexact=email, is_superuser=True).first()
    except Exception:
        pass
    if not admin_user:
        return redirect('/login/?msg=verify_user_missing')

    from clients.services import email_verification as ev
    url = ev.verify_url(request, ev.make_token(tenant.schema_name, admin_user.id, email))
    ev.send_verification_email(email, company=tenant.name, url=url, resend=True)

    return render(request, 'clients/verify_email_result.html', {
        'ok': True, 'tenant_name': tenant.name,
        'message': _t('تم إرسال رابط جديد. تحقق من بريدك.'),
        'target_url': '',
    })


def employee_set_password(request):
    """
    GET/POST /account/set-password/?token=...
    رابط الدعوة اللي بيوصل للموظف الجديد على إيميله. الموظف بيحطّ كلمة مروره
    بنفسه ويتفعّل حسابه، وبعدها يدخل عادي من /login/ بإيميله.
    التوكن موقّع (signing) وبيحمل schema_name + user_id، فبنبدّل لسكيمة
    الشركة الصح ونضبط كلمة السر جوّاها.
    """
    from django.core import signing
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    token = (request.GET.get('token') or request.POST.get('token') or '').strip()
    if not token:
        return render(request, 'clients/set_password.html', {'invalid': True,
            'message': _t('الرابط غير صالح.')})

    try:
        data = signing.loads(token, salt='employee-set-password', max_age=60 * 60 * 24 * 7)
    except signing.SignatureExpired:
        return render(request, 'clients/set_password.html', {'invalid': True,
            'message': _t('انتهت صلاحية رابط الدعوة (7 أيام). اطلب من المدير دعوة جديدة.')})
    except signing.BadSignature:
        return render(request, 'clients/set_password.html', {'invalid': True,
            'message': _t('الرابط غير صحيح أو تم العبث به.')})

    schema_name = data.get('schema_name')
    user_id = data.get('user_id')
    tenant = Client.objects.filter(schema_name=schema_name).first()
    if not tenant:
        return render(request, 'clients/set_password.html', {'invalid': True,
            'message': _t('الحساب غير موجود.')})

    ctx = {'token': token}
    if request.method == 'POST':
        new_pw = request.POST.get('new_password', '')
        confirm = request.POST.get('confirm_password', '')

        ip = _client_ip(request)
        blocked, _ = _throttle(f"setpw:{schema_name}:{user_id}:{ip}", limit=8, window=900)
        if blocked:
            ctx['error'] = '🚫 محاولات كثيرة. حاول بعد 15 دقيقة.'
            return render(request, 'clients/set_password.html', ctx)

        if new_pw != confirm:
            ctx['error'] = 'كلمة السر وتأكيدها غير متطابقتين.'
            return render(request, 'clients/set_password.html', ctx)

        with schema_context(schema_name):
            try:
                u = User.objects.get(pk=user_id)
            except User.DoesNotExist:
                return render(request, 'clients/set_password.html', {'invalid': True,
                    'message': _t('الحساب غير موجود.')})
            try:
                validate_password(new_pw, user=u)
            except ValidationError as e:
                ctx['error'] = ' • '.join(e.messages)
                return render(request, 'clients/set_password.html', ctx)
            u.set_password(new_pw)
            u.is_active = True
            u.save()

        return render(request, 'clients/set_password.html', {
            'done': True,
            'email': data.get('email') or '',
            'login_url': f"{request.scheme}://{request.get_host()}/login/",
        })

    return render(request, 'clients/set_password.html', ctx)
