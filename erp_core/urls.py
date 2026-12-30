from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse, HttpResponseForbidden, HttpResponseNotFound, HttpResponseServerError, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.core.cache import cache
from django.views.decorators.cache import cache_page
from django.views.generic import RedirectView
from django.db import connection

from erp_core import private_media
from erp_core.admin_guard import lock_shared_models_to_platform
from django.contrib.sitemaps import views as sitemap_views
from erp_core import seo

# 🔒 جداول المنصة المشتركة مابتظهرش في أدمن الشركات (كانت بتعرض بيانات كل الشركات)
lock_shared_models_to_platform()

import os
import time
import logging

from clients import views as client_views
from clients.views import saas_admin_views as saas_admin_views
from clients.views import platform_finance_views as platform_finance_views
from clients.views import agent_api as agent_api_views
from clients.views import screen_recording_views as screen_rec_views
from clients.views import catalog_views as catalog_views
from clients.views import catalog_order_views as catalog_order_views
from clients.views import ramadan_views as ramadan_views
from clients.views import store3d_admin as store3d_admin
from clients.views import market_seller_views as seller_views
from clients.views import price_board_views
from clients.views.admin_views import market_sellers as market_sellers_admin
from clients.views import meta_feed_views as meta_feed_views
from omnichannel import saas_admin_views as omnichannel_saas_views
from clients.views import support_views as support_views
from clients.views import marketplace_password_reset_views as mp_pw_views
from clients.views import legal_views
from clients.views import chat_views as chat_views
from clients.views import wix_views as wix_views
from django.http import FileResponse
from erp_core.ai import advisor_views as advisor_views
from erp_core.ai import copilot_views as copilot_views
from erp_core.ai import design_views as design_views
from clients import admin_god_mode as _god
from erp_core.ai import diagnostic_views as diagnostic_views
from inventory import views_feedback as _feedback
from erp_core import ops_views

# =====================================================================
# 🏭 فلترة التطبيقات حسب قطاع المستأجر (Industry-Aware Admin)
# سيارات → inventory فقط | طباعة → printing فقط
# =====================================================================
_original_get_app_list = admin.AdminSite.get_app_list

# Apps that live ONLY in TENANT_APPS — their tables don't exist in the public schema.
# Hide them from the admin sidebar when the request is served from public.
_TENANT_ONLY_APPS = {'inventory', 'printing', 'hr', 'import_export', 'smart_diagnostics', 'repair_atlas'}

def _industry_filtered_get_app_list(self, request, app_label=None):
    app_list = _original_get_app_list(self, request, app_label=app_label)
    # 🧩 الموديولات المقفولة من لوحة المالك مابتظهرش في القايمة
    from clients.services.modules import disabled_app_labels
    off = disabled_app_labels()
    if off:
        app_list = [app for app in app_list if app.get('app_label') not in off]
    if connection.schema_name == 'public':
        # 🛡️ Hide tenant-only apps from the public-schema admin (their tables are
        # not present in public and any model query would raise ProgrammingError).
        return [app for app in app_list if app.get('app_label') not in _TENANT_ONLY_APPS]
    tenant = getattr(request, 'tenant', None)
    if not tenant:
        return app_list
    industry = getattr(tenant, 'industry', 'automotive')
    if industry == 'printing':
        # شركات الطباعة: إخفاء كل ما يتعلق بالسيارات/التشخيص + أدوات الـ admin
        # العامة اللي مش بتفيد المستخدم النهائي (Messenger Bot internals، Auth raw).
        hidden_apps = {
            'inventory', 'smart_diagnostics', 'diagnostics_catalog', 'repair_atlas',
            'messenger_bot',  # Conversation logs + System updates internals
            # 🐛 [FIX]: منظومة BMW والروبوت كانوا ظاهرين في قايمة المطبعة — الاتنين
            #    مربوطين بقطع/فواتير/فروع السيارات (inventory) ومالهمش معنى هنا.
            'bmw_ecu', 'robot',
        }
        # موديلات داخل تطبيقات shared لازم تتخفى لأنها automotive-only أو إدارية.
        hidden_models = {
            'diagnosticsaddon', 'obddevice', 'obddevicenonce',
        }
    else:
        hidden_apps = {'printing', 'messenger_bot'}
        hidden_models = set()

    filtered = []
    for app in app_list:
        if app.get('app_label') in hidden_apps:
            continue
        models = [m for m in app.get('models', [])
                  if m.get('object_name', '').lower() not in hidden_models]
        if not models:
            continue
        new_app = dict(app)
        new_app['models'] = models
        filtered.append(new_app)
    return filtered

admin.AdminSite.get_app_list = _industry_filtered_get_app_list


def _staff_home(request):
    """🐛 [FIX]: لينك «الموظفون والصلاحيات» في القايمة كان ثابت على /system/staff/
    (صفحة السيارات) ⇒ 404 لشركات المطابع. بنوجّه كل قطاع لصفحة موظفينه."""
    from django.shortcuts import redirect
    tenant = getattr(request, 'tenant', None)
    if getattr(tenant, 'industry', 'automotive') == 'printing':
        return redirect('printing:staff_list')
    return redirect('/system/staff/')


from erp_core import pwa as pwa_views  # noqa: E402


def _serve_sw(request):
    """Serve Service Worker from root with correct scope and content-type headers."""
    import os as _os
    # Try staticfiles first (production after collectstatic), then source static (dev)
    sw_candidates = [
        settings.BASE_DIR / 'staticfiles' / 'sw.js',
        settings.BASE_DIR / 'static' / 'sw.js',
    ]
    sw_path = None
    for candidate in sw_candidates:
        if _os.path.isfile(candidate):
            sw_path = candidate
            break
    if not sw_path:
        return JsonResponse({'error': 'SW not found'}, status=404)
    response = FileResponse(open(sw_path, 'rb'), content_type='application/javascript; charset=utf-8')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache'
    return response

# تهيئة نظام المراقبة لتسجيل الاختراقات والأنشطة السيبرانية
logger = logging.getLogger('mouss_tec_router')

# مسار لوحة التحكم المشفر المستخرج من البيئة الآمنة
ADMIN_URL = os.getenv('ADMIN_URL', 'secure-portal')

# =====================================================================
# 🧠 1. الموجه السحابي الذكي والتكيفي (Smart Adaptive SaaS Router)
# =====================================================================
def smart_root_router(request):
    """
    توجيه حركة المرور بذكاء بناءً على النطاق والسياق التشغيلي والصناعة.

    سلوك النطاق العام (public): صفحة الهبوط التسويقية.
    سلوك نطاق المستأجر (tenant): تطبيق داخلي بحت — يتم تجاوز صفحة الهبوط
    تماماً وتوجيه الموظف مباشرة إلى لوحة التحكم أو شاشة تسجيل الدخول.
    """
    if not hasattr(request, 'tenant') or request.tenant.schema_name == 'public':
        return client_views.mousstec_landing_page(request)

    # 💬 شركات «الأتمتة فقط» → لوحة تحكم الأتمتة مباشرة (تتجاوز بوابة الـ ERP).
    try:
        from omnichannel.models import TenantChannelConfig
        _omni = TenantChannelConfig.objects.filter(
            tenant=request.tenant, standalone_mode=True,
        ).first()
        if _omni is not None:
            target = '/omnichannel/console/' if _omni.subscription_is_valid else '/omnichannel/'
            if not request.user.is_authenticated:
                return redirect(f'/login/?next={target}')
            return redirect(target)
    except Exception:
        pass  # never let the add-on break the main router

    # المطابع → لوحة الأدمن مباشرة (لا يوجد لها dashboard مستقل)
    industry = getattr(request.tenant, 'industry', 'automotive')
    if industry == 'printing':
        if not request.user.is_authenticated:
            return redirect(f'/login/?next=/{ADMIN_URL}/')
        return redirect(f'/{ADMIN_URL}/')

    # السيارات (وأي صناعة أخرى) → Dashboard مع فرض المصادقة
    if not request.user.is_authenticated:
        return redirect('/login/?next=/system/dashboard/')
    return redirect('/system/dashboard/')

# =====================================================================
# 🛠️ 2. الفحص العميق لصحة النظام وزمن الاستجابة (Enterprise Health Check)
# =====================================================================
def system_health_check(request):
    """
    نظام مراقبة متطور: يختبر الاتصال وزمن الاستجابة للـ DB والـ Redis.
    🚀 ابتكار: مُهيأ لتصدير البيانات لأنظمة مثل Prometheus أو Datadog.
    """
    health_status = 200
    db_status = "operational"
    redis_status = "operational"
    circuit_breaker = "closed (safe)"
    db_latency = 0

    try:
        from django.db import connections
        start_time = time.time()
        connections['default'].cursor()
        db_latency = round((time.time() - start_time) * 1000, 2)
        
        if db_latency > 500: 
            db_status = "degraded (high latency)"
            circuit_breaker = "open (graceful degradation active)"
    except Exception:
        db_status = "critical"
        health_status = 503 

    try:
        cache.set('mouss_ping', 'pong', timeout=1)
        if cache.get('mouss_ping') != 'pong':
            redis_status = "degraded"
    except Exception:
        redis_status = "critical"
        health_status = 503

    # MAS Agents Health (from Orchestrator)
    mas_health = {}
    dlq_size = -1
    open_circuits = []
    try:
        from erp_core.orchestrator import AgentHealthMonitor, AgentRegistry, DeadLetterQueue
        mas_health   = AgentHealthMonitor.get_summary()
        dlq_size     = DeadLetterQueue().size()
        open_circuits = AgentRegistry.list_open_circuits()
    except Exception:
        pass

    if mas_health.get('failed', 0) > 0 or open_circuits:
        health_status = max(health_status, 207)  # Multi-status — some agents degraded

    return JsonResponse({
        "status": "operational" if health_status == 200 else ("degraded" if health_status == 207 else "critical"),
        "version": "4.1.0-MAS-Enterprise",
        "system": "Mouss Tec Enterprise Engine Core",
        "metrics": {
            "db_latency_ms": db_latency,
            "db_status": db_status,
            "redis_status": redis_status,
            "circuit_breaker": circuit_breaker,
        },
        "mas_agents": {
            "total":          mas_health.get("total", 0),
            "alive":          mas_health.get("alive", 0),
            "failed":         mas_health.get("failed", 0),
            "unknown":        mas_health.get("unknown", 0),
            "open_circuits":  open_circuits,
            "dlq_size":       dlq_size,
        }
    }, status=health_status)

# =====================================================================
# 🪤 3. نظام فخ الهاكرز النشط الشامل وحظر الـ IP (AI Cyber Honeypot)
# =====================================================================
def admin_honeypot(request, exception=None):
    """🪤 مسارات بيجرّبها بس بوتات الاختراق (/.env، /wp-login.php…) ⇒ 403 + تسجيل.

    🐛 [FIX]: كان بيقرا الـ IP من X-Forwarded-For من غير تحقق، وبيكتب «حظر ٢٤ ساعة» في الكاش
    مع إن مفيش أي حتة بتقرا المفتاح ده — يعني الحظر ماكانش بيحصل أصلاً والرسالة بتقول غير كده.
    ومقصود إننا مانحظرش بالـ IP: شبكات الموبايل في مصر (CGNAT) بتحط آلاف الناس ورا IP واحد،
    فبوت واحد على نفس الشبكة كان هيقفل الموقع على عملاء حقيقيين يوم كامل.
    """
    from erp_core.client_ip import client_ip
    logger.warning("🪤 [HONEYPOT] %s probed %s", client_ip(request) or '?', request.path[:200])
    return HttpResponseForbidden("<h1>403 Forbidden</h1>")

# =====================================================================
# 🛡️ 4. حراس الأخطاء המخصصة (Custom Branded Error Handlers)
# =====================================================================
def custom_404_handler(request, exception=None):
    """يمنع تسريب بنية الروابط عند حدوث خطأ ويوجه حسب الصناعة.

    ⚠️ مهم: قبل ما نـ redirect للـ landing، نشوف الـ request ده AJAX/Fragment ولا لأ.
    لو AJAX (مثلاً جوه modal بيـ fetch) — نرجع 404 صريح بفراجمنت HTML بسيط،
    عشان مايحطش الـ landing page HTML داخل الـ modal.
    """
    # 1. API JSON endpoints
    if request.path.startswith('/api/'):
        return JsonResponse({"error": "endpoint_not_found", "message": "المسار المطلوب غير متوفر."}, status=404)

    # 2. AJAX / Fragment endpoints + file downloads — يرجع 404 status حقيقي بدل
    #    ما يـ redirect للـ landing (اللي بيخلي الـ user يحس إن الزر اتعطل وودّاه home).
    is_xhr = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    is_fetch_partial = (
        request.path.startswith('/superadmin/')
        or request.path.startswith('/ai/')
        or request.path.startswith('/marketplace/')  # gallery/store URLs ميـ redirectش لـ home
        or '/api/' in request.path
        or '/detail/' in request.path
        or '/download/' in request.path  # أي download endpoint
        or 'application/json' in request.headers.get('Accept', '')
        # file downloads — لو في .pdf/.png/.jpg في الـ URL، الـ user قاصد ملف
        or any(request.path.endswith(ext) for ext in ('.pdf', '.png', '.jpg', '.jpeg', '.csv', '.xlsx'))
    )
    if is_xhr or is_fetch_partial:
        from django.http import HttpResponseNotFound
        return HttpResponseNotFound(
            '<div class="text-center text-red-400 py-8" style="font-family:Cairo,sans-serif;">'
            '<i class="fas fa-exclamation-triangle ml-2"></i> '
            'العنصر المطلوب غير موجود أو تم حذفه.'
            '</div>'
        )

    # 3. Full-page 404 — توجيه حسب tenant/landing
    if hasattr(request, 'tenant') and request.tenant.schema_name != 'public':
        industry = getattr(request.tenant, 'industry', 'automotive')
        if industry == 'printing':
            return redirect(f'/{ADMIN_URL}/')
        return redirect('/system/dashboard/')
    # 🐛 [FIX — SEO]: الدومين الرئيسي كان بيحوّل أي رابط مش موجود للرئيسية (302) ⇒ جوجل بيعتبره
    #    «soft 404» وبيقلّل ثقته في الموقع، والزائر مايعرفش إن اللينك غلط. صفحة 404 حقيقية بروابط مفيدة.
    #    الـ host المجهول (IP مباشر / دومين مش متسجّل — مفيش tenant) بيفضل يتحوّل للرئيسية زي الأول:
    #    فحص الصحة في النشر وCI بيضرب 127.0.0.1 ومستني رد مش 4xx.
    if getattr(request, 'tenant', None) is None:
        return redirect('smart_root')
    from django.shortcuts import render
    return render(request, 'errors/404_public.html', status=404)

def custom_400_handler(request, exception=None):
    """🛡️ بديل صفحة Django الخام "Bad Request (400)".

    Django بيرجّع الصفحة دي لأي `SuspiciousOperation` أو `BadRequest` أو
    `MultiPartParserError` بتطلع من أي طبقة (ميدلوير أو view). الصفحة
    الافتراضية إنجليزي وفاضية تماماً — المستخدم مبيعرفش يعمل إيه، وإحنا
    مبنعرفش السبب. هنا بنسجّل كل سياق الطلب في اللوج (بيوصل لمركز رصد
    الأخطاء في لوحة السوبر أدمن) وبنعرض صفحة عربية فيها زرار رجوع.
    """
    try:
        logger.error(
            "🚨 400 Bad Request — path=%s method=%s host=%s ctype=%s clen=%s "
            "user=%s ref=%s exc=%r",
            request.path, request.method,
            request.META.get('HTTP_HOST', ''),
            request.META.get('CONTENT_TYPE', ''),
            request.META.get('CONTENT_LENGTH', ''),
            getattr(getattr(request, 'user', None), 'id', None),
            request.META.get('HTTP_REFERER', '')[:200],
            exception,
        )
    except Exception:  # noqa: BLE001 — اللوج ميكسرش الرد
        pass

    if request.path.startswith('/api/') or 'application/json' in request.headers.get('Accept', ''):
        return JsonResponse(
            {"error": "bad_request", "message": "الطلب غير صالح. جرّب تحديث الصفحة."},
            status=400,
        )

    return HttpResponseBadRequest(
        '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>طلب غير صالح</title></head>'
        '<body style="font-family:system-ui,-apple-system,Segoe UI,Cairo,sans-serif;'
        'background:#0f172a;color:#e2e8f0;margin:0;display:flex;min-height:100vh;'
        'align-items:center;justify-content:center;text-align:center;padding:24px;">'
        '<div><div style="font-size:44px;margin-bottom:12px;">⚠️</div>'
        '<h1 style="font-size:20px;margin:0 0 8px;">الطلب ده مقدرناش ننفّذه</h1>'
        '<p style="color:#94a3b8;font-size:14px;margin:0 0 20px;line-height:1.8;">'
        'يا إما الصفحة قعدت مفتوحة مدة طويلة، يا إما فيه حاجة ناقصة في الطلب.<br>'
        'حدّث الصفحة وجرّب تاني — ولو المشكلة اتكررت كلّم الدعم الفني.</p>'
        '<a href="/system/dashboard/" style="display:inline-block;background:#7c3aed;'
        'color:#fff;text-decoration:none;font-weight:700;padding:11px 26px;'
        'border-radius:10px;">الرجوع للوحة التحكم</a></div></body></html>'
    )


def custom_500_handler(request):
    """🚀 ابتكار: يمنع تسريب تفاصيل كود السيرفر (Stack Trace) للعامة"""
    if request.path.startswith('/api/'):
        return JsonResponse({"error": "internal_server_error", "message": "حدث خطأ غير متوقع بالخادم، جاري معالجته."}, status=500)
    return HttpResponseServerError(
        "<h1>500 - Internal Server Error</h1><p>عذراً، حدث عطل تقني مفاجئ. فريق الصيانة الذكي يعمل على إصلاحه حالياً.</p>"
    )

# تخصيص دوال الأخطاء لتعمل أوتوماتيكياً في الـ Production
handler400 = custom_400_handler
handler404 = custom_404_handler
handler500 = custom_500_handler

# =====================================================================
# 🚦 شبكة المسارات الرئيسية الموحدة (Global Routing Matrix)
# =====================================================================
urlpatterns = [
    # 🔒 فحص شهادات HTTPS التلقائية (Caddy on-demand TLS) — لازم يفضل في الأول
    path('internal/tls-check/', ops_views.caddy_tls_check, name='caddy_tls_check'),

    # 🔌 وصلة Claude (MCP + OAuth) — بتشتغل على الدومين الرئيسي بس، والسوبر أدمن بس اللي يقدر يسمح بيها
    path('', include('claude_connector.urls')),

    # 🔒 ملفات خاصة (كشوف بنك، وشوش موظفين، ملفات مستوردة...) — بتسجيل دخول ولشركتها بس
    re_path(private_media.URL_PATTERN, private_media.private_media, name='private_media'),

    # 👑 دخول مباشر للسوبر أدمن بتوكن (بدون باسورد) — يتولّد من أمر owner_login_link
    path('account/owner-login/', client_views.owner_auto_login, name='owner_auto_login'),

    # 🔎 SEO: تعليمات الزحف + خريطة الموقع (قبل أي include بيمسك الجذر)
    path('robots.txt', seo.robots_txt, name='robots_txt'),
    path('sitemap.xml', sitemap_views.index, {'sitemaps': seo.SITEMAPS, 'sitemap_url_name': 'sitemap_section'},
         name='sitemap_index'),
    path('sitemap-<section>.xml', sitemap_views.sitemap, {'sitemaps': seo.SITEMAPS}, name='sitemap_section'),
    # 🗺️ صفحات الطباعة حسب الخدمة والمحافظة (SEO)
    path('print/', include('print_market.seo_urls')),
    # 📝 المقالات (SEO)
    path('blog/', include('blog.urls')),
    path('ramadan/', ramadan_views.ramadan_home, name='ramadan_home'),   # 🌙 منتجات رمضان 3D
    path('3d/', ramadan_views.shop3d_home, name='shop3d_home'),          # 🧊 باقي منتجات الـ3D
    # 🛒 السلة والطلب والدفع (إنستاباي/فودافون كاش) للمنتجات اللي عليها سعر
    path('ramadan/cart/', catalog_order_views.cart_view, name='catalog_cart'),
    path('ramadan/cart/add/<uuid:item_code>/', catalog_order_views.cart_add, name='catalog_cart_add'),
    path('ramadan/order/<uuid:order_code>/', catalog_order_views.order_page, name='catalog_order'),
    path('robots/', include('robot_store.urls')),   # 🤖 متجر الروبوتات
    path('superadmin/robots/', include('robot_store.admin_urls')),  # 🛠️ إدارته من السوبر أدمن

    # 0. 🌐 الموجه التكيفي الذكي (بوابة الإمبراطورية السحابية)
    path('', smart_root_router, name='smart_root'),

    # 🔑 صفحة "جد حسابك" — يُعيد توجيه العميل لـ Subdomain الخاص به
    path('login/', client_views.client_login_finder, name='client_login_finder'),

    # 🔑 استرجاع كلمة السر والحساب (Password Recovery)
    path('account/recovery/', client_views.account_recovery, name='account_recovery'),

    # 🔐 تغيير كلمة السر للمستخدم المسجل دخوله (works on tenant + public)
    path('account/change-password/', client_views.change_password, name='change_password'),
    # 🏢 إعدادات مساحة العمل للمالك: تغيير المجال (الفترة التجريبية) والحذف النهائي
    path('account/workspace/', client_views.workspace_settings, name='workspace_settings'),
    path('account/workspace/export/', client_views.workspace_export, name='workspace_export'),
    path('account/workspace/business-type/', client_views.set_business_type, name='set_business_type'),
    path('account/workspace/import-request/', client_views.import_assist_request, name='import_assist_request'),

    # ✉️ تأكيد الإيميل بعد التسجيل + إعادة الإرسال
    path('account/verify-email/', client_views.verify_email, name='verify_email'),
    path('account/verify-email/resend/', client_views.resend_verification, name='resend_verification'),
    path('account/set-password/', client_views.employee_set_password, name='employee_set_password'),
    path('staff/', _staff_home, name='staff_home'),

    # 🔐 Two-Factor Authentication (TOTP)
    path('account/mfa/', client_views.mfa_setup, name='mfa_setup'),
    path('account/mfa/disable/', client_views.mfa_disable, name='mfa_disable'),
    path('account/mfa/challenge/', client_views.mfa_challenge, name='mfa_challenge'),
    path('account/mfa/verify/', client_views.platform_mfa_verify, name='platform_mfa_verify'),

    # 🚦 التوجيه الذكي بعد تسجيل الدخول (Superuser → superadmin, Tenant → dashboard)
    path('auth/redirect/', client_views.smart_post_login_redirect, name='smart_post_login_redirect'),

    # 🌍 تبديل دولة المنصة (مصر/الإمارات) على نفس الدومين عبر كوكي
    path('set-region/', client_views.set_region, name='set_region'),

    # 🚗 صفحة قطاع السيارات التعريفية (Automotive Landing Page)
    path('automotive/', client_views.automotive_landing_page, name='automotive_landing'),
    path('automotive/learn/', client_views.automotive_learn_page, name='automotive_learn'),  # 🎓 تعليم السيستم

    # 🎨 صفحة قطاع المطابع التعريفية (Printing Landing Page)
    path('printing/', client_views.printing_landing_page, name='printing_landing'),
    path('printing/learn/', client_views.printing_learn_page, name='printing_learn'),  # 🎓 تعليم السيستم (قبل include('printing.urls'))

    # 🏢 بوابة الاشتراك والإنشاء الآلي للشركات (Automated SaaS Onboarding)
    path('connect/signup/', client_views.register_new_tenant_saas, name='saas_customer_signup'),

    # 💳 مسار صفحة الباقات المركزية وتجديد الاشتراكات (SaaS Pricing Engine)
    path('pricing/', client_views.saas_pricing_page, name='saas_pricing'),
    path('privacy/', legal_views.privacy, name='legal_privacy'),
    path('terms/', legal_views.terms, name='legal_terms'),
    path('pricing/coupon/', client_views.coupon_check, name='saas_coupon_check'),

    # 📚 صفحة المميزات الكاملة
    path('features/', client_views.features_page, name='features_page'),

    # 🤖 AI Assistant API endpoint
    path('api/ai-assistant/', client_views.ai_assistant_api, name='ai_assistant_api'),

    # 🎨 Printing AI Studio endpoints
    path('printing/', include('printing.urls')),

    # 🔧 BMW/Mini ECU subsystem — chatbot-driven ISN flow (Pay-Per-Success 450 EGP/VIN)
    path('', include('bmw_ecu.urls')),

    # 🧠 المستشار الذكي (Cognitive Advisor Agent) — Two-Stage Pipeline
    # Phase 1: Function-calling agent مع 4 tools متخصصة (cash flow, dead stock,
    # inventory sim, report links). كل tool محصور في tenant schema الحالي.
    path('advisor/printing/', advisor_views.advisor_page_printing, name='advisor_printing'),
    path('advisor/automotive/', advisor_views.advisor_page_automotive, name='advisor_automotive'),
    path('advisor/api/chat/', advisor_views.advisor_chat_api, name='advisor_chat_api'),
    path('advisor/api/reset/', advisor_views.advisor_reset_api, name='advisor_reset_api'),

    # 🎨 Premium AI Printing Copilot (Two-Stage Flux Pipeline)
    # Phase 2: Refiner Arabic→English print prompt + Flux.1 image generation.
    # Used by both Merchant AI Studio and Customer AI Studio.
    path('printing-copilot/api/generate/', copilot_views.copilot_generate, name='copilot_generate'),
    path('printing-copilot/api/send-to-print/', copilot_views.copilot_send_to_print, name='copilot_send_to_print'),
    path('printing-copilot/api/customer-search/', copilot_views.copilot_customer_search, name='copilot_customer_search'),
    # 💳 Credit balance + Top-up storefront
    path('printing-copilot/api/balance/', copilot_views.copilot_balance, name='copilot_balance'),
    path('printing-copilot/api/topup/catalog/', copilot_views.copilot_topup_catalog, name='copilot_topup_catalog'),
    path('printing-copilot/api/topup/purchase/', copilot_views.copilot_topup_purchase, name='copilot_topup_purchase'),

    # 🧠 Universal AI Design Engine (Data Flywheel) — unified for Customers & Tenants
    # Stage 1: analyze raw idea → dynamic JSON schema (any design domain).
    # Stage 2: idea + selections → mega prompt → FLUX image + flywheel log.
    # Stage 3: user feedback (is_successful) to build proprietary fine-tune dataset.
    path('ai/design/analyze/', design_views.design_analyze, name='design_analyze'),
    path('ai/design/generate/', design_views.design_generate, name='design_generate'),
    path('ai/design/feedback/', design_views.design_feedback, name='design_feedback'),
    # 📄 Print-ready spec PDF — للتحميل وإرساله للمطبعة
    path('ai/design/<int:log_id>/print-spec.pdf', design_views.design_print_spec_pdf, name='design_print_spec_pdf'),
    # 📄 Same PDF but by CustomerDesign.design_code (UUID) — للـ gallery cards
    path('marketplace/design-store/<uuid:design_code>/print-spec.pdf',
         design_views.design_print_spec_pdf_by_code, name='design_print_spec_pdf_by_code'),

    # 🛡️ God Mode — Super admin tools (impersonation + system health radar)
    path('admin-tools/impersonate/<int:customer_id>/',
         _god.admin_impersonate_customer, name='admin_impersonate_customer'),
    path('admin-tools/impersonate/exit/',
         _god.admin_impersonate_exit, name='admin_impersonate_exit'),
    path('admin-tools/system-health/',
         _god.admin_system_health, name='admin_system_health'),

    # 🚗 Auto Diagnostic Expert (BMW/MINI N13/N20/N52/N54...)
    # Phase 3: Two-stage refiner → BMW expert with torque specs & spatial accuracy.
    path('diagnostic/shop/', diagnostic_views.diagnostic_page_shop, name='diagnostic_shop'),
    path('diagnostic/customer/', diagnostic_views.diagnostic_page_customer, name='diagnostic_customer'),
    path('diagnostic/api/chat/', diagnostic_views.diagnostic_chat_api, name='diagnostic_chat_api'),
    path('diagnostic/api/reset/', diagnostic_views.diagnostic_reset_api, name='diagnostic_reset_api'),

    # 💳 بوابة الدفع عبر Paymob (Visa/Mastercard)
    path('payment/paymob/checkout/', client_views.paymob_checkout, name='paymob_checkout'),
    path('payment/paymob/callback/', client_views.paymob_callback, name='paymob_callback'),
    path('payment/success/', client_views.payment_success, name='payment_success'),
    path('payment/failed/',  client_views.payment_failed,  name='payment_failed'),

    # 💵 Manual Vodafone Cash / InstaPay — unified flow
    path('payment/manual/upload/<uuid:receipt_code>/',
         client_views.manual_payment_upload, name='manual_payment_upload'),
    path('payment/manual/subscription/start/',
         client_views.manual_pay_subscription_start, name='manual_pay_subscription_start'),
    path('payment/manual/parts/<uuid:listing_code>/start/',
         client_views.manual_pay_parts_start, name='manual_pay_parts_start'),
    path('payment/manual/design/<slug:package_slug>/start/',
         client_views.manual_pay_design_start, name='manual_pay_design_start'),
    path('payment/manual/diagnostics/<str:tier>/start/',
         client_views.manual_pay_diagnostics_start, name='manual_pay_diagnostics_start'),
    path('payment/manual/admin/review/<uuid:receipt_code>/',
         client_views.admin_review_receipt, name='admin_review_receipt'),

    # 🧩 إدارة الاشتراك وشراء الإضافات (Pro-Rated Addon Engine)
    path('subscription/manage/', client_views.manage_subscription, name='manage_subscription'),
    path('subscription/invoices/', client_views.subscription_invoices, name='subscription_invoices'),
    path('subscription/invoices/<slug:invoice_number>/', client_views.subscription_invoice_detail,
         name='subscription_invoice_detail'),
    path('api/v1/subscription/addon/', client_views.purchase_addon_api, name='api_purchase_addon'),

    # 🔍 شحن استخدامات التشخيص (Top-up — 30 use pack)
    path('subscription/topup/diagnostics/', client_views.diag_topup_purchase, name='diag_topup_purchase'),

    # 👑 لوحة المشرف الأعلى — إدارة كل الشركات
    path('superadmin/', client_views.super_admin_dashboard, name='super_admin_dashboard'),
    path('superadmin/enter/<str:schema_name>/', client_views.enter_tenant, name='enter_tenant'),
    path('superadmin/customer/<int:customer_id>/detail/', client_views.super_admin_customer_detail, name='super_admin_customer_detail'),
    path('superadmin/customer/<int:customer_id>/delete/', client_views.super_admin_customer_delete, name='super_admin_customer_delete'),
    path('superadmin/customer/<int:customer_id>/gift/',   client_views.super_admin_customer_gift,   name='super_admin_customer_gift'),
    path('superadmin/customer/<int:customer_id>/notify/', client_views.super_admin_customer_notify, name='super_admin_customer_notify'),
    path('superadmin/customer/<int:customer_id>/block/',  client_views.super_admin_customer_block,  name='super_admin_customer_block'),
    path('superadmin/print-request/<int:request_id>/update/', client_views.super_admin_print_request_update,
         name='super_admin_print_request_update'),
    path('superadmin/tenant/<int:tenant_id>/grants/', client_views.super_admin_tenant_grants, name='super_admin_tenant_grants'),
    # 🔌 Wix integration — super-admin control
    path('superadmin/wix/', wix_views.wix_dashboard, name='wix_dashboard'),
    path('superadmin/wix/<int:tenant_id>/connect/', wix_views.wix_connect, name='wix_connect'),
    path('superadmin/wix/conn/<int:conn_id>/test/', wix_views.wix_test, name='wix_test'),
    path('superadmin/wix/conn/<int:conn_id>/sync/', wix_views.wix_sync_now, name='wix_sync_now'),
    path('superadmin/wix/conn/<int:conn_id>/disconnect/', wix_views.wix_disconnect, name='wix_disconnect'),
    # 🔌 Wix real-time order webhook (Wix → us)
    path('api/webhooks/wix/orders/', wix_views.wix_order_webhook, name='wix_order_webhook'),
    path('superadmin/gift-diagnostics/', client_views.super_admin_gift_diagnostics, name='super_admin_gift_diagnostics'),
    path('superadmin/tenant/<int:tenant_id>/obd-grant/', client_views.super_admin_obd_quick_grant, name='super_admin_obd_quick_grant'),
    path('superadmin/tenant/<int:tenant_id>/diag-topup-grant/', client_views.super_admin_diag_topup_grant, name='super_admin_diag_topup_grant'),

    # 🔔 Marketplace customer notifications (customer-facing)
    # 🖨️ سوق المطابع (حسابات مطابع مجانية + عروض + بروفات + دفع لـ Mouss Tec بس)
    path('marketplace/print-market/', include('print_market.urls')),
    path('marketplace/notifications/',                       client_views.customer_notifications_list, name='customer_notifications_list'),
    path('marketplace/notifications/<int:notification_id>/read/', client_views.customer_notification_read, name='customer_notification_read'),

    # 🚗 P2P Car-Parts Marketplace
    path('marketplace/parts/',                                client_views.parts_feed,             name='parts_feed'),
    path('marketplace/parts/individuals/',                    client_views.parts_feed_individuals, name='parts_feed_individuals'),
    path('marketplace/parts/traders/',                        client_views.parts_feed_traders,     name='parts_feed_traders'),
    path('marketplace/parts/sell/',                           client_views.parts_create,           name='parts_create'),
    path('marketplace/parts/wanted/new/',                     client_views.parts_wanted_create,    name='parts_wanted_create'),
    path('marketplace/parts/wanted/sellers/',                 client_views.parts_wanted_seller_feed, name='parts_wanted_seller_feed'),
    path('marketplace/parts/wanted/mine/',                    client_views.parts_wanted_my_requests, name='parts_wanted_my_requests'),
    path('marketplace/parts/wanted/<uuid:request_code>/offer/',  client_views.parts_wanted_offer_submit, name='parts_wanted_offer_submit'),
    path('marketplace/parts/wanted/<uuid:request_code>/cancel/', client_views.parts_wanted_cancel,       name='parts_wanted_cancel'),
    path('marketplace/parts/wanted/offer/<int:offer_id>/accept/',   client_views.parts_wanted_offer_accept,   name='parts_wanted_offer_accept'),
    path('marketplace/parts/wanted/offer/<int:offer_id>/withdraw/', client_views.parts_wanted_offer_withdraw, name='parts_wanted_offer_withdraw'),
    path('marketplace/parts/my-listings/',                    client_views.parts_my_listings,      name='parts_my_listings'),
    path('marketplace/parts/wallet/',                         client_views.parts_wallet,           name='parts_wallet'),
    path('marketplace/parts/saved/',                          client_views.parts_saved,            name='parts_saved'),
    path('marketplace/parts/price-guide/',                    client_views.parts_price_guide,      name='parts_price_guide'),
    path('marketplace/parts/order/<uuid:order_code>/dispute/', client_views.parts_open_dispute,    name='parts_open_dispute'),
    path('marketplace/parts/orders/',                         client_views.parts_my_orders,        name='parts_my_orders'),
    path('marketplace/parts/sales/',                          client_views.parts_my_sales,         name='parts_my_sales'),
    path('marketplace/parts/paymob-callback/',                client_views.parts_paymob_callback,  name='parts_paymob_callback'),
    path('marketplace/parts/stock/<int:item_id>/',           client_views.parts_stock_detail,     name='parts_stock_detail'),
    path('marketplace/parts/<uuid:listing_code>/',            client_views.parts_detail,           name='parts_detail'),
    path('marketplace/parts/<uuid:listing_code>/checkout/',   client_views.parts_checkout,         name='parts_checkout'),
    path('marketplace/parts/order/<uuid:order_code>/shipped/',  client_views.parts_mark_shipped,      name='parts_mark_shipped'),
    path('marketplace/parts/order/<uuid:order_code>/delivered/', client_views.parts_confirm_delivery, name='parts_confirm_delivery'),
    path('marketplace/parts/order/<uuid:order_code>/refund/',    client_views.parts_request_refund,    name='parts_request_refund'),
    path('marketplace/parts/order/<uuid:order_code>/cancel/',    client_views.parts_cancel_order,      name='parts_cancel_order'),
    path('marketplace/parts/order/<uuid:order_code>/rate/',      client_views.parts_rate_order,        name='parts_rate_order'),
    path('marketplace/parts/<uuid:listing_code>/withdraw/',      client_views.parts_listing_withdraw,  name='parts_listing_withdraw'),
    path('marketplace/parts/<uuid:listing_code>/edit/',          client_views.parts_listing_edit,      name='parts_listing_edit'),
    path('marketplace/parts/<uuid:listing_code>/watch/',         client_views.parts_listing_watch,     name='parts_listing_watch'),

    # 🚗 Admin dispute resolution
    path('superadmin/parts/order/<uuid:order_code>/refund/approve/', client_views.super_admin_parts_refund_approve, name='super_admin_parts_refund_approve'),
    path('superadmin/parts/order/<uuid:order_code>/refund/reject/',  client_views.super_admin_parts_refund_reject,  name='super_admin_parts_refund_reject'),

    # 🎛️ Phase 5: SaaS Control Center — Plan/Entitlement management + Revenue
    path('superadmin/plans/', saas_admin_views.plan_management_list, name='saas_plan_list'),
    path('superadmin/plans/<int:plan_id>/edit/', saas_admin_views.plan_management_edit, name='saas_plan_edit'),
    path('superadmin/plans/<int:plan_id>/clone/', saas_admin_views.plan_management_clone, name='saas_plan_clone'),
    path('superadmin/promotions/', saas_admin_views.promotions_list, name='saas_promotions'),
    path('superadmin/team/', saas_admin_views.team_list, name='saas_team'),
    path('superadmin/modules/', saas_admin_views.modules_list, name='saas_modules'),
    path('superadmin/ai-usage/', saas_admin_views.ai_usage, name='saas_ai_usage'),
    path('superadmin/marketing/', saas_admin_views.marketing_sources, name='saas_marketing'),
    path('superadmin/coupons/', saas_admin_views.coupons_list, name='saas_coupons'),
    path('superadmin/revenue/', saas_admin_views.revenue_dashboard, name='saas_revenue_dashboard'),
    # 📒 حسابات المنصة: مصروفات/إيرادات Mouss Tec ككل + قايمة الدخل والمؤشرات
    path('superadmin/finance/', platform_finance_views.finance_dashboard, name='saas_platform_finance'),
    path('superadmin/finance/expense/add/', platform_finance_views.expense_add, name='saas_platform_expense_add'),
    path('superadmin/finance/income/add/', platform_finance_views.income_add, name='saas_platform_income_add'),
    path('superadmin/finance/<str:kind>/<int:pk>/delete/', platform_finance_views.entry_delete,
         name='saas_platform_entry_delete'),
    path('superadmin/finance/expense/<int:pk>/receipt/', platform_finance_views.expense_receipt,
         name='saas_platform_expense_receipt'),
    path('superadmin/diagnostics-spend/', saas_admin_views.diagnostics_spend_dashboard, name='saas_diag_spend'),

    # 🏢 Tenants management (Soft Delete / Restore / Force Delete)
    path('superadmin/tenants/', saas_admin_views.tenants_list, name='saas_tenants_list'),
    path('superadmin/tenants/<int:tenant_id>/soft-delete/', saas_admin_views.tenant_soft_delete, name='saas_tenant_soft_delete'),
    path('superadmin/tenants/<int:tenant_id>/restore/',     saas_admin_views.tenant_restore,     name='saas_tenant_restore'),
    path('superadmin/tenants/<int:tenant_id>/force-delete/',saas_admin_views.tenant_force_delete,name='saas_tenant_force_delete'),
    path('superadmin/tenants/<int:tenant_id>/renew-subscription/', saas_admin_views.tenant_renew_subscription, name='saas_tenant_renew_subscription'),

    # 🚨 System Error Log (live)
    path('superadmin/errors/', saas_admin_views.system_errors_list, name='saas_system_errors'),
    path('superadmin/errors/bulk/', saas_admin_views.system_errors_bulk, name='saas_system_errors_bulk'),
    path('superadmin/security/', saas_admin_views.security_center, name='saas_security_center'),
    path('superadmin/security/action/', saas_admin_views.security_action, name='saas_security_action'),
    path('superadmin/errors/<int:error_id>/resolve/', saas_admin_views.system_error_resolve, name='saas_system_error_resolve'),
    path('superadmin/errors/<int:error_id>/autofix/', saas_admin_views.system_error_autofix, name='saas_system_error_autofix'),

    # 📜 Audit Log (PlatformEvent viewer)
    path('superadmin/audit-log/', saas_admin_views.audit_log_list, name='saas_audit_log'),

    # ⚙️ System Status (DB / Redis / Celery / disk / memory)
    path('superadmin/system/', saas_admin_views.system_status, name='saas_system_status'),
    path('superadmin/live/', saas_admin_views.live_market, name='saas_live_market'),
    path('superadmin/live/v/<str:token>/', saas_admin_views.live_visitor, name='saas_live_visitor'),

    # 🩺 Tenant Health / Churn Risk
    path('superadmin/churn-risk/', saas_admin_views.churn_risk, name='saas_churn_risk'),
    path('superadmin/trials/', saas_admin_views.trials_watch, name='saas_trials_watch'),
    # 🤖 وكيل المتابعة (Dify/n8n) — بيقرأ نفس بيانات صفحتي التجارب والـ churn
    path('api/agent/followups/', agent_api_views.followups, name='agent_api_followups'),

    # 💎 Revenue Intelligence — MRR, conversion, cohorts
    path('superadmin/revenue-intel/', saas_admin_views.revenue_intel, name='saas_revenue_intel'),

    # 📢 Email Broadcast
    path('superadmin/broadcast/',      saas_admin_views.broadcast_list, name='saas_broadcast_list'),
    path('superadmin/broadcast/send/', saas_admin_views.broadcast_send, name='saas_broadcast_send'),
    path('superadmin/broadcast/<int:campaign_id>/retry/', saas_admin_views.broadcast_retry, name='saas_broadcast_retry'),
    path('superadmin/broadcast/<int:campaign_id>/banner/', saas_admin_views.broadcast_enable_banner, name='saas_broadcast_enable_banner'),
    # 📢 Tenant-facing: dismiss an in-app banner
    path('broadcast/banner/<int:campaign_id>/dismiss/', saas_admin_views.broadcast_banner_dismiss, name='broadcast_banner_dismiss'),

    # 📲 التواصل مع الشركات على واتساب + المتابعة
    path('superadmin/whatsapp/', saas_admin_views.whatsapp_outreach, name='saas_whatsapp_outreach'),
    path('superadmin/whatsapp/queue/', saas_admin_views.whatsapp_queue, name='saas_whatsapp_queue'),
    path('superadmin/whatsapp/send/', saas_admin_views.whatsapp_send_api, name='saas_whatsapp_send_api'),
    path('superadmin/whatsapp/<int:tenant_id>/open/', saas_admin_views.whatsapp_open, name='saas_whatsapp_open'),
    path('superadmin/whatsapp/<int:tenant_id>/outcome/', saas_admin_views.whatsapp_outcome, name='saas_whatsapp_outcome'),

    # 🔍 Quick search (backs the ⌘K palette)
    path('superadmin/api/quick-search/', saas_admin_views.quick_search, name='saas_quick_search'),

    # 🧭 Tenant 360 — single page with everything about one tenant
    path('superadmin/tenant/<int:tenant_id>/360/', saas_admin_views.tenant_360, name='saas_tenant_360'),
    # 🎥 تسجيل شاشة جلسات الشركات (rrweb)
    path('superadmin/tenant/<int:tenant_id>/screen-rec/toggle/', screen_rec_views.screen_rec_toggle, name='screen_rec_toggle'),
    path('superadmin/screen/<int:session_id>/', screen_rec_views.screen_session_player, name='screen_session_player'),
    path('superadmin/screen/<int:session_id>/events/', screen_rec_views.screen_session_events, name='screen_session_events'),
    path('screen-rec/ingest/', screen_rec_views.screen_rec_ingest, name='screen_rec_ingest'),
    path('superadmin/tenant/<int:tenant_id>/control/', saas_admin_views.tenant_control, name='superadmin_tenant_control'),

    # 🛡️ Parts marketplace — moderation queue (admin approves listings before they go live)
    path('superadmin/parts/moderation/', saas_admin_views.parts_moderation_queue, name='saas_parts_moderation_queue'),
    path('superadmin/parts/moderation/<int:listing_id>/approve/', saas_admin_views.parts_moderation_approve, name='saas_parts_moderation_approve'),
    path('superadmin/parts/moderation/<int:listing_id>/reject/',  saas_admin_views.parts_moderation_reject,  name='saas_parts_moderation_reject'),

    # ⚖️ Dispute centre
    path('superadmin/disputes/', saas_admin_views.disputes_queue, name='saas_disputes_queue'),
    path('superadmin/disputes/<int:ticket_id>/resolve/', saas_admin_views.dispute_resolve, name='saas_dispute_resolve'),
    # 💸 Marketplace payouts — transfers owed after escrow settlements
    path('superadmin/parts/payouts/', saas_admin_views.payouts_queue, name='saas_payouts_queue'),
    path('superadmin/parts/payouts/<int:payout_id>/paid/', saas_admin_views.payout_mark_paid, name='saas_payout_mark_paid'),

    # 🛒 Parts marketplace — live/active listings control (Phase 3 #1)
    path('superadmin/parts/active/', saas_admin_views.parts_active_listings, name='saas_parts_active_listings'),
    path('superadmin/parts/active/<int:listing_id>/edit/',    saas_admin_views.parts_listing_edit,        name='saas_parts_listing_edit'),
    path('superadmin/parts/stock/<int:item_id>/unpublish/', saas_admin_views.parts_stock_unpublish, name='saas_parts_stock_unpublish'),
    path('superadmin/parts/active/<int:listing_id>/suspend/', saas_admin_views.parts_listing_suspend,     name='saas_parts_listing_suspend'),
    path('superadmin/parts/active/<int:listing_id>/delete/',  saas_admin_views.parts_listing_soft_delete, name='saas_parts_listing_soft_delete'),

    # 🔧 OBD / Diagnostics-Room paid add-on (Phase 3 #3)
    path('superadmin/obd-access/',                            saas_admin_views.obd_access_list,   name='saas_obd_access_list'),
    path('superadmin/obd-access/<int:tenant_id>/grant/',      saas_admin_views.obd_access_grant,  name='saas_obd_access_grant'),
    path('superadmin/obd-access/<int:tenant_id>/revoke/',     saas_admin_views.obd_access_revoke, name='saas_obd_access_revoke'),

    # 💬 Omnichannel AI Automation add-on — subscription management per tenant
    path('superadmin/omnichannel/',                          omnichannel_saas_views.subscription_list,   name='saas_omnichannel_list'),
    path('superadmin/omnichannel/<int:tenant_id>/grant/',    omnichannel_saas_views.subscription_grant,  name='saas_omnichannel_grant'),
    path('superadmin/omnichannel/<int:tenant_id>/revoke/',   omnichannel_saas_views.subscription_revoke, name='saas_omnichannel_revoke'),

    # 🛍️ Marketplace requests — full management (all statuses, search, actions)
    path('superadmin/b2b/listing-requests/', saas_admin_views.b2b_listing_requests, name='saas_b2b_listing_requests'),
    path('superadmin/b2b/listing-requests/approve-bulk/', saas_admin_views.b2b_listing_requests_approve_bulk,
         name='saas_b2b_listing_requests_approve_bulk'),
    path('superadmin/b2b/listing-requests/<str:schema_name>/<int:request_id>/decide/',
         saas_admin_views.b2b_listing_request_decide, name='saas_b2b_listing_request_decide'),
    path('superadmin/marketplace/requests/',                  saas_admin_views.marketplace_requests_list, name='saas_marketplace_requests'),

    # 📨 Support tickets
    path('support/submit/', support_views.submit_help_form, name='support_submit'),
    path('support/report/', support_views.in_app_report, name='support_in_app_report'),
    path('support/tickets/', support_views.my_tickets, name='support_my_tickets'),
    path('support/tickets/<int:ticket_id>/', support_views.my_ticket_detail, name='support_my_ticket'),
    path('support/attachment/<int:attachment_id>/', support_views.my_ticket_attachment,
         name='support_my_attachment'),
    path('superadmin/support/attachment/<int:attachment_id>/', support_views.support_attachment,
         name='saas_support_attachment'),
    path('superadmin/api/support/new/', support_views.support_new_reports, name='saas_support_new'),
    path('superadmin/support/', support_views.support_inbox, name='saas_support_inbox'),
    path('superadmin/support/<int:ticket_id>/', support_views.support_ticket_detail, name='saas_support_ticket_detail'),

    # 💬 Live Chat (public endpoints + admin inbox)
    path('chat/status/',                  chat_views.chat_status,         name='chat_status'),
    path('chat/open/',                    chat_views.chat_open,           name='chat_open'),
    path('chat/<int:session_id>/messages/', chat_views.chat_messages,     name='chat_messages'),
    path('chat/<int:session_id>/send/',   chat_views.chat_send,           name='chat_send'),
    path('chat/<int:session_id>/close/',  chat_views.chat_close,          name='chat_close'),
    path('superadmin/chat/',              chat_views.chat_inbox,          name='saas_chat_inbox'),
    path('superadmin/chat/<int:session_id>/', chat_views.chat_session_detail, name='saas_chat_session_detail'),
    path('superadmin/chat/<int:session_id>/close/', chat_views.chat_admin_close, name='saas_chat_admin_close'),

    # 🔐 Impersonation login (tenant-side, receives token from super admin)
    path('impersonate-login/', client_views.impersonate_login, name='impersonate_login'),

    # 🚪 Universal auto-login (tenant-side, receives token from public login)
    path('auto-login/', client_views.tenant_auto_login, name='tenant_auto_login'),

    # 1. 👑 لوحة تحكم الإدارة الآمنة (Central Admin Dashboard)
    path(f'{ADMIN_URL}/', admin.site.urls),

    # 2. 🪤 فخاخ الهاكرز المتقدمة وحراس المنافذ السيبرانية
    path('admin/', admin_honeypot),
    re_path(r'^(wp-admin|wp-login\.php|administrator|phpmyadmin|\.env|\.git|laravel|swagger-ui)/?$', admin_honeypot),

    # 3. 🩺 رادار فحص حالة الخادم وسلامة الاتصال السحابي (Datadog/AWS Ready)
    # 🛡️ محمي بـ staff_member_required — منع كشف معلومات البنية التحتية للعامة
    path('system/health/', staff_member_required(system_health_check), name='system_health'),

    # 🌐 Service Worker & PWA (Offline-First)
    # SW must be served from root (/) with correct scope header
    path('sw.js', lambda r: _serve_sw(r), name='service_worker'),
    # المتصفحات بتطلب /favicon.ico من نفسها في كل صفحة — كان بيرجع 404 (وبيملا لوج الأخطاء)
    path('favicon.ico', RedirectView.as_view(url='/static/icon-192.png', permanent=True)),
    # 🐛 [FIX]: آيفون/آيباد (وبوتات معاينة اللينكات في واتساب وفيسبوك) بيطلبوا الأيقونات دي من نفسهم
    #    على أي دومين — كانت بترجع 404 وبتتسجّل «أخطاء» على الشركة (عميل جديد يلاقي ١٠ أخطاء من أول يوم).
    re_path(r'^(apple-touch-icon(-\d+x\d+)?(-precomposed)?|favicon)\.png$',
            RedirectView.as_view(url='/static/icon-192.png', permanent=True)),
    path('offline/', lambda r: render(r, 'offline.html'), name='offline_page'),
    # 📱 manifest بيتغيّر حسب نشاط الشركة (سيارات/مطابع) — erp_core/pwa.py
    path('manifest.json', pwa_views.manifest, name='pwa_manifest'),
    
    # 🚀 ابتكار: استقبال إشعارات بوابات الدفع اللحظية وحقنها في الـ Escrow Ledger أوتوماتيكياً
    path('api/webhooks/fintech/universal/', client_views.universal_webhook_multiplexer, name='fintech_webhook_multiplexer'),

    # 💬 Mousstec Facebook Messenger bot (Meta verification + inbound messages)
    path('api/webhooks/', include('messenger_bot.urls', namespace='messenger_bot')),

    # 💬 Omnichannel AI Automation add-on — public webhook + tenant dashboard.
    #   /api/webhooks/omnichannel/  → Meta WhatsApp + Messenger webhook (BYOK)
    #   /omnichannel/settings/      → tenant connects credentials + tunes AI
    #   /omnichannel/guide/         → Arabic onboarding tutorial
    path('', include('omnichannel.urls')),

    # 📣 Social Studio — AI Marketing Autopilot add-on (Facebook + Instagram).
    #   /social-studio/            → feature page + subscribe (wallet / Paymob)
    #   /social-studio/settings/   → connect Meta + brand profile + autopilot
    #   /social-studio/studio/     → console: generate, schedule, analytics
    #   /social-studio/campaigns/  → paid ad campaigns
    path('', include('social_ads.urls')),

    # ==============================================================
    # 🤝 4. بوابة واجهات برمجة سوق Mouss Tec المركزي (B2B API Gateway)
    # ==============================================================
    path('api/v1/b2b/', include([
        # 🛒 محرك البحث اللحظي في سوق قطع الغيار المشترك
        path('market/search/', client_views.b2b_market_search_api, name='api_v1_market_search'),
        
        # 🤖 رادار الذكاء الاصطناعي للتنبؤ بحجم الطلب وعجز المخازن الإقليمي
        path('market/predict/', client_views.market_demand_predictor_api, name='api_v1_market_predict'),
        
        # ⚖️ صالة المزادات العكسية النشطة (Blind Bidding RFQs)
        path('bidding/active/', client_views.active_blind_bids_api, name='api_v1_active_bids'),
        
        # 🚀 محرك إرسال تسعير المظاريف المغلقة وحقنها في محافظ الضمان المالي
        path('bidding/submit-offer/', client_views.submit_bid_offer_api, name='api_v1_submit_bid_offer'),

        # 💳 محفظة الضمان المالي ودفتر الأستاذ الرقمي الموحد (Escrow Ledger)
        path('escrow/wallet/', client_views.my_escrow_wallet_api, name='api_v1_escrow_wallet'),
    ])),

    # ==============================================================
    # 🛍️ سوق العملاء والمناقصات المجهولة (Customer Marketplace)
    # ==============================================================
    path('marketplace/', client_views.marketplace_home, name='marketplace_home'),
    path('marketplace/automotive/', client_views.marketplace_automotive, name='marketplace_automotive'),
    path('marketplace/printing/', client_views.marketplace_printing, name='marketplace_printing'),
    # 🛍️ كتالوج السوق (متاجر Mouss Tec) — «اطلب سعر» بيوصل لصاحب المنصة
    path('marketplace/catalog/<str:sector>/', catalog_views.catalog_home, name='catalog_home'),
    path('marketplace/catalog/store/<slug:slug>/', catalog_views.catalog_store, name='catalog_store'),
    path('marketplace/catalog/item/<uuid:item_code>/', catalog_views.catalog_item, name='catalog_item'),
    path('marketplace/catalog/review/<uuid:token>/', catalog_views.catalog_review, name='catalog_review'),
    path('marketplace/sell/', catalog_views.catalog_sell, name='catalog_sell'),
    # 🏪 بائع السوق — متجر ومنتجات وعملاء بس، من غير برنامج الإدارة
    path('marketplace/seller/join/', seller_views.seller_join, name='seller_join'),
    path('marketplace/seller/login/', seller_views.seller_login, name='seller_login'),
    path('marketplace/seller/logout/', seller_views.seller_logout, name='seller_logout'),
    path('marketplace/seller/password/forgot/', seller_views.seller_password_forgot, name='seller_password_forgot'),
    path('marketplace/seller/password/reset/', seller_views.seller_password_reset, name='seller_password_reset'),
    path('marketplace/seller/', seller_views.seller_dashboard, name='seller_dashboard'),
    path('marketplace/seller/products/', seller_views.seller_products, name='seller_products'),
    path('marketplace/seller/products/new/', seller_views.seller_product_edit, name='seller_product_new'),
    path('marketplace/seller/products/import/', seller_views.seller_products_import, name='seller_products_import'),
    path('marketplace/seller/products/<uuid:item_code>/', seller_views.seller_product_edit, name='seller_product_edit'),
    path('marketplace/seller/products/<uuid:item_code>/visibility/', seller_views.seller_product_hide, name='seller_product_hide'),
    path('marketplace/seller/customers/', seller_views.seller_customers, name='seller_customers'),
    path('marketplace/seller/customers/<uuid:request_code>/', seller_views.seller_customer_update, name='seller_customer_update'),
    path('marketplace/seller/requests/', seller_views.seller_requests, name='seller_requests'),
    path('marketplace/seller/requests/<uuid:request_code>/offer/', seller_views.seller_submit_offer, name='seller_submit_offer'),
    path('marketplace/seller/requests/<uuid:request_code>/ask/', seller_views.seller_ask_question, name='seller_ask_question'),
    path('marketplace/seller/offers/<uuid:offer_code>/withdraw/', seller_views.seller_withdraw_offer, name='seller_withdraw_offer'),
    path('marketplace/seller/store/', seller_views.seller_store, name='seller_store'),
    path('marketplace/seller/upgrade/', seller_views.seller_upgrade, name='seller_upgrade'),
    # 📈 بورصة أسعار المطابع
    path('marketplace/seller/prices/', price_board_views.seller_prices, name='seller_prices'),
    path('marketplace/merchant/prices/', price_board_views.merchant_prices, name='merchant_prices'),
    path('marketplace/prices/', price_board_views.prices_index, name='prices_index'),
    path('marketplace/prices/confirm/<str:token>/', price_board_views.prices_confirm, name='prices_confirm'),
    # 📣 Feed منتجات المطابع لكتالوج ميتا (فيسبوك/إنستجرام)
    path('feeds/meta/printing.csv', meta_feed_views.meta_printing_feed, name='meta_printing_feed'),
    # 🎛️ منتجات رمضان والـ3D: تحكم كامل لصاحب المنصة
    path('superadmin/store3d/', store3d_admin.dashboard, name='store3d_admin'),
    path('superadmin/store3d/new/', store3d_admin.item_edit, name='store3d_admin_new'),
    path('superadmin/store3d/bulk/', store3d_admin.bulk, name='store3d_admin_bulk'),
    path('superadmin/store3d/export.csv', store3d_admin.export, name='store3d_admin_export'),
    path('superadmin/store3d/store/<int:pk>/', store3d_admin.store_save, name='store3d_admin_store'),
    path('superadmin/store3d/<int:pk>/', store3d_admin.item_edit, name='store3d_admin_item'),
    path('superadmin/store3d/<int:pk>/delete/', store3d_admin.item_delete, name='store3d_admin_delete'),
    path('superadmin/catalog/requests/', catalog_views.catalog_requests_admin, name='catalog_requests_admin'),
    path('superadmin/catalog/orders/', catalog_order_views.orders_admin, name='catalog_orders_admin'),
    path('superadmin/catalog/orders/<int:order_id>/update/', catalog_order_views.order_update, name='catalog_order_update'),
    # 🏪 لوحة بائعين السوق لصاحب المنصة
    path('superadmin/market/sellers/', market_sellers_admin.sellers_list, name='market_sellers_admin'),
    path('superadmin/market/sellers/bulk/', market_sellers_admin.sellers_bulk, name='market_sellers_bulk'),
    path('superadmin/market/sellers/<int:pk>/', market_sellers_admin.seller_detail, name='market_seller_detail'),
    path('superadmin/market/sellers/<int:pk>/action/', market_sellers_admin.seller_action, name='market_seller_action'),
    path('superadmin/catalog/requests/<int:request_id>/update/', catalog_views.catalog_request_update, name='catalog_request_update'),
    path('superadmin/catalog/requests/<int:request_id>/sheet/', catalog_views.catalog_request_sheet, name='catalog_request_sheet'),
    path('superadmin/catalog/requests/<int:request_id>/vcard/', catalog_views.catalog_request_vcard, name='catalog_request_vcard'),
    path('marketplace/register/', client_views.marketplace_register, name='marketplace_register'),
    path('marketplace/verify-otp/', client_views.marketplace_verify_otp, name='marketplace_verify_otp'),
    path('marketplace/login/', client_views.marketplace_login, name='marketplace_login_api'),
    path('marketplace/logout/', client_views.marketplace_logout, name='marketplace_logout'),
    # 🔑 استرجاع كلمة سر عميل السوق بكود على الموبايل
    path('marketplace/password/forgot/', mp_pw_views.password_forgot_page, name='marketplace_password_forgot'),
    path('marketplace/password/forgot/send/', mp_pw_views.password_forgot_send, name='marketplace_password_forgot_send'),
    path('marketplace/password/forgot/confirm/', mp_pw_views.password_forgot_confirm, name='marketplace_password_forgot_confirm'),
    path('marketplace/dashboard/', client_views.marketplace_dashboard, name='marketplace_dashboard'),
    path('marketplace/request/create/', client_views.marketplace_create_request, name='marketplace_create_request'),
    path('marketplace/request/<uuid:request_code>/', client_views.marketplace_request_detail, name='marketplace_request_detail'),
    path('marketplace/offer/<uuid:offer_code>/accept/', client_views.marketplace_accept_offer, name='marketplace_accept_offer'),
    path('marketplace/offer/<uuid:offer_code>/rate/', client_views.marketplace_rate_offer, name='marketplace_rate_offer'),
    path('marketplace/request/<uuid:request_code>/edit/', client_views.marketplace_edit_request, name='marketplace_edit_request'),
    path('marketplace/request/<uuid:request_code>/cancel/', client_views.marketplace_cancel_request, name='marketplace_cancel_request'),

    # ✅ Super Admin: approve/reject marketplace requests
    path('marketplace/admin/approve/<int:request_id>/', client_views.marketplace_admin_approve, name='marketplace_admin_approve'),
    path('marketplace/admin/reject/<int:request_id>/', client_views.marketplace_admin_reject, name='marketplace_admin_reject'),

    # 💎 Customer-tier diagnostics — 7-day free trial → 3 paid tiers
    path('marketplace/diagnostics/',                        client_views.diagnostics_landing,         name='customer_diagnostics_landing'),
    path('marketplace/diagnostics/pricing/',                client_views.diagnostics_pricing,         name='customer_diagnostics_pricing'),
    path('marketplace/diagnostics/upgrade/<str:tier>/',     client_views.diagnostics_upgrade,         name='customer_diagnostics_upgrade'),
    path('marketplace/diagnostics/scan/',                   client_views.diagnostics_scan,            name='customer_diagnostics_scan'),
    path('marketplace/diagnostics/chat/',                   client_views.diagnostics_chat,            name='customer_diagnostics_chat'),
    path('marketplace/diagnostics/chat/reset/',             client_views.diagnostics_chat_reset,      name='customer_diagnostics_chat_reset'),

    # 🔧 Customer Repair Atlas — صاحب السيارة يفهم تفكيك/تركيب/ضفائر عربيته
    path('marketplace/repair-atlas/',
         RedirectView.as_view(pattern_name='repair_atlas:customer-page', permanent=False),
         name='customer_repair_atlas'),

    # 🧠 Customer Advisor (sector-aware: brand for printing, vehicle for automotive)
    path('marketplace/advisor/',                            client_views.customer_advisor_page,       name='customer_advisor_page'),
    path('marketplace/advisor/chat/',                       client_views.customer_advisor_chat,       name='customer_advisor_chat'),
    path('marketplace/advisor/reset/',                      client_views.customer_advisor_reset,      name='customer_advisor_reset'),
    path('marketplace/diagnostics/paymob-callback/',        client_views.diagnostics_paymob_callback, name='customer_diagnostics_paymob_callback'),

    # 🎨 AI Designs Store (instant generation marketplace)
    path('marketplace/design-store/', client_views.design_store_home, name='design_store_home'),
    path('marketplace/design-store/buy/<slug:package_slug>/', client_views.design_store_buy, name='design_store_buy'),
    path('marketplace/design-store/payment/<uuid:purchase_code>/', client_views.design_store_payment, name='design_store_payment'),
    path('marketplace/design-store/confirm-payment/<int:purchase_id>/', client_views.design_store_confirm_payment, name='design_store_confirm_payment'),
    path('marketplace/design-store/my-designs/', client_views.design_store_my_designs, name='design_store_my_designs'),
    path('marketplace/design-store/print-orders/', client_views.design_store_my_print_orders, name='design_store_my_print_orders'),
    path('marketplace/design-store/print-orders/<uuid:request_code>/respond/', client_views.design_store_print_order_respond,
         name='design_store_print_order_respond'),
    path('marketplace/design-store/generate/', client_views.design_store_generate, name='design_store_generate'),
    path('marketplace/design-store/<uuid:design_code>/whatsapp/', client_views.design_store_send_whatsapp, name='design_store_whatsapp'),
    path('marketplace/design-store/<uuid:design_code>/regenerate/', client_views.design_store_regenerate, name='design_store_regenerate'),
    path('marketplace/design-store/<uuid:design_code>/print-request/', client_views.design_store_print_request, name='design_store_print_request'),
    path('marketplace/design-store/<uuid:design_code>/download/<str:fmt>/', client_views.design_store_download, name='design_store_download'),
    path('marketplace/design-store/<uuid:design_code>/send-to-marketplace/', client_views.design_store_send_to_marketplace, name='design_store_send_to_marketplace'),
    path('marketplace/design-store/<uuid:design_code>/watermark/', client_views.design_store_watermark, name='design_store_watermark'),
    path('marketplace/design-store/<uuid:design_code>/chat/', client_views.design_store_chat_history, name='design_store_chat'),
    path('marketplace/design-store/<uuid:design_code>/refine/', client_views.design_store_refine, name='design_store_refine'),

    # 🎨 Brand Memory — Asset Library (Phase 5)
    path('marketplace/brand-profile/', client_views.brand_profile_view, name='brand_profile'),
    path('marketplace/brand-profile/edit/', client_views.brand_profile_page, name='brand_profile_page'),
    path('marketplace/brand-profile/logo/<str:slot>/delete/', client_views.brand_profile_delete_logo, name='brand_profile_delete_logo'),

    # 💬 Conversational Design Builder (Phase N) — feature-flagged
    path('marketplace/design-chat/', client_views.design_chat_page, name='design_chat_page'),
    path('marketplace/design-chat/start/', client_views.design_chat_start, name='design_chat_start'),
    path('marketplace/design-chat/<uuid:conversation_code>/', client_views.design_chat_state, name='design_chat_state'),
    path('marketplace/design-chat/<uuid:conversation_code>/message/', client_views.design_chat_message, name='design_chat_message'),
    path('marketplace/design-chat/<uuid:conversation_code>/undo/', client_views.design_chat_undo, name='design_chat_undo'),
    path('marketplace/design-chat/<uuid:conversation_code>/finalize/', client_views.design_chat_finalize, name='design_chat_finalize'),

    # Merchant-side marketplace
    path('marketplace/merchant/feed/', client_views.marketplace_merchant_feed, name='marketplace_merchant_feed'),
    path('marketplace/merchant/feed/count/', client_views.marketplace_merchant_feed_count, name='marketplace_merchant_feed_count'),
    path('marketplace/merchant/offer/<uuid:request_code>/', client_views.marketplace_submit_offer, name='marketplace_submit_offer'),
    path('marketplace/merchant/ask/<uuid:request_code>/', client_views.marketplace_merchant_ask, name='marketplace_merchant_ask'),
    path('marketplace/question/<int:question_id>/answer/', client_views.marketplace_answer_question, name='marketplace_answer_question'),
    path('marketplace/merchant/request/create/', client_views.marketplace_merchant_create_request, name='marketplace_merchant_create_request'),
    path('marketplace/merchant/offer/<uuid:offer_code>/accept/', client_views.marketplace_merchant_accept_offer, name='marketplace_merchant_accept_offer'),
    # 🏪 Merchant (tenant) sellers in the parts marketplace
    path('marketplace/merchant/parts/', client_views.merchant_parts_home, name='merchant_parts_home'),
    path('marketplace/merchant/parts/create/', client_views.merchant_parts_create, name='merchant_parts_create'),
    path('marketplace/merchant/parts/<uuid:listing_code>/withdraw/', client_views.merchant_parts_withdraw, name='merchant_parts_withdraw'),
    path('marketplace/merchant/parts/order/<uuid:order_code>/shipped/', client_views.merchant_parts_mark_shipped, name='merchant_parts_mark_shipped'),
    path('marketplace/merchant/parts/order/<uuid:order_code>/dispute/', client_views.merchant_parts_open_dispute, name='merchant_parts_open_dispute'),

    # ==============================================================
    # 5. 🌍 مسارات الترجمة العالمية، والسيستم الداخلي للورش والفروع
    # ==============================================================
    path('i18n/', include('django.conf.urls.i18n')),
    
    # 🚀 النواة التشغيلية للورش (الكاشير، الفحص الذكي، الفواتير، وعقود الأساطيل)
    path('system/', include('inventory.urls')),

    # ⭐ Pillar 4 — Public Customer Feedback (UUID-keyed, no login, tenant-scoped)
    path('feedback/<uuid:public_token>/',
         _feedback.customer_feedback_page,
         name='customer_feedback_page'),
    path('feedback/<uuid:public_token>/submit/',
         _feedback.customer_feedback_submit,
         name='customer_feedback_submit'),

    # 👥 الموارد البشرية (حضور/رواتب/سلف/تصميم)
    path('hr/', include('hr.urls')),

    # 📱 Mobile API — تطبيقات الأندرويد و iOS (Flutter)
    path('api/mobile/v1/', include('mobile_api.urls')),

    # 🤖 Robot edge-agent API — ESP32 firmware calls these (device-token auth)
    path('api/robot/v1/', include('robot.urls')),
    # 🤖 Robot staff dashboard + device profile (login-required)
    path('robot/', include('robot.urls_ui')),

    # 🔧 Smart Diagnostics & Telematics (Premium SaaS)
    path('api/diagnostics/', include('smart_diagnostics.urls')),

    # 🔧 Repair Atlas — disassembly/install/wiring coach
    path('repair-atlas/', include('repair_atlas.urls')),

    # 🧠 AI Rooms Hub — unified entry + cross-room history
    path('ai-rooms/', include('ai_rooms.urls')),
]

# =====================================================================
# 📁 معالجة الأصول الرقمية والملفات الثابتة في بيئة التطوير والـ Sandbox
# =====================================================================
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)