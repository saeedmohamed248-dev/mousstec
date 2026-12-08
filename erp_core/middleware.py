"""
Mouss Tec — Middleware Layer
============================
IndustryPortalMiddleware: يوجه بوابات القطاعات (auto.*/print.*) قبل django-tenants.
IndustryRoutingMiddleware: يمنع الوصول العابر للقطاعات (automotive ↔ printing).
AuditIPMiddleware: يحفظ IP والمستخدم في thread-local لاستخدامها في Audit Trail signals.
CSRFCookieCleanupMiddleware: ينظف كوكيز CSRF القديمة بعد تغيير اسم الكوكي.
"""
import logging
import os
import re
import threading
from django.conf import settings
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import connection
from django.http import HttpResponse, HttpResponseNotFound
from django.shortcuts import redirect

_audit_thread_local = threading.local()

_session_logger = logging.getLogger('mouss_tec_core')

_BASE_DOMAIN = os.getenv('BASE_DOMAIN', 'mousstec.com')


class CaddyTLSCheckMiddleware:
    """🔒 يرد على فحص شهادات Caddy (on-demand TLS) في أول السلسلة خالص.

    لازم يكون **أول** middleware — قبل عزل الـ tenant وقبل أي SSL redirect —
    لأن Caddy بينده HTTP داخلياً بـ Host='web' اللي مش بيتلاقى tenant، فكان
    بيتعمله 302 redirect → Caddy يرفض إصدار الشهادة → ERR_SSL_PROTOCOL_ERROR.
    هنا بنرد 200 للدومينات المسجّلة (فرع حقيقي أو الدومين الأساسي) و404 لغيرها.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == '/internal/tls-check/':
            domain = (request.GET.get('domain') or '').strip().lower().rstrip('.')
            if not domain:
                return HttpResponseNotFound('no domain')
            base = (_BASE_DOMAIN or '').lower()
            # الدومين الأساسي و www + دومينات المناطق (مصر/الإمارات) مسموحين دائماً.
            # region hosts (REGION_AE_HOSTS) هي نسخ المنصة حسب الدولة — ملكنا، ويجب
            # أن تحصل على شهادة HTTPS تلقائياً حتى لو لم تكن فرعاً في جدول Domain.
            region_hosts = {
                str(h).strip().lower()
                for h in getattr(settings, 'REGION_AE_HOSTS', []) or []
                if str(h).strip()
            }
            if base and (domain == base or domain == f'www.{base}' or domain in region_hosts):
                return HttpResponse('ok')
            try:
                from django_tenants.utils import schema_context
                from clients.models import Domain
                with schema_context('public'):
                    if Domain.objects.filter(domain=domain).exists():
                        return HttpResponse('ok')
            except Exception:
                pass
            return HttpResponseNotFound('unknown host')
        return self.get_response(request)

_PORTAL_MAP = {
    f'auto.{_BASE_DOMAIN}': 'automotive',
    f'print.{_BASE_DOMAIN}': 'printing',
}
# 🎓 صفحات «تعليم السيستم» — بتتفتح من صفحة هبوط القطاع
_LEARN_PATHS = ('/automotive/learn/', '/printing/learn/')


class IndustryPortalMiddleware:
    """
    يعترض بوابات القطاعات (auto.mousstec.com / print.mousstec.com) قبل django-tenants.
    هذه ليست مستأجرين حقيقيين — بل بوابات توجه لصفحات هبوط مخصصة لكل قطاع.
    يجب أن يكون قبل TenantMainMiddleware في MIDDLEWARE.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(':')[0].lower()
        industry = _PORTAL_MAP.get(host)
        if not industry:
            return self.get_response(request)

        path = request.path_info

        # السماح بمرور الملفات الثابتة بدون تدخل
        if path.startswith('/static/') or path.startswith('/media/'):
            return self.get_response(request)

        # 🆕 الـ middleware ده مخصّص لتوجيه الـ landing pages للـ portal
        # subdomains (auto./print.) — مش supposed يـ intercept الـ admin أو
        # الـ tenant API calls.
        # ─────────────────────────────────────────────────────────────────
        # قبل الـ fix ده كان أي مسار غير معروف بيـ redirect لـ `/` (سطر 75)،
        # واللي خلّى الـ fetch من dashboard على subdomain portal يرجع redirected
        # response → الـ JS يـ throw "Error: HTTP 200" والـ AI Studio modal
        # ميـ openش (Phase N.6 smoke-test bug).
        protocol = 'https' if request.is_secure() else 'http'
        base = f'{protocol}://{_BASE_DOMAIN}'

        # 🐛 [FIX]: زرار «تعليم السيستم» في صفحة القطاع بيروح لـ /automotive/learn/ أو
        #    /printing/learn/ — على auto. كان بيترجع للصفحة الرئيسية («أي مسار آخر» تحت)،
        #    وعلى print. كان بيعدّي لـ /printing/ (APIs المطبعة) على دومين مش شركة.
        #    صفحات الدروس عامة وعايشة على الدومين الرئيسي زي الأسعار والمميزات.
        if path in _LEARN_PATHS:
            return redirect(f'{base}{path}')

        _admin_url = getattr(settings, 'ADMIN_URL', _ADMIN_URL)
        if (
            path.startswith(f'/{_admin_url}/')   # Django admin (per-tenant)
            or path.startswith('/superadmin/')   # Super admin
            or path.startswith('/printing/')     # Printing tenant APIs (incl. /printing/ai/)
            or path.startswith('/system/')       # Automotive tenant APIs
            or path.startswith('/api/')          # REST APIs
            or path.startswith('/marketplace/')  # Customer marketplace
        ):
            return self.get_response(request)

        # الصفحة الرئيسية → صفحة هبوط القطاع المخصصة
        if path == '/' or path == '':
            from django.shortcuts import render as _render
            template = 'clients/auto_landing.html' if industry == 'automotive' else 'clients/print_landing.html'
            return _render(request, template, {
                'industry': industry,
                'base_domain': _BASE_DOMAIN,
                'signup_url': f'{base}/connect/signup/?industry={industry}',
                'pricing_url': f'{base}/pricing/',
                'login_url': f'{base}/login/',
            })

        # صفحات التسجيل والأسعار → إعادة توجيه للدومين الرئيسي مع حفظ القطاع
        if path.startswith('/connect/signup'):
            qs = request.META.get('QUERY_STRING', '')
            if 'industry=' not in qs:
                sep = '&' if qs else ''
                return redirect(f'{base}{path}?{qs}{sep}industry={industry}')
            return redirect(f'{base}{path}?{qs}')

        if path in ('/pricing/', '/features/', '/login/'):
            return redirect(f'{base}{path}')

        # أي مسار آخر → صفحة الهبوط
        return redirect(f'/')

_ADMIN_URL = os.getenv('ADMIN_URL', 'secure-portal')

_AUTOMOTIVE_BLOCKED = re.compile(
    r'^/' + re.escape(_ADMIN_URL) + r'/printing/'
)

_PRINTING_BLOCKED = re.compile(
    r'^(/system/(?!health/)'
    r'|/' + re.escape(_ADMIN_URL) + r'/inventory/'
    r'|/' + re.escape(_ADMIN_URL) + r'/smart_diagnostics/'
    r'|/' + re.escape(_ADMIN_URL) + r'/diagnostics_catalog/'
    r'|/api/v1/b2b/'
    r'|/api/diagnostics/'
    r')'
)

_INDUSTRY_EXEMPT = re.compile(
    r'^/(static|media|api/webhooks|login|account|auth|connect|pricing|features|superadmin|sw\.js|manifest\.json|offline|i18n)(/|$)'
)


def _industry_404(request):
    """🐛 [FIX]: الرسالة كانت عربي بس حتى والمستخدم مختار الإنجليزي.
    الميدلوير ده قبل LocaleMiddleware، فاللغة بتتقري من الطلب (الكوكي) هنا."""
    from django.utils import translation
    with translation.override(translation.get_language_from_request(request)):
        title, body = translation.gettext("الصفحة غير موجودة"), translation.gettext("هذا القسم غير متوفر لحسابك.")
    return HttpResponseNotFound(f'<h1>404 — {title}</h1><p>{body}</p>')


class IndustryRoutingMiddleware:
    """
    يمنع الوصول العابر للقطاعات:
    - مستأجر سيارات → لا يمكنه الوصول لنماذج الطباعة في الأدمن
    - مستأجر طباعة → لا يمكنه الوصول لمسارات /system/* (الورشة)
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if connection.schema_name == 'public':
            return self.get_response(request)

        tenant = getattr(request, 'tenant', None)
        if not tenant:
            return self.get_response(request)

        path = request.path_info
        if _INDUSTRY_EXEMPT.match(path):
            return self.get_response(request)

        industry = getattr(tenant, 'industry', 'automotive')

        if industry == 'automotive' and _AUTOMOTIVE_BLOCKED.match(path):
            return _industry_404(request)

        if industry == 'printing' and _PRINTING_BLOCKED.match(path):
            return _industry_404(request)

        return self.get_response(request)


class ResilientSessionMiddleware(SessionMiddleware):
    """🛡️ بديل SessionMiddleware — صفّ جلسة مفقود ما يرميش المستخدم على 400.

    المشكلة اللي بيحلّها: الجلسات مخزّنة `cached_db` (Redis + Postgres).
    الـ **قراءة** بتيجي من Redis، والـ **كتابة** بتروح للداتابيز بـ UPDATE.
    لو صفّ الجلسة اتفقد من الداتابيز (جدول `django_session` اتعمل في schema
    الفرع بعد ما الصف اتكتب في `public`، أو صيانة مسحت الصف)، بيحصل الآتي:

      • أي صفحة **قراءة** تفتح عادي — الجلسة موجودة في Redis.
      • أي طلب **بيكتب** في الجلسة (تبديل الفرع، رسالة، فلتر محفوظ...)
        الـ UPDATE بيرجع صفر صفوف → Django يرمي `SessionInterrupted`
        (وهي `SuspiciousOperation`) → صفحة "Bad Request (400)" خام في وش
        المستخدم، من غير أي طريقة يخرج بيها غير إنه يعمل logout.

    الحل هنا: لما الحفظ يفشل كده، بننشئ صفّ جلسة جديد بنفس البيانات
    (`create()` بيحافظ على محتوى الجلسة وبيولّد مفتاح جديد) وبنعيد الحفظ.
    المستخدم بيفضل داخل، والكوكي بتتحدّث لوحدها، ومفيش صفحة خطأ.

    ⚖️ المقايضة: لو المستخدم عمل logout في تبويب تاني في نفس اللحظة بالظبط،
    الطلب ده ممكن يرجّع الجلسة. النافذة دي أجزاء من الثانية وبتخص جلسة
    المستخدم نفسه فقط — مقابل إن الموقع ما يقفش في وشه.
    """

    def process_response(self, request, response):
        try:
            return super().process_response(request, response)
        except SessionInterrupted:
            pass  # نحاول الإنقاذ تحت بدل ما نسيبها تطلع 400

        try:
            session = request.session
            had_user = bool(session.get('_auth_user_id'))
            session.create()  # مفتاح جديد + نفس بيانات الجلسة
        except Exception:  # noqa: BLE001 — الإنقاذ نفسه ميكسرش الرد
            _session_logger.exception(
                "session recovery failed for path=%s", request.path)
            return response

        _session_logger.warning(
            "🔁 session row was missing — recreated it (path=%s, authenticated=%s)",
            request.path, had_user)
        try:
            return super().process_response(request, response)
        except SessionInterrupted:
            _session_logger.error(
                "session still un-saveable after recovery (path=%s)", request.path)
            return response


class CSRFCookieCleanupMiddleware:
    """
    🛡️ ينظف كوكي csrftoken القديم بعد الانتقال إلى mt_csrf.
    يعمل مرة واحدة لكل متصفح ثم يتوقف (لا overhead مستمر).
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # 🐛 [FIX]: نسختين من mt_csrf (واحدة مشتركة قديمة على `.BASE_DOMAIN` + واحدة للدومين نفسه)
        #    ⇒ المتصفح بيبعتهم الاتنين، والتوكن اللي في الفورم/الـ JS ممكن يبقى من النسخة الغلط
        #    فأي فورم (أولهم /login/) بيرجّع 403 مهما العميل يعيد. بنمسح النسخة المشتركة.
        #    ⚠️ هيدر Set-Cookie خام مش response.delete_cookie: جانجو بيشيل كوكي واحد لكل اسم، و
        #    CsrfViewMiddleware بتكتب mt_csrf الجديد في نفس الرد (صفحة الدخول دايماً) فكانت بتلغي المسح.
        raw = request.META.get('HTTP_COOKIE', '')
        name = settings.CSRF_COOKIE_NAME
        base = getattr(settings, 'BASE_DOMAIN', '')
        if (raw.count(f'{name}=') > 1 and base and base not in ('localhost', '127.0.0.1')
                and 'Set-Cookie' not in response.headers):
            response.headers['Set-Cookie'] = (
                f'{name}=""; Domain=.{base}; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/')
        # إذا المتصفح لا يزال يرسل الكوكي القديم، احذفه
        if 'csrftoken' in request.COOKIES:
            response.delete_cookie('csrftoken', path='/', domain=None)
            # أيضاً احذف نسخة الدومين الجذر إن وُجدت
            csrf_domain = getattr(settings, 'CSRF_COOKIE_DOMAIN', None)
            if csrf_domain:
                response.delete_cookie('csrftoken', path='/', domain=csrf_domain)
        return response


class PWAInjectorMiddleware:
    """
    🔌 يحقن manifest + PWA bootstrap في <head> أي HTML response.
    المشروع مفيهوش base.html مشترك — صفحات كتير مش بتعمل include للـ
    pwa-init.js، فالـ Service Worker مش بيتسجّل والـ install prompt مش
    بيظهر، وأي صفحة مش متخزّنة offline.

    Idempotent: مش بيحقن لو الـ tag موجود فعلاً.
    Skips: غير HTML, status != 200, الصفحات المخصّصة للـ admin/honeypot.
    """
    SCRIPT_TAG = b'<script src="/static/js/pwa-init.js?v=2" defer data-pwa-injector="1"></script>'
    MANIFEST_TAG = b'<link rel="manifest" href="/manifest.json">'
    THEME_TAG = b'<meta name="theme-color" content="#7c3aed">'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # إستثناءات مبكرة — مش HTML / مش 200 / مفيش body
        if response.status_code != 200:
            return response
        ctype = response.get('Content-Type', '')
        if 'text/html' not in ctype:
            return response
        if not hasattr(response, 'content') or not response.content:
            return response

        # تجاهل honeypot + APIs
        path = request.path_info
        if path.startswith('/api/') or path.startswith('/wp-') or 'honeypot' in path:
            return response

        try:
            body = response.content
            # Idempotency: pwa-init.js موجود فعلاً
            if b'pwa-init.js' in body:
                return response
            if b'</head>' not in body:
                return response

            injection = self.MANIFEST_TAG + self.THEME_TAG + self.SCRIPT_TAG
            new_body = body.replace(b'</head>', injection + b'</head>', 1)
            response.content = new_body
            if response.has_header('Content-Length'):
                response['Content-Length'] = str(len(new_body))
        except Exception:
            # ميكسرش الصفحة لو حصل أي مشكلة في الـ injection
            pass

        return response


class ActiveBranchMiddleware:
    """🏢 يحدّد الفرع النشط للموظف متعدد الفروع من الـ session.

    الموظف اللي مُسند لأكثر من فرع (branch_access) يقدر يتنقّل بينها من مبدّل
    الفروع. الميدلوير ده بيقرأ الاختيار من الـ session، يتأكد إنه من ضمن
    الفروع المسموح بها، وبيثبّته على request.user عشان _get_branch_for_user
    تستخدمه في فلترة كل الصفحات. الأدمن/superuser بيشوفوا كل الفروع فمفيش تثبيت.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            self._resolve(request)
        except Exception:
            pass  # لا يوقف أي request أبداً
        return self.get_response(request)

    def _resolve(self, request):
        if getattr(connection, 'schema_name', 'public') == 'public':
            return
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return
        try:
            prof = user.employee_profile
        except Exception:
            prof = None

        from inventory.models import Branch

        # 🔗 deep-link: ?set_branch=<id> يثبّت الفرع النشط (أو 0/all يرجّع للكل).
        # بيخلي تقدر تدخل فرع معيّن بلينك واحد. بيتحقّق من الصلاحية تحت.
        qb = request.GET.get('set_branch')

        # 👑 الأدمن/superuser: يقدر يركّز على فرع واحد (اختياري) أو يشوف الكل.
        # مفيش فرض فرع افتراضي — لو مفيش اختيار في الـ session يبقى "كل الفروع".
        is_admin = user.is_superuser or (prof is not None and prof.is_admin_like)
        if is_admin:
            user._is_branch_admin = True
            if qb is not None:
                if qb.isdigit() and int(qb) > 0 and Branch.objects.filter(pk=int(qb)).exists():
                    request.session['active_branch_id'] = int(qb)
                else:  # 0 / all / فارغ → رجوع لكل الفروع
                    request.session.pop('active_branch_id', None)
            active = request.session.get('active_branch_id')
            if active and Branch.objects.filter(pk=active).exists():
                user._active_branch_id = active
            return

        if prof is None:
            return
        allowed = prof.allowed_branch_ids()  # None = كل الفروع
        user._allowed_branch_ids = allowed
        if allowed is None or not allowed:
            return
        # deep-link للموظف متعدد الفروع — لازم الفرع يكون ضمن المسموح
        if qb is not None and qb.isdigit() and int(qb) in allowed:
            request.session['active_branch_id'] = int(qb)
        active = request.session.get('active_branch_id')
        if active not in allowed:
            active = sorted(allowed)[0]
            request.session['active_branch_id'] = active
        user._active_branch_id = active


class ReadOnlyRoleMiddleware:
    """🔒 دور «مراجع / عرض فقط» (viewer) مايقدرش يعدّل أي بيانات.

    🐛 [FIX]: الدور ده كان اسمه «عرض فقط» بس مكانش متطبّق في أي حتة — المراجع
    كان يقدر يبيع من نقطة البيع ويعمل أوامر شغل ويصرف مصروفات ويعدّل أصناف.
    أي طلب كتابة (POST/PUT/PATCH/DELETE) من المراجع بيترفض، ماعدا خدمات
    الموظف الشخصية (خروج، اللغة، كلمة السر، الحضور/الإجازة/السلفة، أسئلة
    المستشار) اللي مابتغيّرش بيانات الشركة.
    """
    SAFE_METHODS = ('GET', 'HEAD', 'OPTIONS', 'TRACE')
    ALLOWED_PREFIXES = (
        '/logout/', '/system/logout/', '/i18n/', '/account/', '/auth/', '/login/',
        '/system/api/attendance/checkin/', '/hr/api/clock-in/', '/hr/api/clock-out/',
        '/hr/api/face/register/', '/hr/api/advance/request/', '/hr/api/leave/request/',
        '/advisor/api/', '/system/reports/advisor/ask/', '/chat/', '/support/submit/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in self.SAFE_METHODS and self._is_viewer(request) \
                and not request.path.startswith(self.ALLOWED_PREFIXES):
            return self._deny(request)
        return self.get_response(request)

    @staticmethod
    def _is_viewer(request):
        if getattr(connection, 'schema_name', 'public') == 'public':
            return False
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or user.is_superuser:
            return False
        try:
            return user.employee_profile.role == 'viewer'
        except Exception:
            return False

    @staticmethod
    def _deny(request):
        from django.http import JsonResponse
        msg = "🔒 حسابك «مراجع / عرض فقط» — مش مسموح بأي تعديل. تواصل مع المدير."
        wants_json = (request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                      or 'application/json' in request.headers.get('Accept', '')
                      or 'application/json' in (request.content_type or '')
                      or '/api/' in request.path)
        if wants_json:
            return JsonResponse({'error': msg}, status=403, json_dumps_params={'ensure_ascii': False})
        from django.shortcuts import render
        return render(request, 'inventory/forbidden.html',
                      {'allowed_roles': [], 'current_role': 'viewer', 'message': msg}, status=403)


class AttendanceReminderMiddleware:
    """
    👋 يحقن زرار عائم "سجّل حضورك" أسفل كل صفحة للموظفين اللي:
    - عندهم Employee record نشط
    - الـ HRSettings مفعّلة بصمة وجه أو GPS
    - مسجّلوش clock_in لليوم لسه

    الزرار بيوديهم على /hr/attendance/ مباشرة. Cached per (user, day)
    لمدة 5 دقايق عشان مفيش 3 queries على كل request.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            self._inject_if_needed(request, response)
        except Exception:
            pass
        return response

    def _inject_if_needed(self, request, response):
        # شروط مبكرة
        if response.status_code != 200:
            return
        if 'text/html' not in response.get('Content-Type', ''):
            return
        if not hasattr(response, 'content') or not response.content:
            return

        # تخطّي صفحة الحضور نفسها + APIs + public schema
        path = request.path_info
        if path.startswith('/hr/attendance') or path.startswith('/api/'):
            return
        if getattr(connection, 'schema_name', 'public') == 'public':
            return

        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return

        # كاش للموظف لمدة 5 دقايق
        from django.core.cache import cache
        from django.utils import timezone
        today = timezone.localdate()
        cache_key = f"attendance_reminder:{user.id}:{today}"
        cached = cache.get(cache_key)

        if cached == 'no_need':
            return  # متعرّف إنه مش محتاج

        if cached is None:
            try:
                from hr.models import Employee, AttendanceRecord, HRSettings
                emp = Employee.objects.filter(user=user, is_active=True).first()
                if not emp:
                    cache.set(cache_key, 'no_need', timeout=300)
                    return
                hr = HRSettings.get_settings()
                if not (hr.require_face_verification or hr.require_location):
                    cache.set(cache_key, 'no_need', timeout=300)
                    return
                already = AttendanceRecord.objects.filter(
                    employee=emp, date=today, clock_in__isnull=False,
                ).exists()
                if already:
                    cache.set(cache_key, 'no_need', timeout=300)
                    return
                # محتاج check-in
                cache.set(cache_key, {'name': emp.user.get_full_name() or emp.user.username}, timeout=300)
                cached = cache.get(cache_key)
            except Exception:
                return

        if not isinstance(cached, dict):
            return

        # حقن الزرار الـ floating
        button_html = (
            '<a href="/hr/attendance/" data-attendance-reminder="1" '
            'style="position:fixed;bottom:20px;left:20px;z-index:99998;'
            'background:linear-gradient(135deg,#8b5cf6,#ec4899);color:#fff;'
            'padding:12px 20px;border-radius:50px;font-weight:800;font-size:14px;'
            'text-decoration:none;box-shadow:0 8px 24px rgba(139,92,246,.4);'
            'font-family:Cairo,sans-serif;display:flex;align-items:center;gap:8px;'
            'direction:rtl;border:2px solid rgba(255,255,255,.2);">'
            '<span style="font-size:18px;">👋</span>'
            f'<span>سجّل حضورك يا {cached["name"]}</span>'
            '</a>'
        ).encode('utf-8')

        body = response.content
        # idempotency
        if b'data-attendance-reminder' in body:
            return
        if b'</body>' not in body:
            return

        new_body = body.replace(b'</body>', button_html + b'</body>', 1)
        response.content = new_body
        if response.has_header('Content-Length'):
            response['Content-Length'] = str(len(new_body))


class AuditIPMiddleware:
    """
    يخزن IP المستخدم والمستخدم الحالي في thread-local
    حتى تستطيع signals الـ Audit Trail الوصول إليها بدون الحاجة لـ request.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # استخراج IP الحقيقي (يدعم reverse proxy)
        from erp_core.client_ip import client_ip
        ip = client_ip(request) or ''

        _audit_thread_local.ip = ip
        _audit_thread_local.user = request.user if hasattr(request, 'user') and request.user.is_authenticated else None
        # الـ schema اللي المستخدم ده جاي منها (المستخدمين ملك كل شركة لوحدها)
        _audit_thread_local.schema = connection.schema_name

        response = self.get_response(request)

        # تنظيف بعد الطلب
        _audit_thread_local.ip = None
        _audit_thread_local.user = None
        _audit_thread_local.schema = None

        return response


def audit_user_for_current_schema():
    """المستخدم الحالي — بس لو إحنا لسه في نفس الـ schema اللي اتعمل فيها دخوله.

    🐛 [FIX]: المستخدمين (auth_user) ملك كل شركة لوحدها. التسجيل وانت داخل على
    mousstec.com كان بيكتب سجل المراجعة / الـ history جوه الشركة الجديدة برقم
    مستخدم من schema الـ public — مش موجود هناك ⇒ الـ foreign key بيقع وقت الـ
    commit والتسجيل كله بيترجع («SaaS PROVISIONING CRASH: inventory_auditlog …
    fk_auth_user_id»). ولو الرقم صادف موجود كان بيتنسب لمستخدم غلط.
    """
    user = getattr(_audit_thread_local, 'user', None)
    if user is None:
        return None
    if getattr(_audit_thread_local, 'schema', None) != connection.schema_name:
        return None
    return user


def _marketplace_customer_id(request, response):
    """🧭 رقم عميل السوق من كوكي mp_session (أو الكوكي الجديدة لو الطلب ده هو الدخول نفسه).
    متكاش ٥ دقايق عشان مانضربش الداتابيز في كل طلب."""
    token = None
    morsel = response.cookies.get('mp_session') if hasattr(response, 'cookies') else None
    if morsel is not None and morsel.value:
        token = morsel.value
    else:
        token = request.COOKIES.get('mp_session')
    if not token:
        return None
    import uuid
    from django.core.cache import cache
    try:
        token = str(uuid.UUID(str(token)))
    except (ValueError, TypeError):
        return None
    key = f'mp_visit_cust:{token}'
    cached = cache.get(key)
    if cached is not None:
        return cached or None
    from clients.models import MarketplaceCustomer
    cid = (MarketplaceCustomer.objects.filter(session_token=token)
           .values_list('id', flat=True).first())
    cache.set(key, cid or 0, 300)
    return cid


class VisitorTrackingMiddleware:
    """
    تسجيل كل طلب HTTP في VisitorLog — يُستخدم في لوحة السوبر أدمن.
    يتجاهل: الأصول الثابتة، الـ healthcheck، وطلبات البوتات.
    يعمل بشكل غير مُعطِّل (non-blocking) عبر try/except.
    """

    IGNORE_PREFIXES = (
        '/static/', '/media/', '/favicon.', '/sw.js',
        '/system/health/', '/__debug__/', '/jsi18n/',
    )
    IGNORE_EXTENSIONS = ('.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.woff', '.woff2', '.ttf', '.map')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        import time
        start = time.time()

        response = self.get_response(request)

        # --- تتبع الزائر (non-blocking) ---
        try:
            path = request.path
            # تجاهل الأصول الثابتة
            if any(path.startswith(p) for p in self.IGNORE_PREFIXES):
                return response
            if any(path.endswith(ext) for ext in self.IGNORE_EXTENSIONS):
                return response
            # 🐛 [FIX]: سكانر واحد بيجرّب ٢٧٠ مسار (/.env، /.git/HEAD، /phpinfo.php…) في ثواني — كانوا
            #    بيتسجّلوا زيارات للشركة ويطلعوا في «رحلة الشركة» و«آخر صفحة وقف عندها». مش زوار.
            from clients.services.error_insight import SCANNER_PATH
            if SCANNER_PATH.search(path):
                return response

            elapsed_ms = int((time.time() - start) * 1000)

            # استخراج IP
            # 🐛 [FIX]: قيمة X-Forwarded-For مش IP كانت بتوقّع تسجيل الزيارة كلها (عمود inet)
            from erp_core.client_ip import client_ip
            ip = client_ip(request)

            # استخراج نوع الجهاز من User-Agent
            ua = request.META.get('HTTP_USER_AGENT', '')
            device = 'mobile' if any(k in ua.lower() for k in ['mobile', 'android', 'iphone']) else 'desktop'
            if 'bot' in ua.lower() or 'spider' in ua.lower() or 'crawler' in ua.lower():
                return response  # تجاهل البوتات

            schema = getattr(connection, 'schema_name', 'public')
            user = request.user if hasattr(request, 'user') and request.user.is_authenticated else None
            # 🐛 [FIX]: VisitorLog.user بيشاور على auth_user بتاع الـ public، لكن
            #    مستخدمي الشركات عايشين في schema الشركة — نفس الـ id في public
            #    غالباً مش موجود، فكل طلب لمستخدم شركة كان بيفشل بـ IntegrityError
            #    (والسجل مابيتكتبش خالص). الشركة متسجّلة في tenant_schema أصلاً.
            if schema != 'public':
                user = None

            from clients.models import VisitorLog
            from django_tenants.utils import schema_context
            mp_customer_id = _marketplace_customer_id(request, response) if schema == 'public' else None
            # 🛡️ VisitorLog موجود في public schema فقط (clients app في SHARED_APPS).
            # لازم نكتب فيه عبر schema_context عشان طلبات الـ tenants تنجح.
            with schema_context('public'):
                # 📣 علامة الإعلان (fbclid/gclid/utm_source) بتتحفظ مع الصفحة — عشان «جاي منين» في لايف السوق
                src = ''
                if request.GET.get('utm_source'):
                    src = '?utm_source=' + request.GET['utm_source'][:40]
                elif 'fbclid' in request.GET:
                    src = '?fbclid'
                elif 'gclid' in request.GET:
                    src = '?gclid'
                VisitorLog.objects.create(
                    ip_address=ip,
                    path=(path[:500 - len(src)] + src),
                    method=request.method,
                    status_code=response.status_code,
                    user=user,
                    tenant_schema=schema,
                    marketplace_customer_id=mp_customer_id,
                    user_agent=ua[:1000],
                    referer=(request.META.get('HTTP_REFERER', '') or '')[:1000],
                    device_type=device,
                    response_time_ms=elapsed_ms,
                )
        except Exception:
            import logging
            logging.getLogger(__name__).exception("VisitorTracking failed")

        return response


class SecurityHeadersMiddleware:
    """🛡️ هيدرز أمان إضافية (زي الأنظمة العالمية) من غير ما تكسر السكريبتات الحالية.

    * Content-Security-Policy محدودة على اللي مابيكسرش حاجة: مفيش plugins
      (object-src)، مفيش تغيير لـ <base> (حقن روابط)، والموقع مايتعرضش جوه
      مواقع تانية (frame-ancestors — نفس X-Frame-Options الحالي).
    * Permissions-Policy: الكاميرا (بصمة الوش) والموقع (حضور GPS) والمايك
      (الأوامر الصوتية) للموقع نفسه بس — مش لأي iframe أو سكريبت خارجي.
    """
    CSP = "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    PERMISSIONS = 'camera=(self), microphone=(self), geolocation=(self), payment=(self), usb=()'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not response.has_header('Content-Security-Policy'):
            response['Content-Security-Policy'] = self.CSP
        if not response.has_header('Permissions-Policy'):
            response['Permissions-Policy'] = self.PERMISSIONS
        return response


class TenantOnlyOnPublicMiddleware:
    """🧭 صفحة/API خاصة بالشركات اتفتحت على الدومين الرئيسي (public).

    🐛 [FIX]: جداول الشركات (المخزون، الموبايل API، الروبوت، التشخيص…) مش موجودة في
    سكيمة public، فأي صفحة منهم على mousstec.com كانت بتطلّع 500 (ProgrammingError «relation
    does not exist») — مالك المنصة وهو بيتنقّل، أو أي حد بيجرّب الروابط. دلوقتي 404 واضحة
    إن الصفحة من دومين الشركة. على دومين الشركة نفسه الخطأ بيفضل 500 زي ما هو (مشكلة حقيقية).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        from django.db import ProgrammingError
        if not isinstance(exception, ProgrammingError) or 'does not exist' not in str(exception):
            return None
        if getattr(connection, 'schema_name', 'public') != 'public':
            return None
        _session_logger.warning("[PUBLIC] tenant-only path on main domain: %s (%s)",
                       request.path, str(exception).splitlines()[0][:120])
        if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
            from django.http import JsonResponse
            return JsonResponse({'error': 'tenant_only',
                                 'message': 'الخدمة دي متاحة من دومين الشركة.'}, status=404)
        return HttpResponseNotFound(
            '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>من دومين الشركة</title></head>'
            '<body style="font-family:Cairo,Tahoma,sans-serif;background:#0f172a;color:#e2e8f0;display:flex;'
            'align-items:center;justify-content:center;min-height:100vh;margin:0">'
            '<div style="max-width:420px;padding:24px;text-align:center"><div style="font-size:42px">🏢</div>'
            '<p style="font-size:16px;font-weight:700">الصفحة دي من جوه حساب الشركة.</p>'
            '<p style="color:#94a3b8;font-size:13px">ادخل من رابط شركتك (اسم-شركتك.mousstec.com).</p>'
            '<a href="/login/" style="color:#c4b5fd;font-weight:700">ادخل على شركتك</a></div></body></html>')


class PlatformOwnerMFAMiddleware:
    """🔐 التحقق بخطوتين لحسابات المنصة على الدومين الرئيسي.

    أي طلب من مستخدم مفعّل 2FA (clients.PlatformUserMFA) لسه مادخلش كود في الجلسة دي بيتحوّل
    لـ /account/mfa/verify/ — بغضّ النظر عن طريقة الدخول (لوحة الأدمن، السوبر أدمن، …).
    مالك المنصة اللي لسه مافعّلوش بيظهرله تنبيه مرة في الجلسة.
    """
    VERIFY = '/account/mfa/verify/'
    EXEMPT = ('/static/', '/media/', '/favicon.ico', '/sw.js', '/manifest.json', '/account/mfa/')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if (user is not None and user.is_authenticated
                and getattr(connection, 'schema_name', 'public') == 'public'
                and not request.path.startswith(self.EXEMPT) and 'logout' not in request.path):
            from clients.views.mfa_views import PLATFORM_MFA_SESSION_KEY
            if request.session.get(PLATFORM_MFA_SESSION_KEY) != user.pk:
                from clients.models import PlatformUserMFA
                if PlatformUserMFA.objects.filter(user_id=user.pk, is_enabled=True).exists():
                    if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
                        from django.http import JsonResponse
                        return JsonResponse({'error': 'mfa_required', 'verify_url': self.VERIFY}, status=401)
                    from urllib.parse import quote
                    return redirect(f"{self.VERIFY}?next={quote(request.get_full_path())}")
                if user.is_superuser and not request.session.get('_platform_mfa_nudged'):
                    request.session['_platform_mfa_nudged'] = True
                    try:
                        from django.contrib import messages
                        messages.warning(request, '🔐 حساب المنصة محمي بكلمة السر بس — فعّل التحقق بخطوتين من '
                                                  '/account/mfa/ (أبليكيشن Google Authenticator أو مثله).')
                    except Exception:
                        pass
        return self.get_response(request)


class ModuleSwitchMiddleware:
    """🧩 موديول اختياري مقفول من لوحة المالك («الموديولات») ⇒ روابطه بترجع 404 لكل الناس.
    البيانات مابتتمسحش — أول ما يتفتح تاني كل حاجة بترجع زي ما كانت."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from clients.services.modules import is_enabled, module_for_path
        code = module_for_path(request.path)
        if code and not is_enabled(code):
            from django.http import HttpResponseNotFound, JsonResponse
            if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
                return JsonResponse({'error': 'module_off', 'module': code,
                                     'message': 'الميزة دي متوقفة حالياً.'}, status=404)
            return HttpResponseNotFound(
                '<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Mouss Tec</title><body style="font-family:Tahoma,sans-serif;text-align:center;'
                'padding:60px 16px;background:#f4f6f9;color:#131722">'
                '<h1 style="font-size:22px">الميزة دي متوقفة حالياً</h1>'
                '<p>لو محتاجها كلّمنا من زرار «مشكلة؟ كلّمنا».</p>'
                '<p><a href="/" style="color:#1e2a57;font-weight:700">رجوع للرئيسية</a></p></body></html>')
        return self.get_response(request)


class ScreenRecordingMiddleware:
    """🎥 بيحقن سكريبت تسجيل الشاشة (rrweb) في صفحات HTML بتاعة الشركات.

    بس لما: دومين شركة + موظف داخل + الشركة مفعّل لها التسجيل (Client.screen_recording_enabled).
    الدومين الرئيسي وعملاء السوق مابيتسجّلوش. الصفحة تقدر تمنعه بهيدر X-No-Screen-Rec.
    """

    SKIP_PREFIXES = ('/screen-rec/', '/static/', '/media/', '/healthz/')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            if (response.status_code != 200 or getattr(response, 'streaming', False)
                    or 'text/html' not in response.get('Content-Type', '')
                    or response.has_header('X-No-Screen-Rec')
                    or request.path.startswith(self.SKIP_PREFIXES)
                    or request.headers.get('x-requested-with') == 'XMLHttpRequest'):
                return response
            from clients.views.screen_recording_views import recording_enabled_for
            if not recording_enabled_for(request):
                return response
            content = response.content
            idx = content.rfind(b'</body>')
            if idx == -1 or b'rrweb-record' in content:
                return response
            from django.templatetags.static import static
            tag = ('<script src="%s" defer></script><script src="%s" defer></script>'
                   % (static('vendor/rrweb/rrweb-record-1.1.3.min.js'), static('js/screen-rec.js'))).encode()
            response.content = content[:idx] + tag + content[idx:]
            if response.has_header('Content-Length'):
                response['Content-Length'] = str(len(response.content))
        except Exception:
            _session_logger.exception("[SCREEN-REC] inject failed")
        return response


class TenantTimezoneMiddleware:
    """🕰️ كل طلب بتوقيت دولة الشركة (erp_core.localization.activate_tenant_time): محل في دبي بيشوف الساعة
    بتوقيت دبي، و«مبيعات النهارده» بتبدأ من نص الليل عنده — كانت بتوقيت القاهرة لكل الشركات (ساعتين
    متأخرة في الإمارات، واليوم بيتقفل الساعة ٢ الفجر بتاعهم). مصر زي ما هي بالظبط."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.db import connection
        from django.utils import timezone

        from erp_core.localization import activate_tenant_time

        tenant = getattr(request, 'tenant', None) or getattr(connection, 'tenant', None)
        if getattr(tenant, 'schema_name', 'public') != 'public':
            activate_tenant_time(tenant)
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()
