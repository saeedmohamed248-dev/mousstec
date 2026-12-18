from pathlib import Path
import os
import environ 
from django.utils.translation import gettext_lazy as _
from datetime import timedelta 
from celery.schedules import crontab 

# 🚀 توجيه نظام الحماية المركزي للـ Dashboard الفخمة مباشرة لمنع الـ 404 عند الدخول
# 🐛 [Issue #1/#2 FIX]: LOGIN_URL كان غير مضبوط، فكل view كان بيعمل
# hardcode على `/secure-portal/` (Django admin). دي login_form بتطلب is_staff=True،
# يعني الموظف العادي بيدخل username/password بشكل صحيح ثم يتعلق في نفس النموذج
# لأنه مش staff — يبدو كأنه «logout قسري». الحل: ضبط LOGIN_URL على الـ
# tenant-aware login المركزي اللي بيلاقي شركة العميل تلقائياً.
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/auth/redirect/'
LOGOUT_REDIRECT_URL = '/'
ADMIN_URL = os.getenv('ADMIN_URL', 'secure-portal')
BASE_DOMAIN = os.getenv('BASE_DOMAIN', 'mousstec.com')

# 🌐 مناطق المنصة (نسخة مصرية + نسخة إماراتية على نفس الكود).
#    الهوستات دي تُعامل كموقع إماراتي (AED)؛ أي هوست آخر = مصري (EGP).
#    قابلة للتعديل من البيئة: REGION_AE_HOSTS="ae.mousstec.com,mousstec.ae"
REGION_AE_HOSTS = [
    h.strip().lower()
    for h in os.getenv('REGION_AE_HOSTS', f'ae.{BASE_DOMAIN}').split(',')
    if h.strip()
]
DEFAULT_REGION_COUNTRY = os.getenv('DEFAULT_REGION_COUNTRY', 'EG')

BASE_DIR = Path(__file__).resolve().parent.parent

# 🟢 تهيئة قارئ البيئة المخفية
env = environ.Env(
    DEBUG=(bool, False)
)
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

# =====================================================================
# 🛡️ الأمان المتقدم وجدران الحماية (Enterprise Security & CORS)
# =====================================================================
SECRET_KEY = env('SECRET_KEY')
DEBUG = env.bool('DEBUG', default=False)
# 🛡️ manage.py بيستنسخ .env.example لو .env مش موجود — فلو SECRET_KEY الحقيقي ضاع
#    كان السيرفر هيشتغل بالمفتاح المثال المكتوب في الريبو، وهو اللي بيوقّع الجلسات
#    وروابط الدخول التلقائي (يعني أي حد يزوّر دخول). نرفض نشتغل بيه برّه التطوير.
if not DEBUG and SECRET_KEY in ('change-me-to-a-50-char-random-string',
                                'ضع-هنا-مفتاحاً-عشوائياً-طويلاً-جداً'):
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured(
        "SECRET_KEY is still the example placeholder — set a real random SECRET_KEY in .env")

ALLOWED_HOSTS = [BASE_DOMAIN, f'.{BASE_DOMAIN}', '64.226.120.5', '127.0.0.1', 'localhost', '.localhost']
# 🚀 مضيفون إضافيون من البيئة (IP السيرفر الجديد، اسم خدمة Docker الداخلي "web"...)
ALLOWED_HOSTS += env.list('EXTRA_ALLOWED_HOSTS', default=[])

# 💳 Paymob Payment Gateway
# 📣 قياس الإعلانات (Meta): الـ Pixel في الصفحات العامة + Conversions API من السيرفر للتسجيل والدفع.
#    META_PIXEL_ID من Events Manager، و META_CAPI_TOKEN من Settings ← Conversions API ← Generate access token.
#    META_CAPI_TEST_CODE (اختياري) بيظهر الأحداث في «Test events» وقت التجربة — امسحه بعدها.
META_PIXEL_ID = ''.join(ch for ch in env('META_PIXEL_ID', default='') if ch.isdigit())
META_CAPI_TOKEN = env('META_CAPI_TOKEN', default='')
META_CAPI_TEST_CODE = env('META_CAPI_TEST_CODE', default='')

PAYMOB_API_KEY = env('PAYMOB_API_KEY', default='')
PAYMOB_INTEGRATION_ID = env('PAYMOB_INTEGRATION_ID', default='')
PAYMOB_IFRAME_ID = env('PAYMOB_IFRAME_ID', default='')
# 💳 زرار «ادفع بالكارت» للاشتراكات (PAYMOB_SETUP.md): مقفول لحد ما يتجرّب في Test Mode
PAYMOB_CARD_SUBSCRIPTIONS = env.bool('PAYMOB_CARD_SUBSCRIPTIONS', default=False)
# 🛟 واتساب الدعم (بالصيغة الدولية من غير +) — صفحات الدفع وخط الدعم الأولوية
SUPPORT_WHATSAPP = os.getenv('SUPPORT_WHATSAPP', '201132852978')
# 🏦 إنستاباي المنصة: العنوان + لينك الدفع (ipn.eg) اللي بيفتح التطبيق والعنوان جاهز.
# 🐛 [FIX]: صفحات الدفع كانت بتعرض «01094850763@instapay» — مش عنوان إنستاباي المالك، فالتحويل مايوصلش.
INSTAPAY_HANDLE = os.getenv('INSTAPAY_HANDLE', 'saeed.mohamed.123@instapay')
INSTAPAY_LINK = os.getenv('INSTAPAY_LINK', 'https://ipn.eg/S/saeed.mohamed.123/instapay/1qNylx')
# 🔁 التجديد التلقائي بالكارت المحفوظ (PAYMOB_SETUP.md): مقفول افتراضياً — محتاج Card Tokenization
#    مفعّلة على حساب Paymob + Integration من نوع MOTO للخصم من غير العميل (لو فاضي: PAYMOB_INTEGRATION_ID)
PAYMOB_AUTO_RENEW = env.bool('PAYMOB_AUTO_RENEW', default=False)
PAYMOB_MOTO_INTEGRATION_ID = env('PAYMOB_MOTO_INTEGRATION_ID', default='')
SHOPIFY_WEBHOOK_SECRET = env('SHOPIFY_WEBHOOK_SECRET', default='')  # 🛡️ HMAC verification for Shopify webhooks

# 🚀 جدار حماية صارم لمنع هجمات الـ Cross-Site وحماية محافظ الـ Escrow
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = env.list('CORS_ALLOWED_ORIGINS', default=[
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    f"https://{BASE_DOMAIN}"
])
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=[
    "http://localhost:8000",
    f"https://*.{BASE_DOMAIN}",
    f"http://*.{BASE_DOMAIN}",
    f"https://{BASE_DOMAIN}",
    f"http://{BASE_DOMAIN}",
    "http://64.226.120.5",
    "https://64.226.120.5",
])
# 🐛 [FIX]: لو `CSRF_TRUSTED_ORIGINS` متحدد في الـ .env من غير `https://*.{BASE_DOMAIN}`
#    (زي `https://mousstec.com` بس) أي فورم على سَبدومين شركة بيعدّي بـ Origin مش في القايمة
#    ولو الطلب جاي ورا بروكسي ماقالش إنه https بيترفض 403. الدومين الرئيسي + كل السَبدومينات
#    لازم يبقوا موجودين دايماً مهما الـ .env قال.
if BASE_DOMAIN not in ('localhost', '127.0.0.1'):
    for _origin in (f"https://{BASE_DOMAIN}", f"https://*.{BASE_DOMAIN}"):
        if _origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_origin)

# 🛡️ حماية الجلسات السحابية (معزولة وداعمة للـ Multi-Tenant)
SESSION_COOKIE_AGE = 28800  # 8 ساعات (وردية عمل كاملة للموظف)
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# 🔧 ملاحظة: الكوكيز تكون Secure دائماً في الإنتاج (حتى لو DEBUG=True مؤقتاً)
# نتحقق من وجود السيرفر عن طريق BASE_DOMAIN بدلاً من DEBUG
_IS_PRODUCTION = (
    not DEBUG
    and BASE_DOMAIN != 'localhost'
    and BASE_DOMAIN != '127.0.0.1'
)
SESSION_COOKIE_SECURE = _IS_PRODUCTION
CSRF_COOKIE_SECURE = _IS_PRODUCTION
# 🛡️ اسم كوكي CSRF مميز لتجنب تعارض مع كوكيز قديمة بعد تغيير الدومين
CSRF_COOKIE_NAME = 'mt_csrf'
# 🩹 فشل CSRF ⇒ صفحة عربي «ارجع وابعت تاني» بدل صفحة جانجو الإنجليزي (erp_core/error_views.py)
CSRF_FAILURE_VIEW = 'erp_core.error_views.csrf_failure'
# 🏢 جلسات مستقلة لكل نطاق (host-only) — مش مشتركة عبر الـ subdomains.
# السبب: حسابات المستخدمين منفصلة لكل شركة (auth_user في TENANT_APPS)، فلو
# الكوكي اتشارك عبر .mousstec.com كان الـ _auth_user_id بتاع شركة يتقري في
# schema تانية ويطلّع المستخدم برة عند أي تنقّل بين النطاقات (سوبر أدمن ↔ فرع).
# كل تدفّقات الدخول (auto-login / enter-tenant / owner-login) بتعتمد على توكن
# موقّع بيأسّس الجلسة على النطاق الهدف، فمفيش حاجة بتعتمد على الكوكي المشترك.
# اسم جديد للكوكي عشان الكوكيز القديمة المشتركة تتجاهل تماماً (clean slate).
SESSION_COOKIE_NAME = 'mt_sessionid'
# SESSION_COOKIE_DOMAIN / CSRF_COOKIE_DOMAIN = None ⇒ host-only (صريح عشان محدش يحطّهم في الـ .env).
# 🐛 [FIX]: كوكي CSRF مشترك على `.mousstec.com` كان بيتبعت مع كوكي الشركة نفسها بنفس الاسم —
#    جانجو بياخد آخر واحد والـ JS بياخد أول واحد ⇒ التوكن مايتطابقش و/login/ على الموبايل
#    بيرجّع 403 كل مرة. الكوكي لكل دومين لوحده، و CSRFCookieCleanupMiddleware بتمسح أي نسخة قديمة مشتركة.
SESSION_COOKIE_DOMAIN = None
CSRF_COOKIE_DOMAIN = None
# 🛡️ origins إضافية مسموح لها تبعت طلبات بكوكي mp_session (الافتراضي: نفس الـ host بس)
MARKETPLACE_TRUSTED_ORIGINS = env.list('MARKETPLACE_TRUSTED_ORIGINS', default=[])
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SAMESITE = 'Lax'

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True

# 🛡️ السماح بالـ iframes من نفس الدومين فقط (مطلوب لنوافذ "إضافة جديد" في الأدمن)
X_FRAME_OPTIONS = 'SAMEORIGIN'

# 🚀 تأمين مالي من درجة البنوك (Bank-Grade HSTS) في بيئة الإنتاج
import sys as _sys
# يتفعّل بس لو الـ subcommand الفعلي هو `test` (مش لو في flag value مكتوب
# فيه كلمة test) — أو الـ binary نفسه pytest.
_IS_RUNNING_TESTS = (
    (len(_sys.argv) > 1 and _sys.argv[1] == 'test')
    or 'pytest' in _sys.argv[0]
)

if not DEBUG and not _IS_RUNNING_TESTS:
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    # 🔒 تحويل HTTP→HTTPS بيتم على مستوى Caddy (Automatic HTTPS) عند الحافة،
    # فمفيش داعي لإعادة توجيه SSL من Django. تفعيله من Django خطير: لو الـ
    # بروكسي ما بعتش X-Forwarded-Proto موثوق، Django بيعمل redirect من https
    # لـ https بلا نهاية → "too many redirects" ويقع الموقع بالكامل.
    # لذلك بنطفيه افتراضياً، وبنتجاهل عمداً المتغيّر القديم SECURE_SSL_REDIRECT
    # في .env عشان قيمة قديمة True ما ترجّعش الـ loop بعد النشر. للتفعيل في
    # بيئة بلا Caddy فقط: اضبط FORCE_DJANGO_SSL_REDIRECT=True.
    SECURE_SSL_REDIRECT = env.bool('FORCE_DJANGO_SSL_REDIRECT', default=False)

# 🚧 منع إغراق السيرفر بالملفات الضخمة غير المصرح بها (حماية الرامات من الـ Overload)
# 25 MB — يدعم رفع base64 لصور AI Studio (FLUX.1-schnell عبر Together AI، ~10-15 MB).
DATA_UPLOAD_MAX_MEMORY_SIZE = 26214400   # 25 MB
FILE_UPLOAD_MAX_MEMORY_SIZE = 26214400   # 25 MB
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000     # AI Studio forms have many fields

# =====================================================================
# 🚀 محرك التطبيقات المعزول (Multi-Tenant Architecture)
# =====================================================================
SHARED_APPS = (
    'daphne',          # ⚡ محرك الاتصالات الحية
    'django_tenants',
    'clients',         # 👑 إدارة الإمبراطورية السحابية والمزادات المركزية
    'django.contrib.sitemaps',  # 🔎 sitemap.xml (erp_core/seo.py)
    'blog', 'robot_store',  # 📝 مقالات SEO (/blog/) + 🤖 متجر الروبوتات (/robots/)
    'tenancy',         # 🏛️ SaaS tenant lifecycle, plans, entitlements (Wave 2 Phase 2A — services only; models still live in clients)
    'marketplace_b2b', # 🛒 B2B parts marketplace, blind bidding, escrow (Wave 2 Phase 2A — services + tests; models still live in clients)
    'design_store',    # 🎨 AI design store: chat + persistence + brand profile (Wave 2 Phase 2A — services + tests; models still live in clients)
    'billing',         # 💳 Payment gateway (Paymob), manual receipts (Wave 2 Phase 2A — services + tests; models still live in clients)
    'marketplace_c2c', # 🤝 C2C marketplace: tenders, disputes, trust/KYC (Wave 2 Phase 2A — services + tests; models still live in clients)
    'support',         # 🎧 Tickets, live chat business-hours gate (Wave 2 Phase 2A — services only; models still live in clients)
    'workshop',        # 🚗 Automotive vertical: OBD ingest, predictive maintenance (Wave 2 Phase 2A — services + tests; models still live in inventory)
    # 🔧 NOTE: bmw_ecu lives in TENANT_APPS (below) — it owns its own per-workshop
    # tables (ECU sessions, fee charges, wizard state) and MUST be isolated per schema.

    'jazzmin',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # 🛠️ أدوات الـ Enterprise السحابية والمراقبة اللحظية
    'channels',        
    'rest_framework',  
    'rest_framework_simplejwt', 
    'rest_framework_simplejwt.token_blacklist', 
    'corsheaders',     
    'storages',        
    'axes',            
    'simple_history',  
    'django_celery_beat',

    # 🧬 Smart Diagnostics — Shared catalog (DTC codes, VIN decode cache, API cost rates)
    # نواة معرفة عامة بين كل الـ tenants عشان نـ amortize الـ external API cost
    'diagnostics_catalog',
    'ai_rooms',        # 🧠 Hub موحد للـ 3 غرف الذكية + Conversation history backbone (SHARED — public schema)

    # 💬 Messenger Bot — Facebook webhook + Gemini RAG. SHARED because Meta calls
    # the public domain, not any tenant subdomain; the bot's knowledge base
    # (SystemUpdate / ConversationLog) is global, not per-tenant.
    'messenger_bot',

    # 💬 Omnichannel AI Automation (subscription add-on). SHARED because Meta
    # delivers every tenant's WhatsApp/Messenger webhook to the public domain —
    # the routing table (phone_number_id / page_id → tenant) must be queryable
    # before any schema is active. Tenant inventory/prices are read per-schema
    # inside the Celery task. BYOK: each tenant uses their own Meta app + billing.
    'omnichannel',

    # 📣 Social Studio — AI Marketing Autopilot (subscription add-on). SHARED for
    # the same reason as omnichannel: the publisher / insight-sync / learning beat
    # jobs sweep due work across every tenant in one query, before any schema is
    # active. BYOK: each tenant publishes/advertises with their own Meta page +
    # ad account, so all ad spend is billed to the tenant by Meta directly.
    'social_ads',

    # 🖨️ سوق المطابع — حسابات المطابع (مجاني) والعملاء بالإيميل، منتجات وعروض وبروفات.
    # SHARED لأنه سوق واحد لكل المطابع على الدومين الرئيسي.
    'print_market',

    # 🔌 وصلة Claude (MCP) — /mcp/ على الدومين الرئيسي بس، محمية بـ OAuth (حساب السوبر أدمن).
    'claude_connector',
)

TENANT_APPS = (
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    # 🛡️ sessions intentionally NOT here — kept only in SHARED_APPS (public schema)
    # so the session cookie shared across tenant subdomains via SESSION_COOKIE_DOMAIN
    # resolves to the same session row regardless of which tenant's schema is active.
    # Having it in TENANT_APPS created per-tenant django_session tables, which caused
    # login (written to public) and refresh (looked up in tenant schema) to mismatch.
    'django.contrib.messages',
    'inventory',       # 🏎️ النواة التشغيلية للورش (قطاع السيارات)
    'printing',        # 🎨 النواة التشغيلية للمطابع (قطاع الطباعة والتصميم)
    'hr',              # 👥 الموارد البشرية المؤتمتة (حضور/رواتب/سلف/تصميم)
    'smart_diagnostics',  # 🔧 Mousstec Smart Diagnostics & Telematics (Premium SaaS)
    'repair_atlas',    # 🔧 أطلس الإصلاح والضفائر — Repair coach (disassembly/install/wiring) + Vision feedback
    'bmw_ecu',         # 🔧 BMW/Mini ECU subsystem — DoIP/UDS/ISN + 450 EGP pay-per-success ledger (per-workshop tables)
    'robot',           # 🤖 Physical edge-agent (Arduino Mega + ESP32 + ESP32-CAM) — vision POS, face access, voice assistant
    'import_export',
    'mobile_api',      # 📱 Mobile REST API لتطبيقات الأندرويد و iOS (Flutter)
    # 🔑 توكنات JWT لازم تتخزّن جوه schema الشركة: جدول outstandingtoken مربوط
    #    بـ auth_user، ومستخدمين الشركة في الـ schema بتاعها مش في public —
    #    من غيره أي login من تطبيق الموبايل كان بيقع (ForeignKeyViolation).
    'rest_framework_simplejwt.token_blacklist',
    'rest_framework',
    'simple_history',
    'axes',
)

INSTALLED_APPS = list(SHARED_APPS) + [app for app in TENANT_APPS if app not in SHARED_APPS]

TENANT_MODEL = 'clients.Client'
TENANT_DOMAIN_MODEL = 'clients.Domain'
# ⚡ قالب schema متهاجر — الشركة الجديدة بتتنسخ منه (ثانيتين) بدل كل المهاجرات (~٥٠ ثانية).
#    فاضي = التأسيس العادي. بيتحدّث في النشر بـ `manage.py refresh_tenant_template`.
TENANT_TEMPLATE_SCHEMA = env.str('TENANT_TEMPLATE_SCHEMA', 'tenant_template')

# =====================================================================
# ⚙️ العمليات الوسيطة وحراس المرور (Middleware Matrix)
# =====================================================================
MIDDLEWARE = [
    'erp_core.healthz.HealthzMiddleware',                 # 💓 /healthz/ — قبل أي حاجة (Docker/النشر/المراقبة)
    'erp_core.ip_block.BlockedIPMiddleware',              # 🛡️ IP محظور من «مركز الأمان» ⇒ 403 (بيعدّي لو حصل أي خطأ)
    'erp_core.middleware.CaddyTLSCheckMiddleware',        # -1. فحص شهادات Caddy (لازم أول واحد قبل أي tenant/redirect)
    'clients.services.attribution.AttributionMiddleware',  # 📣 مصدر الإعلان (utm/fbclid) ⇒ كوكي — قبل البوابات عشان auto./print. كمان
    'erp_core.middleware.IndustryPortalMiddleware',       # 0. بوابات القطاعات (auto.*/print.*) قبل عزل الـ Schema
    'django_tenants.middleware.main.TenantMainMiddleware', # 1. عزل الـ Schema أولاً
    'tenancy.middleware.quota.TenantQuotaMiddleware',     # 2. حارس الباقات الديناميكي (Wave 2 Phase 2A — moved from clients/)
    'erp_core.middleware.TenantTimezoneMiddleware',       # 🕰️ توقيت دولة الشركة (دبي/القاهرة…) للطلب كله
    'erp_core.middleware.IndustryRoutingMiddleware',      # 3. عزل القطاعات (سيارات ↔ طباعة)
    'erp_core.middleware.ModuleSwitchMiddleware',         # 🧩 موديول مقفول من لوحة المالك ⇒ 404

    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware', 
    'corsheaders.middleware.CorsMiddleware',      
    # 🛡️ بديل SessionMiddleware: صفّ جلسة مفقود في الداتابيز بيتعاد إنشاؤه
    # بدل ما يطلّع للمستخدم صفحة "Bad Request (400)" (شوف الكلاس للتفاصيل).
    'erp_core.middleware.ResilientSessionMiddleware',
    'django.middleware.locale.LocaleMiddleware', 
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'erp_core.marketplace_csrf.MarketplaceOriginCheckMiddleware',  # 🛡️ CSRF لعملاء السوق (Origin = نفس الـ host)
    'erp_core.middleware.CSRFCookieCleanupMiddleware',  # تنظيف كوكيز CSRF القديمة
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'erp_core.middleware.ActiveBranchMiddleware',        # 🏢 الفرع النشط للموظف متعدد الفروع
    'erp_core.middleware.ReadOnlyRoleMiddleware',        # 🔒 دور «مراجع / عرض فقط» مايعدّلش بيانات
    'django.contrib.messages.middleware.MessageMiddleware',
    'erp_core.middleware.PlatformOwnerMFAMiddleware',    # 🔐 التحقق بخطوتين لحسابات المنصة (الدومين الرئيسي)
    'claude_connector.middleware.AgentInboxOnlyMiddleware',  # 📨 حساب الوكيل (instinct) مايشوفش غير /agent-inbox/
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'erp_core.middleware.SecurityHeadersMiddleware',       # 🛡️ CSP (آمنة) + Permissions-Policy
    'simple_history.middleware.HistoryRequestMiddleware',
    'axes.middleware.AxesMiddleware',                     # 3. صد هجمات التخمين السيبرانية
    'erp_core.middleware.AuditIPMiddleware',              # 4. تسجيل IP المستخدم لسجل المراجعة
    'erp_core.middleware.PWAInjectorMiddleware',          # 🔌 حقن PWA bootstrap في كل صفحة HTML
    'erp_core.seo.SeoMiddleware',                         # 🔎 canonical + Open Graph للصفحات العامة، noindex للخاصة والشركات
    'erp_core.middleware.AttendanceReminderMiddleware',   # 👋 زرار سجّل حضورك للموظفين
    'hr.middleware.AttendanceGateMiddleware',             # 🚪 إجبار tech/engineer على تسجيل الحضور قبل الدخول للورشة
    'clients.middleware_impersonation.ImpersonationBannerMiddleware',  # 🎭 God Mode banner
    'erp_core.middleware.VisitorTrackingMiddleware',       # 5. تتبع الزوار للسوبر أدمن
    'erp_core.middleware.ScreenRecordingMiddleware',       # 🎥 تسجيل شاشة جلسات الشركات (rrweb) للدعم
    'erp_core.middleware.TenantOnlyOnPublicMiddleware',    # 🧭 صفحة شركة على الدومين الرئيسي = 404 مش 500
    'clients.middleware_error_tracker.ErrorTrackingMiddleware',  # 🚨 6. مركز رصد الأخطاء (يكتب في public schema)
]

AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'clients.backends.CaseInsensitiveEmailBackend',
]

# 🛡️ Password policy — كان مش معرّف خالص، فـ validate_password كانت تمرّ على
# أي قيمة (حتى "1"). signup/recovery/change_password كلهم بيستدعوا
# validate_password، فلازم الـ validators المعيارية هنا.
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

ROOT_URLCONF = 'erp_core.urls'
PUBLIC_SCHEMA_URLCONF = 'erp_core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'erp_core.context_processors.tenant_context',
                'erp_core.context_processors.platform_modules',
                'erp_core.context_processors.marketing',
                'erp_core.context_processors.payment_handles',
            ],
            # 🔢 |amount / |num / |compact في كل القوالب (عرض الأرقام 1,848,400.00)
            # + |unlocalize لأي رقم بيتطبع جوه JavaScript (scripts/lint_templates.py بيفرضه)
            'builtins': ['clients.templatetags.numfmt', 'django.templatetags.l10n'],
        },
    },
]

WSGI_APPLICATION = 'erp_core.wsgi.application'
ASGI_APPLICATION = 'erp_core.asgi.application'

# =====================================================================
# 📡 محرك الاتصالات اللحظية (WebSockets Channel Layers)
# =====================================================================
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [env('REDIS_URL', default='redis://127.0.0.1:6379/1')],
            "capacity": 1500, 
            "expiry": 10,
        },
    },
}

DATABASE_ROUTERS = (
    'django_tenants.routers.TenantSyncRouter',
)

# =====================================================================
# 📊 قاعدة البيانات (High-Performance PostgreSQL Routing)
# =====================================================================
DATABASES = {
    'default': env.db('DATABASE_URL', default='postgres://postgres:123@localhost:5432/erp_db')
}
DATABASES['default']['ENGINE'] = 'django_tenants.postgresql_backend'
# 🐛 [FIX]: الموقع كله وقع بـ «FATAL: sorry, too many clients already». الويب شغال على daphne (ASGI)
#    وجانجو تحت ASGI بيشغّل كل طلب في thread مختلف — مع CONN_MAX_AGE > 0 كل thread بيسيب
#    اتصاله مفتوح بعد ما يخلص (ومحدش بيقفله)، فالاتصالات بتتراكم مع الزحمة لحد سقف Postgres (200)
#    وكل صفحة تطلّع 500. توثيق جانجو: الاتصالات الدائمة ماتنفعش مع ASGI.
#    ⇒ الافتراضي 0 (اتصال لكل طلب ويتقفل بعده). Celery (worker/beat) threads ثابتة فممكن يرجع 60
#    من docker-compose، والويب مقفول على 0 هناك حتى لو .env فيه قيمة تانية.
DATABASES['default']['CONN_MAX_AGE'] = env.int('CONN_MAX_AGE', default=0)
DATABASES['default']['CONN_HEALTH_CHECKS'] = True
# ⚡ مهاجرات الشركات بالتوازي وقت النشر (migrate_schemas --executor=multiprocessing): مع مئات
#    الشركات المهاجرات شركة ورا شركة كانت هتقفل الموقع وقت طويل. كل عملية بتفتح اتصال واحد
#    بقاعدة البيانات — خليها أقل من max_connections بكتير.
TENANT_MULTIPROCESSING_MAX_PROCESSES = env.int('MIGRATE_PROCESSES', default=4)
TENANT_MULTIPROCESSING_CHUNKS = env.int('MIGRATE_CHUNKS', default=4)
DATABASES['default']['OPTIONS'] = {
    'connect_timeout': 10,          # timeout لمنع انتظار اتصال ميت
    'options': '-c statement_timeout=30000',  # 30 ثانية max لأي query
}

# =====================================================================
# ⚡ الكيش الصاروخي المزدوج (Two-Tier Caching - Failover Enabled)
# =====================================================================
def tenant_key_func(key, key_prefix, version):
    from django.db import connection
    return f"{connection.schema_name}:{key_prefix}:{version}:{key}"

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env('REDIS_URL', default='redis://127.0.0.1:6379/1'),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "IGNORE_EXCEPTIONS": True, # 🚀 ابتكار: التحول التلقائي الآمن للـ Failover عند سقوط Redis
            "CONNECTION_POOL_KWARGS": {"max_connections": 50, "retry_on_timeout": True},
            "SOCKET_CONNECT_TIMEOUT": 5,
            "SOCKET_TIMEOUT": 5
        },
        "KEY_FUNCTION": "erp_core.settings.tenant_key_func", 
    },
    "local_tier": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "mousstec-local-cache",
        "KEY_FUNCTION": "erp_core.settings.tenant_key_func",
    }
}
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"  # fallback للداتابيز لو Redis وقع
SESSION_CACHE_ALIAS = "default"

# =====================================================================
# 🌍 التدويل والتوقيت المحاسبي (Localization & Accounting Sync)
# =====================================================================
LANGUAGE_CODE = 'ar'  
TIME_ZONE = 'Africa/Cairo'
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True 

LANGUAGES = [('ar', _('Arabic')), ('en', _('English'))]
LOCALE_PATHS = [BASE_DIR / 'locale']
# 🔢 العشري بنقطة في العربي (erp_core/formats/ar/formats.py)
FORMAT_MODULE_PATH = ['erp_core.formats']

# =====================================================================
# 📁 إدارة الأصول الرقمية والتخزين السحابي (Cloud Storage Stack)
# =====================================================================
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
# 🐛 [FIX]: Django 5.1 شال STATICFILES_STORAGE/DEFAULT_FILE_STORAGE — بقوا STORAGES
# (لو اتسابوا كانوا بيتجاهلوا بصمت: الـ static من غير hashing والـ S3 مايشتغلش).
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}
# 🧪 مشغّل الاختبارات: بيقفل اتصالات threads الـ WebSocket قبل مسح قاعدة الاختبار
TEST_RUNNER = 'erp_core.test_runner.ERPTestRunner'
if _IS_RUNNING_TESTS:
    # الاختبارات (وCI) مابتعملش collectstatic — الـ manifest مش موجود فأي صفحة
    # فيها {% static %} كانت بتقع «Missing staticfiles manifest entry».
    STORAGES['staticfiles'] = {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}
def _whitenoise_font_cors(headers, path, url):
    """🎥 إعادة تسجيل الشاشة بتتعرض على دومين المنصة والخطوط جاية من دومين الشركة —
    من غير الهيدر ده المتصفح بيمنعها والأيقونات بتختفي. الخطوط ملفات عامة أصلاً."""
    if path.endswith(('.woff2', '.woff', '.ttf', '.otf', '.eot')):
        headers['Access-Control-Allow-Origin'] = '*'


WHITENOISE_ADD_HEADERS_FUNCTION = _whitenoise_font_cors
WHITENOISE_MAX_AGE = 31536000  # Cache static files for 1 year (hashed filenames) 

USE_S3 = env.bool('USE_S3', default=False)
if USE_S3:
    AWS_ACCESS_KEY_ID = env('AWS_ACCESS_KEY_ID')
    AWS_SECRET_ACCESS_KEY = env('AWS_SECRET_ACCESS_KEY')
    AWS_STORAGE_BUCKET_NAME = env('AWS_STORAGE_BUCKET_NAME')
    AWS_S3_REGION_NAME = env('AWS_S3_REGION_NAME', default='eu-central-1')
    AWS_S3_CUSTOM_DOMAIN = f'{AWS_STORAGE_BUCKET_NAME}.s3.amazonaws.com'
    STORAGES['default'] = {'BACKEND': 'storages.backends.s3boto3.S3Boto3Storage'}
    MEDIA_URL = f'https://{AWS_S3_CUSTOM_DOMAIN}/media/'
    
    # 🚀 ابتكار أمني: روابط مشفرة مؤقتة ذاتية الانتهاء لحماية رخص ومستندات السيارات من التسريب
    AWS_S3_OBJECT_PARAMETERS = {'CacheControl': 'max-age=86400'}
    AWS_QUERYSTRING_AUTH = True
    AWS_QUERYSTRING_EXPIRE = 3600 
    AWS_DEFAULT_ACL = None
else:
    MEDIA_URL = '/media/'
    MEDIA_ROOT = BASE_DIR / 'media'
    # TenantFileSystemStorage available at erp_core.storage_backends
    # but not activated by default to avoid breaking existing file paths.
    # Enable per-model via: image = ImageField(storage=TenantFileSystemStorage())

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
# 🔗 Django 5.x: لينك من غير scheme في فورم يبقى https (السلوك الافتراضي في Django 6)
FORMS_URLFIELD_ASSUME_HTTPS = True

# =====================================================================
# 📧 محرك الاتصالات والمفاتيح السيادية للبوتات (AI Agents & Gateways)
# =====================================================================
# 📧 قابل للتبديل: SMTP افتراضياً، أو Brevo API (لتخطّي حظر SMTP على DigitalOcean)
EMAIL_BACKEND = env('EMAIL_BACKEND', default='django.core.mail.backends.smtp.EmailBackend')
BREVO_API_KEY = env('BREVO_API_KEY', default='')
EMAIL_HOST = env('EMAIL_HOST', default='')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_USE_TLS = env.bool('EMAIL_USE_TLS', default=True)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
# ⏱️ سقف زمني لأي إرسال SMTP — منافذ SMTP محظورة على أغلب السحابات فبتعلّق
# الاتصال دقايق وتوقّع الطلب (ERR_CONNECTION_CLOSED). 10 ثوانٍ كافية ومانعة للتعليق.
EMAIL_TIMEOUT = env.int('EMAIL_TIMEOUT', default=10)
# 🚨 تنبيهات التشغيل (هارد/ذاكرة/داتابيز/نسخ احتياطي) — فاضي ⇒ إيميلات الـ superusers
OPS_ALERT_EMAILS = env('OPS_ALERT_EMAILS', default='')
OPS_ALERT_REPEAT_HOURS = env.int('OPS_ALERT_REPEAT_HOURS', default=6)
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='noreply@mousstec.com')
# ✉️ تأكيد إيميل صاحب الشركة الجديدة (clients/services/email_verification.py):
#    auto = إجباري لو الإرسال متظبط (Brevo/SMTP)، وإلا الرابط بيظهر على الشاشة
#    required = إجباري دايماً | off = الرابط على الشاشة دايماً
SIGNUP_EMAIL_VERIFICATION = env.str('SIGNUP_EMAIL_VERIFICATION', 'auto')

# 📨 صندوق دعم المالك — مخفي من الواجهة، يستقبل تذاكر Help Form
SUPPORT_INBOX_EMAIL = env('SUPPORT_INBOX_EMAIL', default='sa3eedmohamed@hotmail.com')
# 🛍️ إشعار طلبات أسعار الكتالوج — لو فاضي بيستخدم إيميل/واتساب الدعم
CATALOG_NOTIFY_EMAIL = env('CATALOG_NOTIFY_EMAIL', default='')
CATALOG_NOTIFY_WHATSAPP = os.getenv('CATALOG_NOTIFY_WHATSAPP', '')
# 🏪 عرض إطلاق في صفحة «اعرض منتجاتك» للتجار — فاضي ⇒ مابيظهرش. صاحب المنصة مسؤول يلتزم بيه.
# None ⇒ النص الافتراضي المترجم؛ «off» ⇒ مخفي؛ أي نص تاني بيظهر زي ما هو.
MARKETPLACE_MERCHANT_OFFER = os.getenv('MARKETPLACE_MERCHANT_OFFER')

# 🤖 بوت التصليح (clients/services/autofix.py + .github/workflows/autofix.yml):
#    عطل 500 جديد ⇒ GitHub Actions ⇒ Claude يكتب التصليح واختبار ويفتح PR (من غير نشر).
#    مقفول لحد ما AUTOFIX_GITHUB_TOKEN يتحط (fine-grained token: Contents = Read and write على الريبو).
AUTOFIX_GITHUB_TOKEN = env('AUTOFIX_GITHUB_TOKEN', default='')
AUTOFIX_GITHUB_REPO = env('AUTOFIX_GITHUB_REPO', default='saeedmohamed248-dev/mousstec')
AUTOFIX_DAILY_LIMIT = env.int('AUTOFIX_DAILY_LIMIT', default=5)

TECDOC_API_KEY = env('TECDOC_API_KEY', default='')
ALLDATA_ENDPOINT = env('ALLDATA_ENDPOINT', default='')

ENABLE_AI_PREDICTIONS = env.bool('ENABLE_AI_PREDICTIONS', default=True)
AI_MODEL_ENDPOINT = env.str('AI_MODEL_ENDPOINT', 'https://generativelanguage.googleapis.com/')
AI_VISION_API_KEY = env.str('AI_VISION_API_KEY', '')

# 🧹 [tech-debt cleanup 2026-06-05]: الـ AI Studio انتقل بالكامل لـ FLUX.1-schnell عبر Together AI
# (شوف TOGETHER_API_KEY أدناه + erp_core/ai/printing_copilot.generate_design_image).
# OPENAI_API_KEY رجع للروبوت بس: مخ احتياطي لما Gemini يبقى زحمة (robot/llm.py، gpt-4o-mini).
OPENAI_API_KEY = env.str('OPENAI_API_KEY', '')

# =====================================================================
# 🧠 Cognitive Advisor Agent (Gemini Two-Stage Pipeline)
# =====================================================================
# المفتاح الأساسي للمستشار الذكي. لو فاضي يستخدم AI_VISION_API_KEY كـ fallback
# عشان نتجنب تكرار المفاتيح في .env
GEMINI_API_KEY = env.str('GEMINI_API_KEY', '') or AI_VISION_API_KEY
ROBOT_AGENT = env.bool('ROBOT_AGENT', True) and not _IS_RUNNING_TESTS  # 🤖 «المخ بأدوات» (robot/agent.py)
GEMINI_REFINER_MODEL = env.str('GEMINI_REFINER_MODEL', 'gemini-2.0-flash')
GEMINI_REASONING_MODEL = env.str('GEMINI_REASONING_MODEL', 'gemini-2.5-flash')

# =====================================================================
# 💬 Mousstec Messenger Bot (Facebook Page → Gemini RAG)
# =====================================================================
MESSENGER_VERIFY_TOKEN = env.str('MESSENGER_VERIFY_TOKEN', 'mousstec_secure_bot_token_2026')
FB_PAGE_ACCESS_TOKEN = env.str('FB_PAGE_ACCESS_TOKEN', '')
MESSENGER_GEMINI_MODEL = env.str('MESSENGER_GEMINI_MODEL', '') or None
MESSENGER_VECTOR_STORE_PATH = env.str(
    'MESSENGER_VECTOR_STORE_PATH',
    str(BASE_DIR / 'media' / 'messenger_bot' / 'kb.pkl'),
)

# =====================================================================
# 💬 Omnichannel AI Automation add-on (per-tenant WhatsApp + Messenger, BYOK)
# =====================================================================
# Platform-level Webhook verify token — this is the token Mouss Tec hands each
# tenant to paste into their Meta app's webhook config. Tenants may instead set
# their own per-tenant token (TenantChannelConfig.webhook_verify_token).
OMNICHANNEL_VERIFY_TOKEN = env.str('OMNICHANNEL_VERIFY_TOKEN', 'mousstec_omnichannel_verify_2026')
# Meta Graph API version used for all outbound sends.
META_GRAPH_VERSION = env.str('META_GRAPH_VERSION', 'v19.0')
# Dedicated Fernet key (Fernet.generate_key()) encrypting tenant Meta tokens.
# Falls back to OBD_DEVICE_SECRET_KEK, then a SECRET_KEY-derived key (dev only).
OMNICHANNEL_SECRET_KEK = env.str('OMNICHANNEL_SECRET_KEK', '')
# Default Gemini model for the platform (fallback) LLM provider.
# Empty → the code default `gemini-flash-latest` (always the current stable Flash).
OMNICHANNEL_GEMINI_MODEL = env.str('OMNICHANNEL_GEMINI_MODEL', '') or None
# Region-aware monthly subscription price for the add-on (displayed + billed
# from the tenant wallet in the tenant's own currency).
OMNICHANNEL_PRICE_EGP = env.str('OMNICHANNEL_PRICE_EGP', '250')
OMNICHANNEL_PRICE_AED = env.str('OMNICHANNEL_PRICE_AED', '25')
# Additional-numbers packages (extra 2 / extra 4 numbers) monthly price per region.
OMNICHANNEL_NUMBERS2_EGP = env.str('OMNICHANNEL_NUMBERS2_EGP', '450')
OMNICHANNEL_NUMBERS4_EGP = env.str('OMNICHANNEL_NUMBERS4_EGP', '850')
OMNICHANNEL_NUMBERS2_AED = env.str('OMNICHANNEL_NUMBERS2_AED', '45')
OMNICHANNEL_NUMBERS4_AED = env.str('OMNICHANNEL_NUMBERS4_AED', '85')

# =====================================================================
# 📣 Social Studio — AI Marketing Autopilot add-on (Facebook + Instagram, BYOK)
# =====================================================================
# Region-aware monthly subscription price (billed from the tenant wallet or via
# Paymob, in the tenant's own currency). Meta ad spend is billed by Meta to the
# tenant's own ad account (BYOK) — Mouss Tec only charges this flat fee.
SOCIAL_ADS_PRICE_EGP = env.str('SOCIAL_ADS_PRICE_EGP', '250')
SOCIAL_ADS_PRICE_AED = env.str('SOCIAL_ADS_PRICE_AED', '25')
# Dotted path to an image-generation callable `fn(config, prompt) -> url`, called
# lazily at publish time to attach a generated image to each post (enables
# Instagram publishing + richer Facebook posts). Defaults to the built-in hook
# that reuses the premium FLUX/Ideogram pipeline (erp_core.ai.printing_copilot).
# Set to '' to disable → posts publish as text on Facebook only.
SOCIAL_ADS_IMAGE_HOOK = env.str(
    'SOCIAL_ADS_IMAGE_HOOK', 'social_ads.services.image_gen.generate_social_image'
) or None
# Base URL used to absolutize a relative storage path when the media backend is
# local (no S3). Defaults to https://<BASE_DOMAIN>. Meta must be able to fetch it.
SOCIAL_ADS_PUBLIC_BASE_URL = env.str('SOCIAL_ADS_PUBLIC_BASE_URL', '')
# Secrets (page token / app secret / BYO LLM key) reuse OMNICHANNEL_SECRET_KEK.
# The content generator reuses OMNICHANNEL_GEMINI_MODEL + GEMINI_API_KEY.

# =====================================================================
# 🎨 Premium AI Printing Copilot (Flux.1 via Together AI / Replicate)
# =====================================================================
# هتستخدم في Phase 2 (مولد الصور الفخم) — مهيأة هنا عشان متبقاش طلبات تعديل لاحقة
TOGETHER_API_KEY = env.str('TOGETHER_API_KEY', '')
TOGETHER_LLM_MODEL = env.str('TOGETHER_LLM_MODEL', 'meta-llama/Llama-3.3-70B-Instruct-Turbo')
# 💸 تقدير تكلفة الذكاء الاصطناعي في صفحة «تكلفة الذكاء الاصطناعي» (لوحة المالك) — دولار لكل مليون
#    توكن (دخل+خرج) لكل مزوّد، ودولار لكل صورة مولّدة. حدّثهم من فواتير المزوّدين الفعلية.
AI_COST_USD_PER_MTOK = {
    'together': env.float('AI_COST_TOGETHER_USD_PER_MTOK', default=0.88),
    'gemini': env.float('AI_COST_GEMINI_USD_PER_MTOK', default=0.30),
}   # جيميناي بسعر كل موديل (داخل/خارج): clients/services/ai_cost.py — يتغيّر بـ AI_COST_GEMINI_MODELS هنا لو حبيت
AI_COST_USD_PER_IMAGE = env.float('AI_COST_USD_PER_IMAGE', default=0.04)
AI_COST_USD_TO_EGP = env.float('AI_COST_USD_TO_EGP', default=55.0)
# ⚠️ FLUX.1-schnell-Free was retired from serverless tier in 2026-05.
# Default = paid serverless `FLUX.1-schnell` (~$0.003/img). Override per-env.
# 🎨 Default = FLUX.1-dev (28 steps, ~$0.025/img) — cinema-quality details + accurate
# typography. schnell (4 steps, ~$0.003/img) is faster but renders text poorly which
# wrecks Arabic/English layouts. Override via .env only if you specifically need speed-over-quality.
TOGETHER_FLUX_MODEL = env.str('TOGETHER_FLUX_MODEL', 'black-forest-labs/FLUX.1-dev')
REPLICATE_API_TOKEN = env.str('REPLICATE_API_TOKEN', '')
FLUX_MODEL_PROVIDER = env.str('FLUX_MODEL_PROVIDER', 'together')  # 'together' | 'replicate'

# =====================================================================
# 🅰️ Ideogram v3 — Text-rendering engine (preferred for documents/logos/signage)
# =====================================================================
# Ideogram renders in-image text (especially Arabic/RTL) with ~95% accuracy
# vs FLUX's ~20%. Used as the engine of choice for:
#   • Business cards / invoices / certificates / menus  (category=document)
#   • Logos / wordmarks                                  (category=logo)
#   • Posters / banners / billboards                     (category=signage)
#   • Social posts with captions                         (category=social_post)
#
# FLUX-dev still handles photo-realistic product mockups (apparel, footwear,
# furniture, electronics, ...) — better photorealism, and text needs are
# handled via PIL post-overlay.
#
# Get a key: https://ideogram.ai/manage-api  (~$0.008/image on Quality tier)
# If unset, the smart router falls back to FLUX for all categories.
IDEOGRAM_API_KEY = env.str('IDEOGRAM_API_KEY', '')

# =====================================================================
# 🔍 Quality Gate — Vision-based verification of generated designs
# =====================================================================
# لما يكون True (default)، كل صورة مولّدة تتفحص بـ Llama Vision قبل ما
# تتعرض للعميل. لو الـ verdict = "needs_regen" أو "critical_fail"، السيستم
# يعمل auto-regenerate مرة واحدة بـ prompt augmented بالـ correction.
# Cost impact: +1 vision call (~$0.002) لكل توليد + احتمالية image call تانية.
# Quality impact: يلغي 90%+ من الـ "wrong output reaching customer" scenarios.
# Disable للـ load testing أو لو الـ Together API budget محدود جداً.
DESIGN_QUALITY_GATE_ENABLED = env.bool('DESIGN_QUALITY_GATE_ENABLED', default=True)

# 💬 Conversational Design Builder (Phase N) — feature flag + limits.
# الـ flag = False افتراضياً عشان نـ deploy الكود بدون ما نـ expose الـ UI.
# لو الـ flag = False → الـ endpoints بترجع 404 (مش 503) عشان مفيش signal للـ probing.
DESIGN_CHAT_ENABLED = env.bool('DESIGN_CHAT_ENABLED', default=True)
# Advisory lock duration per turn — يمنع double-tap race على نفس المحادثة.
DESIGN_CHAT_LOCK_TIMEOUT_SECONDS = env.int('DESIGN_CHAT_LOCK_TIMEOUT_SECONDS', 60)
# Per-conversation hard limits — يحمي balance من runaway sessions.
DESIGN_CHAT_MAX_TURNS = env.int('DESIGN_CHAT_MAX_TURNS', 30)
DESIGN_CHAT_MAX_IMAGES = env.int('DESIGN_CHAT_MAX_IMAGES', 8)
DESIGN_CHAT_IDLE_MINUTES = env.int('DESIGN_CHAT_IDLE_MINUTES', 60)
# 🛡️ [Anti-abuse 2026-06-11]: حدود لمنع farming الـ design-chat.
# عميل بدون باقة كان يقدر يفتح 50 محادثة × 8 صور = 400 صورة Kontext مجانية
# (~$12 خسارة على provider quota). دلوقتي:
#   - max 3 محادثات نشطة في نفس الوقت
#   - max 10 صور/يوم لكل عميل عبر كل المحادثات
DESIGN_CHAT_MAX_ACTIVE_PER_CUSTOMER = env.int('DESIGN_CHAT_MAX_ACTIVE_PER_CUSTOMER', 3)
DESIGN_CHAT_DAILY_IMAGE_CAP = env.int('DESIGN_CHAT_DAILY_IMAGE_CAP', 10)

# 🛡️ Daily kill-switch لكل توليد design-store. لو 0 = معطّل.
# للحماية الطارئة لو حصل abuse غير متوقع؛ شغّله بـ env var وقت الأزمات.
DAILY_GLOBAL_IMAGE_CAP = env.int('DAILY_GLOBAL_IMAGE_CAP', 0)

# 🛡️ HMAC secret for webhook signature verification.
# universal_webhook_multiplexer يستخدم WEBHOOK_HMAC_SECRET أساسياً ويـ fall back
# على PAYMOB_HMAC_SECRET لو الإعداد الموجود حالياً للـ Paymob فقط.
WEBHOOK_HMAC_SECRET = env.str('WEBHOOK_HMAC_SECRET', '')
PAYMOB_HMAC_SECRET = env.str('PAYMOB_HMAC_SECRET', '')

# 📱 OTP Delivery Configuration
# Provider options: 'twilio' | 'vonage' | 'whatsapp_meta' | 'email' | 'console' (logs only)
OTP_DELIVERY_PROVIDER = env.str('OTP_DELIVERY_PROVIDER', 'console')
# 🧹 [tech-debt 2026-06-05]: MARKETPLACE_DEBUG_OTP removed — marketplace_verify_otp
# returned 410 Gone for months. Re-add only when OTP path is reactivated.

# Twilio
TWILIO_ACCOUNT_SID = env.str('TWILIO_ACCOUNT_SID', '')
TWILIO_AUTH_TOKEN = env.str('TWILIO_AUTH_TOKEN', '')
TWILIO_FROM_NUMBER = env.str('TWILIO_FROM_NUMBER', '')

# Vonage (Nexmo)
VONAGE_API_KEY = env.str('VONAGE_API_KEY', '')
VONAGE_API_SECRET = env.str('VONAGE_API_SECRET', '')
VONAGE_SENDER = env.str('VONAGE_SENDER', 'MoussTec')

# WhatsApp Business (Meta Cloud API)
WHATSAPP_ACCESS_TOKEN = env.str('WHATSAPP_ACCESS_TOKEN', '')
WHATSAPP_PHONE_NUMBER_ID = env.str('WHATSAPP_PHONE_NUMBER_ID', '')
WHATSAPP_OTP_TEMPLATE = env.str('WHATSAPP_OTP_TEMPLATE', 'otp_verification')
# 🔔 قالب تذكير التجديد (لازم يتوافق عليه في Meta Business — UTILITY، عربي، 4 متغيرات:
#    الشركة / الاشتراك أو التجربة / الأيام / رابط التجديد). فاضي = رسالة نصية (نافذة 24 ساعة بس).
WHATSAPP_RENEWAL_TEMPLATE = env.str('WHATSAPP_RENEWAL_TEMPLATE', '')
# 📲 قالب Meta لملخص اليوم للمالك (متغيّرات: الاسم، المبيعات، العدد، المحصّل، الخزنة، الآجل) — فاضي = رسالة نصية
WHATSAPP_DAILY_SUMMARY_TEMPLATE = env.str('WHATSAPP_DAILY_SUMMARY_TEMPLATE', '')
# 🔧 قالب Meta لتنبيه «عملاء صيانتهم مستحقة» للمالك (متغيّرات: الاسم، العدد، الرابط) — فاضي = رسالة نصية
WHATSAPP_MAINTENANCE_DIGEST_TEMPLATE = env.str('WHATSAPP_MAINTENANCE_DIGEST_TEMPLATE', '')
# 👋 قالب Meta لرسالة الترحيب بعد التسجيل (متغيّرات: الشركة، رابط الدخول) — فاضي = رسالة نصية
WHATSAPP_WELCOME_TEMPLATE = env.str('WHATSAPP_WELCOME_TEMPLATE', '')
# 📲 قالب Meta (MARKETING) لرسايل مالك المنصة الجماعية للشركات من /superadmin/whatsapp/
#    (متغيّرات: {{1}} اسم المالك، {{2}} اسم الشركة). فاضي = رسالة نصية — ومن غير قالب Meta
#    مابتوصّلش إلا للي كلّمك على رقم المنصة آخر 24 ساعة.
WHATSAPP_OUTREACH_TEMPLATE = env.str('WHATSAPP_OUTREACH_TEMPLATE', '')
WHATSAPP_OUTREACH_TEMPLATE_LANG = env.str('WHATSAPP_OUTREACH_TEMPLATE_LANG', 'ar')
# ⏳ خصم عرض «اشترك قبل ما التجربة تخلص» (آخر يومين) — صفر = تذكير من غير خصم
TRIAL_END_OFFER_PERCENT = env.int('TRIAL_END_OFFER_PERCENT', 20)

# 🔌 وصلة Claude (MCP) — claude_connector/. صاحب المنصة بيضيف https://<BASE_DOMAIN>/mcp/ في Claude
#    (Settings ← Connectors ← Add custom connector) ويسجّل دخول بحساب السوبر أدمن. مفيش secrets.
CLAUDE_CONNECTOR_ENABLED = env.bool('CLAUDE_CONNECTOR_ENABLED', default=True)
CLAUDE_CONNECTOR_BASE_URL = env.str('CLAUDE_CONNECTOR_BASE_URL', default=f'https://{BASE_DOMAIN}').rstrip('/')
# روابط الرجوع المسموحة بعد الدخول (Claude بس) — أي عميل OAuth تاني بيترفض وقت التسجيل
CLAUDE_CONNECTOR_REDIRECT_URIS = env.list('CLAUDE_CONNECTOR_REDIRECT_URIS', default=[
    'https://claude.ai/api/mcp/auth_callback',
    'https://claude.com/api/mcp/auth_callback',
])
# فاضي = أي سوبر أدمن على الدومين الرئيسي. أو اسم المستخدم/الإيميل لحسابات معيّنة بس.
CLAUDE_CONNECTOR_USERS = env.list('CLAUDE_CONNECTOR_USERS', default=[])

# 🧹 [tech-debt 2026-06-05]: حذف FEATURE_FLAGS dict + الـ 3 env vars
# (FLAG_AI_BIDDING, FLAG_OCR_INVOICE, FLAG_CRYPTO_PAYMENTS) — كانوا مُعلَنين
# من غير ما حد يقرأهم في الكود (grep أكّد 0 references). لو حد محتاج
# feature flag dynamic engine، نستخدم django-waffle أو يضيف flag مستقل
# على طريقة DESIGN_CHAT_ENABLED.

# =====================================================================
# 🎨 إعدادات JAZZMIN (تخصيص هوية Mouss Tec الفاخرة للوحة التحكم)
# =====================================================================
JAZZMIN_SETTINGS = {
    "site_title": "Mouss Tec",
    "site_header": "Mouss Tec منصة",
    "site_brand": "MOUSS TEC",
    "welcome_sign": "مرحباً بك في منصة Mouss Tec — سجل بالبريد الإلكتروني",
    # 🐛 [FIX]: Jazzmin بيكتب «Copyright © <السنة>» لوحده — كانت بتطلع «© 2026 © 2026»
    "copyright": "Mouss Tec",
    # 🔎 موديل واحد فقط في بحث الشريط العلوي — Jazzmin بيرسم مربع بحث لكل
    #    موديل، فالقايمة كانت بتطلّع 3 مربعات. البحث الشامل متعدد الكيانات
    #    موجود في لوحة الأوامر (Ctrl+K) داخل الداشبورد.
    # 🐛 [FIX]: المطابع كان عندها نفس مربع البحث بتاع قطع الغيار (inventory) — والقسم ده
    #    مقفول عليها ⇒ أي بحث من فوق = 404. موديل لكل مجال، وprinting/jazzmin_search.py
    #    بيسيب مربع واحد بس حسب مجال الشركة.
    "search_model": ["inventory.Product", "printing.PrintOrder"],
    "user_avatar": None,
    "show_sidebar": True,
    "navigation_expanded": True,
    "topmenu_links": [
        {"name": _("الرئيسية"), "url": "/", "new_window": False},
    ],
    # 🏢 تغيير المجال (الفترة التجريبية) والحذف النهائي — لمالك الشركة (superuser) بس
    "usermenu_links": [
        {"name": _("إعدادات مساحة العمل"), "url": "workspace_settings", "icon": "fas fa-building",
         "permissions": ["clients.delete_client"]},
    ],
    "icons": {
        "auth": "fas fa-users-cog",
        "auth.user": "fas fa-user",
        "auth.Group": "fas fa-users",
        "clients.Client": "fas fa-building",
        "clients.Domain": "fas fa-globe",
        "clients.GlobalB2BMarketplace": "fas fa-store",
        "clients.BlindBiddingRequest": "fas fa-gavel",
        "clients.BidOffer": "fas fa-tags",
        "clients.EscrowLedger": "fas fa-vault",
        "inventory.Branch": "fas fa-code-branch",
        "inventory.Customer": "fas fa-user-tie",
        "inventory.Vendor": "fas fa-truck",
        "inventory.Product": "fas fa-cogs",
        "inventory.ProductCategory": "fas fa-layer-group",
        "inventory.Inventory": "fas fa-boxes",
        "inventory.PurchaseInvoice": "fas fa-file-import",
        "inventory.SaleInvoice": "fas fa-file-invoice-dollar",
        "inventory.Treasury": "fas fa-coins",
        "inventory.EmployeeProfile": "fas fa-id-badge",
        "inventory.Vehicle": "fas fa-car",
        "inventory.MaintenanceContract": "fas fa-file-contract",
        "inventory.AuditLog": "fas fa-clipboard-list",
        "inventory.ChartOfAccount": "fas fa-sitemap",
        "inventory.AccountingEntry": "fas fa-book",
        "inventory.InventoryMovement": "fas fa-exchange-alt",
        "inventory.StockAlert": "fas fa-exclamation-triangle",
        "inventory.ImportSession": "fas fa-file-upload",
        # 🎨 Printing Module Icons
        "printing.PrintBranch": "fas fa-building",
        "printing.PrintCustomer": "fas fa-user-tie",
        "printing.MachineProfile": "fas fa-cog",
        "printing.Designer": "fas fa-palette",
        "printing.DesignerWorkLog": "fas fa-clipboard-check",
        "printing.PrintOrder": "fas fa-file-invoice",
        "printing.PrintJob": "fas fa-tasks",
        "printing.PrintMaterial": "fas fa-boxes",
        "printing.PrintTreasury": "fas fa-wallet",
        "printing.PrintTransaction": "fas fa-exchange-alt",
        "printing.ProductType": "fas fa-tags",
        "printing.StaffPermission": "fas fa-user-shield",
        "printing.PrintSupplier": "fas fa-truck",
        "printing.MaterialPurchase": "fas fa-file-import",
        "printing.PrintStockAdjustment": "fas fa-balance-scale",
        "printing.PrintProof": "fas fa-file-image",
        "printing.PrintCreditNote": "fas fa-receipt",
        "printing.PrintFixedAsset": "fas fa-industry",
        "printing.PrintExpenseBill": "fas fa-file-invoice-dollar",
        "printing.MaterialPurchaseReturn": "fas fa-truck-ramp-box",
        "printing.PrintTreasuryTransfer": "fas fa-right-left",
        "printing.PrintBankReconciliation": "fas fa-building-columns",
        "printing.PrintVatReturn": "fas fa-file-signature",
        "printing.PrintCheque": "fas fa-money-check",
        "printing.PrintSupplierAllocation": "fas fa-hand-holding-dollar",
        "printing.PrintPriceRule": "fas fa-tags",
        # 🔧 Smart Diagnostics Icons
        "smart_diagnostics.DiagnosticDevice": "fas fa-microchip",
        "smart_diagnostics.DiagnosticScan": "fas fa-stethoscope",
        "smart_diagnostics.FaultLog": "fas fa-exclamation-circle",
        "smart_diagnostics.LiveTelemetryFrame": "fas fa-wave-square",
        "smart_diagnostics.TestPlanExecution": "fas fa-clipboard-list",
        "smart_diagnostics.TestStepResult": "fas fa-check-double",
        "smart_diagnostics.APICallLog": "fas fa-coins",
        "diagnostics_catalog.DTCDefinition": "fas fa-book-medical",
        "diagnostics_catalog.VINDecodeCache": "fas fa-fingerprint",
        "diagnostics_catalog.DTCExternalLookupCache": "fas fa-database",
        "diagnostics_catalog.APICostRate": "fas fa-dollar-sign",
    },
    "hide_apps": ["token_blacklist", "django_celery_beat", "socialaccount", "axes"],
    "hide_models": ["auth.Group"],
    "order_with_respect_to": ["smart_diagnostics", "printing", "inventory", "auth"],
    # 🔗 Quick-access shortcuts in the sidebar
    "custom_links": {
        # 📒 الدفاتر والتقارير المحاسبية للمطابع (استحقاق)
        "printing": [
            {
                "name": _("⚡ فاتورة سريعة"),
                "url": "/printing/invoice/quick/",
                "icon": "fas fa-bolt",
                "permissions": ["printing.add_printorder"],
            },
            # 🐛 [FIX]: الروابط دي كانت ظاهرة لأي حد بيشوف الطلبات/الحركات (الاستقبال، الإنتاج، المصمم)
            #    والصفحات نفسها بقت للمحاسب والمدير بس — «تعديل الحركات المالية» عندهم هما بس.
            {
                "name": _("📈 قائمة الدخل (استحقاق)"),
                "url": "/printing/reports/profit-loss/",
                "icon": "fas fa-chart-line",
                "permissions": ["printing.change_printtransaction"],
            },
            {
                "name": _("📒 ميزان المراجعة والميزانية واليومية"),
                "url": "/printing/accounting/",
                "icon": "fas fa-book",
                "permissions": ["printing.change_printtransaction"],
            },
            {
                "name": _("⏳ أعمار الديون (عملاء وموردين)"),
                "url": "/printing/accounting/?tab=aging",
                "icon": "fas fa-hourglass-half",
                "permissions": ["printing.change_printtransaction"],
            },
            {
                "name": _("🧾 ضريبة القيمة المضافة والإقرارات"),
                "url": "/printing/accounting/?tab=vat",
                "icon": "fas fa-file-signature",
                "permissions": ["printing.change_printtransaction"],
            },
            {"name": _("🔒 إقفال الفترات المحاسبية"), "url": "/printing/accounting/?tab=periods", "icon": "fas fa-lock",
             "permissions": ["printing.change_printtransaction"]},
            {"name": _("🧾 الفاتورة الإلكترونية (ETA)"), "url": "/printing/accounting/eta/", "icon": "fas fa-receipt",
             "permissions": ["printing.change_printtransaction"]},
        ],
        # 👤 اختصار لصفحة إضافة الموظف السهلة (إيميل + دور + دعوة) بدل شاشة
        #    auth/user/add التقنية الخام — يظهر تحت قسم المصادقة في الأدمن.
        "auth": [
            {
                "name": _("👥 الموظفون والصلاحيات (الطريقة السهلة)"),
                "url": "/staff/",
                "icon": "fas fa-users",
                "permissions": ["auth.view_user"],
            },
        ],
        "smart_diagnostics": [
            {
                "name": _("📡 لوحة التحكم المباشرة"),
                "url": "/api/diagnostics/devices/",
                "icon": "fas fa-wave-square",
                "permissions": ["auth.view_user"],
            },
            {
                "name": _("🔌 أجهزة OBD المسجَّلة"),
                "url": "/api/diagnostics/devices/",
                "icon": "fas fa-microchip",
                "permissions": ["auth.view_user"],
            },
            {
                "name": _("💎 ترقية لـ Premium Diagnostics"),
                "url": "/api/diagnostics/upgrade/",
                "icon": "fas fa-crown",
                "permissions": ["auth.view_user"],
            },
        ],
    },
    "changeform_format": "horizontal_tabs",
    "language_chooser": False,
    "show_ui_builder": False,
    "related_modal_active": True,
    # 🗂️ القائمة الجانبية الذكية (نظام كروت + بحث فوري) — Mouss Tec Command Center
    "custom_css": "admin/mousstec_nav.css",
    "custom_js": "admin/mousstec_nav.js",
}

JAZZMIN_UI_TWEAKS = {
    # 🎨 هوية فاتحة احترافية موحّدة (Light Enterprise) — لون أساسي كحلي هادئ
    "theme": "flatly",
    "dark_mode_theme": None,
    "navbar_fixed": True,
    "sidebar_fixed": True,
    "sidebar": "sidebar-light-primary",
    "accent": "accent-primary",
    "navbar": "navbar-white navbar-light",
    "no_navbar_border": True,
    "body_small_text": False,
    "brand_colour": "navbar-white",
    "actions_sticky_top": True,
}

# =====================================================================
# 🔗 بروتوكولات الـ REST APIs وحماية منافذ الـ API (DRF Framework)
# =====================================================================
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        # 🏢 JWT مربوط بالشركة (توكن شركة مايفتحش شركة تانية) — erp_core/jwt_tenant.py
        'erp_core.jwt_tenant.TenantJWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50, 
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle', 
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '30/minute',  
        'user': '300/minute', 
        'marketplace_scraping': '100/hour', 
    }
}

# 🚀 ابتكار: ربط حارس الصد السيبراني (Axes) لحظر الـ Token ومخترقي الـ APIs تلقائياً
AXES_DRF_INTEGRATION = True

# 📊 تصدير Excel/CSV من الأدمن: قيمة بتبدأ بـ = + - @ ماتتنفّذش معادلة (CSV injection)
IMPORT_EXPORT_ESCAPE_FORMULAE_ON_EXPORT = True

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'TOKEN_OBTAIN_SERIALIZER': 'erp_core.jwt_tenant.TenantTokenObtainPairSerializer',
    'TOKEN_REFRESH_SERIALIZER': 'erp_core.jwt_tenant.TenantTokenRefreshSerializer',
}

# =====================================================================
# 🎛️ أتمتة طابور المهام والتوجيه الطبقي (Enterprise Celery Routing)
# =====================================================================
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://127.0.0.1:6379/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://127.0.0.1:6379/0') 
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# 🛡️ لو Redis وقع، إرسال المهمة بيفشل بسرعة بدل ما الطلب يعلّق ~20 ثانية
#    (الافتراضي: 20 محاولة إعادة اتصال بالـ result backend، ثانية بين كل واحدة)
#    — كل بيع/شراء كان بيستنى مزامنة الماركت بليس لكل صنف اتغيّر مخزونه.
CELERY_BROKER_CONNECTION_TIMEOUT = 2
CELERY_BROKER_TRANSPORT_OPTIONS = {'socket_connect_timeout': 2, 'socket_timeout': 5}
CELERY_TASK_PUBLISH_RETRY_POLICY = {
    'max_retries': 1, 'interval_start': 0, 'interval_step': 0.2, 'interval_max': 0.2,
}
CELERY_REDIS_SOCKET_CONNECT_TIMEOUT = 2
CELERY_REDIS_SOCKET_TIMEOUT = 5
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {
    'retry_policy': {'max_retries': 1, 'interval_start': 0, 'interval_step': 0.2, 'interval_max': 0.2},
}

CELERY_TASK_ROUTES = {
    # ── Notification queue ───────────────────────────────────────────
    'clients.tasks.async_welcome_bot_task':             {'queue': 'notifications'},
    'clients.tasks.send_error_alert':                   {'queue': 'notifications'},
    'clients.tasks.send_whatsapp_outreach_batch':       {'queue': 'notifications'},
    'clients.tasks.request_error_autofix':              {'queue': 'notifications'},
    'clients.tasks.send_broadcast_campaign':            {'queue': 'notifications'},
    'inventory.tasks.dispatch_maintenance_reminders':   {'queue': 'notifications'},
    # ── Heavy AI queue ───────────────────────────────────────────────
    'clients.tasks.process_ai_bidding_award':           {'queue': 'heavy_ai_tasks'},
    'inventory.tasks.process_ai_vision_invoice':        {'queue': 'heavy_ai_tasks'},
    'inventory.tasks.bulk_replace_background':          {'queue': 'heavy_ai_tasks'},
    'inventory.tasks.generate_weekly_briefs':           {'queue': 'heavy_ai_tasks'},
    'inventory.tasks.sync_elastic_pricing':             {'queue': 'heavy_ai_tasks'},
    # ── Fintech / reconciliation queue ──────────────────────────────
    'clients.tasks.orchestrate_billing_and_suspensions':{'queue': 'urgent_fintech_tasks'},
    'clients.tasks.auto_renew_subscriptions':           {'queue': 'urgent_fintech_tasks'},
    'inventory.tasks.process_financial_reconciliation': {'queue': 'urgent_fintech_tasks'},
    # ── B2B Marketplace queue ────────────────────────────────────────
    'clients.tasks.async_sync_b2b_marketplace_product': {'queue': 'b2b_sync'},
    'clients.tasks.async_remove_b2b_marketplace_product':{'queue': 'b2b_sync'},
    # ── DLQ / maintenance queue ──────────────────────────────────────
    'inventory.tasks.drain_dlq_and_retry':              {'queue': 'default'},
    # ── Design storage — async persistence + nightly audit ───────────
    'clients.tasks.persist_design_image_async':         {'queue': 'heavy_ai_tasks'},
    'clients.tasks.audit_design_storage_daily':         {'queue': 'heavy_ai_tasks'},
    # ── Omnichannel AI auto-reply (WhatsApp/Messenger inbound) ────────
    'omnichannel.process_inbound_message':              {'queue': 'heavy_ai_tasks'},
    # ── Social Studio — AI marketing autopilot ───────────────────────
    'social_ads.publish_due_posts':                     {'queue': 'default'},
    'social_ads.publish_post':                          {'queue': 'default'},
    'social_ads.sync_all_insights':                     {'queue': 'default'},
    'social_ads.sync_post_insights':                    {'queue': 'default'},
    'social_ads.sync_campaign_insights':                {'queue': 'default'},
    'social_ads.launch_campaign':                       {'queue': 'default'},
    'social_ads.run_autopilot':                         {'queue': 'heavy_ai_tasks'},
    'social_ads.autopost_inventory_all':                {'queue': 'heavy_ai_tasks'},
    # على default عشان الاستجابة الفورية لضغطات المستخدم (مش وراء مهام AI تقيلة).
    'social_ads.autopost_from_inventory':               {'queue': 'default'},
    'social_ads.generate_ideas':                        {'queue': 'default'},
    'social_ads.attribute_all_sales':                   {'queue': 'default'},
    'social_ads.attribute_sales':                       {'queue': 'default'},
    'social_ads.run_ab_experiment':                     {'queue': 'default'},
    'social_ads.evaluate_ab_all':                       {'queue': 'default'},
    'social_ads.run_learning':                          {'queue': 'heavy_ai_tasks'},
    'social_ads.optimize_all_ads':                      {'queue': 'default'},
    'social_ads.send_weekly_reports':                   {'queue': 'notifications'},
    # ── Wix integration + the robot answering the shop's Facebook live (default worker) ──
    'clients.tasks.wix_sync_all':                       {'queue': 'default'},
    'clients.tasks.wix_sync_one':                       {'queue': 'default'},
    'robot.tasks.fblive_turn':                          {'queue': 'default'},
    'robot.tasks.refresh_website_replies':              {'queue': 'default'},
    'robot.tasks.revoice_pending':                      {'queue': 'default'},
}

# 🚀 قائمة كل الـ queues المفعلة في الـ Workers (أضف هنا لتتسق مع celery worker -Q)
CELERY_QUEUES_LIST = ['default', 'notifications', 'heavy_ai_tasks', 'urgent_fintech_tasks', 'b2b_sync']

# 🎥 تسجيل شاشة جلسات الشركات (rrweb) — مفتاح عام + مدة الحفظ
SCREEN_RECORDING_ENABLED = os.getenv('SCREEN_RECORDING_ENABLED', '1') == '1'
SCREEN_RECORDING_RETENTION_DAYS = int(os.getenv('SCREEN_RECORDING_RETENTION_DAYS', '7'))

CELERY_BEAT_SCHEDULE = {
    # 🖨️ سوق المطابع: تأكيد استلام تلقائي للطلبات المتسلّمة من أكتر من PRINT_MARKET_AUTO_CONFIRM_DAYS
    'print_market_auto_complete': {
        'task': 'print_market.tasks.auto_complete_orders',
        'schedule': crontab(minute=23),
    },
    # ── Wix integration: sync products + pull orders every 15 min ──
    'wix_sync_all': {
        'task': 'clients.tasks.wix_sync_all',
        'schedule': crontab(minute='*/15'),
    },
    # ── Billing & Subscription ───────────────────────────────────────
    # 🔁 التجديد التلقائي بالكارت المحفوظ — قبل التحذيرات والتعليق (مقفول من غير PAYMOB_AUTO_RENEW)
    'auto_renew_subscriptions': {
        'task': 'clients.tasks.auto_renew_subscriptions',
        'schedule': crontab(hour=0, minute=1),
    },
    # 🎥 تسجيلات الشاشة بتتمسح بعد SCREEN_RECORDING_RETENTION_DAYS
    'purge_screen_recordings': {
        'task': 'clients.tasks.purge_screen_recordings',
        'schedule': crontab(hour=3, minute=17),
    },
    'orchestrate_billing_and_suspensions': {
        'task': 'clients.tasks.orchestrate_billing_and_suspensions',
        'schedule': crontab(hour=0, minute=5),
    },
    # ── AI Trust & Fraud ─────────────────────────────────────────────
    'update_ai_trust_scores': {
        'task': 'clients.tasks.update_market_trust_scores',
        'schedule': crontab(hour=2, minute=0),
    },
    # ── Proactive Maintenance Reminders ─────────────────────────────
    'dispatch_maintenance_reminders': {
        'task': 'inventory.tasks.dispatch_maintenance_reminders',
        'schedule': crontab(hour=9, minute=0),  # كل يوم 9 صباحاً
    },
    # ── ⏳ عرض «اشترك قبل ما التجربة تخلص» — إيميل قبل النهاية بيومين ──
    'trial-end-offer': {
        'task': 'clients.tasks.send_trial_end_offers',
        'schedule': crontab(hour=11, minute=13),
    },
    # ── 📲 ملخص اليوم للمالك على واتساب (بس لو حصل شغل النهارده) ─────
    'daily-owner-summary-whatsapp': {
        'task': 'clients.tasks.send_daily_owner_summaries',
        'schedule': crontab(hour=21, minute=7),
    },
    # ── 🧠 الملخّص الأسبوعي للمستشار الذكي ───────────────────────────
    'generate_weekly_briefs': {
        'task': 'inventory.tasks.generate_weekly_briefs',
        'schedule': crontab(hour=6, minute=0, day_of_week='sat'),  # كل سبت 6 صباحاً
    },
    # ── Financial Reconciliation (nightly per active tenant) ─────────
    'financial_reconciliation_nightly': {
        'task': 'inventory.tasks.process_financial_reconciliation',
        'schedule': crontab(hour=1, minute=0),
        'kwargs': {'schema_name': 'public'},  # Beat يُشغِّلها للـ public، الوكيل يتولى الـ tenants
    },
    # ── 🚨 فحص صحة السيرفر وإيميل لصاحب المنصة لو حاجة اتدهورت ───────
    'ops_health_check': {
        'task': 'clients.tasks.ops_health_check',
        'schedule': crontab(minute='*/10'),
    },
    # ── 🩺 أخطاء مفتوحة ماتكررتش ١٤ يوم ⇒ تتقفل لوحدها ──────────────
    'autoclose_stale_errors': {
        'task': 'clients.tasks.autoclose_stale_errors',
        'schedule': crontab(hour=4, minute=50),
    },
    # ── DLQ Retry Worker ─────────────────────────────────────────────
    'drain_dlq_and_retry': {
        'task': 'inventory.tasks.drain_dlq_and_retry',
        'schedule': crontab(minute=0),  # كل ساعة
    },
    # ── Design Chat: sweep stale planning/refining conversations ────
    'cleanup_stale_design_conversations': {
        'task': 'clients.tasks.cleanup_stale_design_conversations',
        'schedule': crontab(minute='*/15'),  # كل 15 دقيقة
    },
    # ── OBD security: purge expired replay-protection nonces ────────
    'purge_obd_device_nonces': {
        'task': 'clients.tasks.purge_obd_device_nonces',
        'schedule': crontab(minute='*/5'),  # كل 5 دقائق
        'kwargs': {'retention_seconds': 900},  # 3× the default 300s replay window
    },
    # ── Parts Marketplace: release escrow after warranty expires ────
    'release_expired_parts_escrow': {
        'task': 'clients.tasks.release_expired_parts_escrow',
        'schedule': crontab(minute=30),  # كل ساعة على دقيقة 30
    },
    # ── Parts Marketplace: free listings held by abandoned checkouts ─
    # + expire old "Part Wanted" requests (14-day TTL).
    'expire_stale_parts_orders': {
        'task': 'clients.tasks.expire_stale_parts_orders',
        'schedule': crontab(minute='*/15'),  # كل ربع ساعة
    },
    # ── السوق المفتوح: انتهاء الطلبات + تذكير التقييم + قفل المقبول القديم ──
    'close_stale_tender_requests': {
        'task': 'clients.tasks.close_stale_tender_requests',
        'schedule': crontab(minute=45),  # كل ساعة على دقيقة 45
    },
    # ── Design storage: self-healing audit (re-fetch ephemerals + ──
    # backfill missing WebP variants). Off-peak so the heavy_ai_tasks
    # worker isn't competing with user-facing generations.
    'audit_design_storage_daily': {
        'task': 'clients.tasks.audit_design_storage_daily',
        'schedule': crontab(hour=3, minute=15),  # 3:15 AM daily
    },
    # ── Predictive Maintenance: daily nudge recompute per tenant ────
    'refresh_service_nudges': {
        'task': 'inventory.tasks.refresh_service_nudges',
        'schedule': crontab(hour=4, minute=30),   # 4:30 AM daily — quiet window
    },
    # ── Robot: تنبيه لو روبوت فقد الاتصال (مرة واحدة لكل انقطاع) ──
    'robot_offline_alerts': {'task': 'robot.tasks.raise_offline_alerts', 'schedule': crontab(minute='*/5')},
    'robot_revoice': {'task': 'robot.tasks.revoice_pending', 'schedule': crontab(minute='*/10')},  # بنك صوت Gemini
    # ── Robot: تسجيلات «تعلّم السمع» الأقدم من ROBOT_HEARD_AUDIO_DAYS (الكلام بيفضل) ──
    'robot_prune_heard_audio': {
        'task': 'robot.tasks.prune_heard_audio',
        'schedule': crontab(hour=3, minute=40),
    },
    'robot_website_replies': {'task': 'robot.tasks.refresh_website_replies', 'schedule': crontab(hour=4, minute=10, day_of_week=5)},
    # ── HR: تسجيل الغياب التلقائي نهاية اليوم ──────────────────────
    'hr_mark_absent_daily': {
        'task': 'hr.tasks.mark_absent_employees_daily',
        'schedule': crontab(hour=22, minute=0),  # كل يوم 10 مساءً
    },
    # ── BMW ECU: قفل حجوزات رسوم الفحص اللي جلستها ماخلصتش (أقدم من 24 ساعة) ──
    'bmw_ecu_expire_stale_fee_auths': {
        'task': 'bmw_ecu.tasks.expire_stale_fee_authorizations',
        'schedule': crontab(minute=25),  # كل ساعة على دقيقة 25
    },
    # ── Smart Diagnostics: monthly quota refill (1st @ 00:30 UTC) ───
    'diag_monthly_quota_refill': {
        'task': 'smart_diagnostics.tasks.monthly_refill_diag_api_quotas',
        'schedule': crontab(day_of_month=1, hour=0, minute=30),
    },
    # ── Smart Diagnostics: hourly telemetry frame purge ─────────────
    'diag_purge_telemetry_frames': {
        'task': 'smart_diagnostics.tasks.purge_old_telemetry_frames',
        'schedule': crontab(minute=15),  # كل ساعة على دقيقة 15
    },
    # ── Social Studio: publish scheduled posts as they come due ─────
    'social_ads_publish_due_posts': {
        'task': 'social_ads.publish_due_posts',
        'schedule': crontab(minute='*/5'),  # كل 5 دقائق
    },
    # ── Social Studio: refresh post + campaign performance hourly ───
    'social_ads_sync_insights': {
        'task': 'social_ads.sync_all_insights',
        'schedule': crontab(minute=40),  # كل ساعة على دقيقة 40
    },
    # ── Social Studio: generate + schedule next content batch daily ─
    'social_ads_run_autopilot': {
        'task': 'social_ads.run_autopilot',
        'schedule': crontab(hour=6, minute=0),  # 6:00 صباحاً
    },
    # ── Social Studio: product posts from live inventory (Sun/Tue/Thu 7:00) ─
    'social_ads_autopost_inventory': {
        'task': 'social_ads.autopost_inventory_all',
        'schedule': crontab(day_of_week='0,2,4', hour=7, minute=0),
    },
    # ── Social Studio: attribute sales to posts BEFORE learning ────
    'social_ads_attribute_sales': {
        'task': 'social_ads.attribute_all_sales',
        'schedule': crontab(hour=3, minute=30),  # 3:30 — قبل دورة التعلّم
    },
    # ── Social Studio: judge finished A/B experiments daily ────────
    'social_ads_evaluate_ab': {
        'task': 'social_ads.evaluate_ab_all',
        'schedule': crontab(hour=4, minute=15),
    },
    # ── Social Studio: nightly learning cycle (يتعلم ويصحح) ─────────
    'social_ads_run_learning': {
        'task': 'social_ads.run_learning',
        'schedule': crontab(hour=3, minute=45),  # 3:45 صباحاً (نافذة هادئة)
    },
    # ── Social Studio: rebalance live ad budgets every 6 hours ──────
    'social_ads_optimize_ads': {
        'task': 'social_ads.optimize_all_ads',
        'schedule': crontab(minute=20, hour='*/6'),
    },
    # ── Social Studio: weekly performance report email (Sun 08:00) ──
    'social_ads_weekly_reports': {
        'task': 'social_ads.send_weekly_reports',
        'schedule': crontab(day_of_week=0, hour=8, minute=0),
    },
}

# =====================================================================
# 📈 رادار دفتر الحسابات والمراقبة السيبرانية (APM & Slow-Query Logs)
# =====================================================================
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'tenant_context': {
            '()': 'erp_core.logging_filters.TenantContextFilter',
        },
    },
    'formatters': {
        'audit_format': {
            'format': '[%(asctime)s] %(levelname)s [%(name)s:%(lineno)s] - %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'structured': {
            'format': '[%(asctime)s] %(levelname)s [%(tenant)s] [%(name)s:%(lineno)s] %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        'file': {
            'level': 'ERROR',
            'class': 'logging.FileHandler',
            'filename': BASE_DIR / 'erp_errors.log',
            'filters': ['tenant_context'],
            'formatter': 'structured',
        },
        'audit_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': BASE_DIR / 'mouss_tec_audit.log',
            'maxBytes': 1024 * 1024 * 15,
            'backupCount': 10,
            'filters': ['tenant_context'],
            'formatter': 'structured',
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
            'filters': ['tenant_context'],
            'formatter': 'structured',
        }
    },
    'loggers': {
        'django': {
            'handlers': ['file'],
            'level': 'ERROR',
            'propagate': True,
        },
        # 🚨 كل صفحات "Bad Request (400)" الخام بتتسجّل تحت اللوجر ده
        # (DisallowedHost / DisallowedRedirect / RequestDataTooBig /
        # TooManyFieldsSent / SuspiciousSession ...). من غيره كان لازم تدخل
        # على السيرفر عشان تعرف السبب. دلوقتي بيبان في `docker compose logs web`
        # وفي erp_errors.log على طول.
        'django.security': {
            'handlers': ['file', 'console'],
            'level': 'WARNING',
            'propagate': False,
        },
        # 🚀 ابتكار: التقاط وتسجيل أي استعلام بطيء (Slow Query > 250ms) تلقائياً لتحليل الأداء
        'django.db.backends': {
            'handlers': ['audit_file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'mouss_tec_core': { 
            'handlers': ['audit_file', 'console'],
            'level': 'INFO',
            'propagate': False,
        },
    },
}

SENTRY_DSN = env.str('SENTRY_DSN', default='')
if SENTRY_DSN and not DEBUG:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.redis import RedisIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[DjangoIntegration(), CeleryIntegration(), RedisIntegration()],
        traces_sample_rate=0.2, 
        send_default_pii=False,
    )

AXES_ENABLED = True
AXES_FAILURE_LIMIT = 5 
AXES_COOLOFF_TIME = 1 
AXES_RESET_ON_SUCCESS = True 
AXES_LOCKOUT_TEMPLATE = '403.html'  # الملف موجود في templates/403.html
AXES_META_PREPEND_PATH = True 
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]] 

# =====================================================================
# ⚖️ محددات النظام ومصفوفة الأسعار (B2B SaaS Pricing Constants)
# =====================================================================
MOUSS_TEC_ESCROW_FEE_PERCENTAGE = env.float('ESCROW_FEE_PERCENTAGE', default=2.5)

# 🛒 السوق مجاناً في البداية (نوفمبر ٢٠٢٦ — قرار صاحب المنصة): مفيش عمولة على قطع الغيار ولا على
#    طلبات الخدمة، عشان نلم تجار وورش ومطابع الأول. يرجع بإعداد من غير كود (الأرقام القديمة: ٤٪ شركات،
#    ٨٪ أفراد، ٥٪ خدمات). الطلبات القديمة محتفظة بعمولتها المقيّدة وقت الطلب.
MARKETPLACE_PARTS_COMMISSION_COMPANY_PCT = env.str('MARKETPLACE_PARTS_COMMISSION_COMPANY_PCT', '0')
MARKETPLACE_PARTS_COMMISSION_INDIVIDUAL_PCT = env.str('MARKETPLACE_PARTS_COMMISSION_INDIVIDUAL_PCT', '0')
MARKETPLACE_SERVICE_COMMISSION_PCT = env.str('MARKETPLACE_SERVICE_COMMISSION_PCT', '0')
# الدفع في السوق بفودافون كاش/إنستاباي بس (التحويل بيتأكد يدوي) — الكارت (Paymob) مقفول لحد ما يتفتح
MARKETPLACE_CARD_PAYMENTS = env.bool('MARKETPLACE_CARD_PAYMENTS', default=False)
# 🖨️ سوق المطابع: مفيش عمولة — العميل بيدفع لـ Mouss Tec سعر العرض + رسوم التحويل بس.
#    الرسوم (pct ٪، min/max بالجنيه، max=0 يعني من غير حد أقصى) بتتغيّر من الـ .env.
PRINT_MARKET_TRANSFER_FEES = {
    'instapay': {'pct': env.float('PRINT_MARKET_INSTAPAY_FEE_PCT', default=0.1),
                 'min': env.float('PRINT_MARKET_INSTAPAY_FEE_MIN', default=0.5),
                 'max': env.float('PRINT_MARKET_INSTAPAY_FEE_MAX', default=20)},
    'vodafone_cash': {'pct': env.float('PRINT_MARKET_VFCASH_FEE_PCT', default=1),
                      'min': env.float('PRINT_MARKET_VFCASH_FEE_MIN', default=1),
                      'max': env.float('PRINT_MARKET_VFCASH_FEE_MAX', default=0)},
}
# ⏳ الطلب اللي اتسلّم بيتأكّد لوحده بعد كام يوم لو العميل ماعترضش
PRINT_MARKET_AUTO_CONFIRM_DAYS = env.int('PRINT_MARKET_AUTO_CONFIRM_DAYS', default=3)
# 📲 قالب Meta لإشعار المطبعة (UTILITY، عربي، ٣ متغيرات: الاسم / الرسالة / الرابط) — فاضي = رسالة نصية
# 🛒 قالب Meta لإشعار الشركات بطلب جديد في السوق المفتوح (٣ متغيرات: اسم الشركة / الطلب / الرابط) — فاضي = نص
MARKETPLACE_REQUEST_WHATSAPP_TEMPLATE = env.str('MARKETPLACE_REQUEST_WHATSAPP_TEMPLATE', default='')
PRINT_MARKET_WHATSAPP_TEMPLATE = env.str('PRINT_MARKET_WHATSAPP_TEMPLATE', default='')
# رابط الموقع للإشعارات اللي بتتبعت من غير request (التأكيد التلقائي)
PRINT_MARKET_BASE_URL = env.str('PRINT_MARKET_BASE_URL', default='https://mousstec.com')
PRINT_MARKET_VODAFONE_CASH_NUMBER = env.str('PRINT_MARKET_VODAFONE_CASH_NUMBER', default='01094850763')
BLIND_BIDDING_EXPIRY_HOURS = env.int('BLIND_BIDDING_EXPIRY_HOURS', default=24)

SAAS_ADDON_PRICE_EXTRA_BRANCH = 300.00
SAAS_ADDON_PRICE_EXTRA_USER = 150.00
