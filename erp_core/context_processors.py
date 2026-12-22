"""
Template context processors for Mouss Tec ERP.
"""
from django.conf import settings
from django.db import connection


def tenant_context(request):
    """Inject tenant-related context into all templates."""
    ctx = {
        'is_public_schema': connection.schema_name == 'public',
    }

    # 🎁 اعرض هدايا الـ AI النشطة للـ tenant (تظهر في admin index)
    # نشغّلها فقط للمستخدمين المسجّلين على tenant — مش على public
    try:
        if (
            connection.schema_name != 'public'
            and hasattr(request, 'tenant')
            and getattr(request, 'user', None)
            and request.user.is_authenticated
            # 🎨 الهدية بتاعت AI Studio خاصة بقطاع التصميم/المطابع فقط —
            # متبقاش في صفحات السيارات/قطع الغيار (automotive)
            and getattr(request.tenant, 'industry', 'automotive') == 'printing'
        ):
            from clients.models import AIBonusGrant
            grants = list(
                AIBonusGrant.objects.filter(tenant=request.tenant, is_active=True)
                .order_by('-granted_at')[:5]
            )
            active_grants = [g for g in grants if g.is_valid]
            if active_grants:
                total_d = sum(g.remaining_designs for g in active_grants)
                total_w = sum(g.remaining_whatsapp for g in active_grants)
                total_m = sum(g.remaining_watermarks for g in active_grants)
                ctx['active_ai_bonus_grants'] = active_grants
                ctx['active_ai_bonus_totals'] = {
                    'designs': total_d,
                    'whatsapp': total_w,
                    'watermarks': total_m,
                    'has_any': (total_d + total_w + total_m) > 0,
                }
    except Exception:
        # context processors يجب ألا يكسروا الـ template — تجاهل أي خطأ بصمت
        pass

    # 📢 بانرات السوبر أدمن الفعّالة للـ tenant الحالي
    try:
        if (
            connection.schema_name != 'public'
            and getattr(request, 'user', None)
            and request.user.is_authenticated
        ):
            from django.utils import timezone
            from clients.models import BroadcastCampaign, BroadcastDismissal
            now = timezone.now()
            dismissed_ids = set(
                BroadcastDismissal.objects.filter(user=request.user)
                .values_list('campaign_id', flat=True)
            )
            banners = list(
                BroadcastCampaign.objects.filter(
                    show_in_app=True,
                ).exclude(id__in=dismissed_ids)
                .order_by('-created_at')[:5]
            )
            # فلتر بالـ window (start/end) لو متعرّفين
            active = []
            for b in banners:
                start = b.in_app_starts_at or b.created_at
                end = b.in_app_ends_at  # NULL = مفيش نهاية
                if start and start > now:
                    continue
                if end and end < now:
                    continue
                active.append(b)
            if active:
                ctx['pending_broadcasts'] = active
    except Exception:
        pass

    # 🌍 توطين المستأجر — يتيح للـ templates عرض العملة/الرمز/الضريبة الصحيحة
    #    بدل "ج.م" الثابتة. آمن على public schema (يسقط للافتراضي المصري).
    try:
        from erp_core.localization import (
            resolve_tenant_localization,
            currency_symbol,
            country_config,
            DEFAULT_COUNTRY,
        )
        tenant = getattr(request, 'tenant', None)
        if tenant is not None and getattr(tenant, 'schema_name', 'public') != 'public':
            # صفحات مستأجر → عملة المستأجر نفسه
            loc = resolve_tenant_localization(tenant)
        else:
            # الصفحات العامة (public) → عملة المنطقة حسب الدومين
            # (mousstec.com → EGP، ae.mousstec.com → AED). ده بيخلّي كل
            # صفحات التسويق تعرض عملة الدولة الصح تلقائياً بدون تعديل قوالب.
            from erp_core.regions import region_from_request, region_links
            region = region_from_request(request)
            _cfg = country_config(region['country'])
            loc = {
                'country': region['country'],
                'currency': region['currency'],
                'vat_rate': region['vat_rate'],
                'timezone': _cfg['timezone'],
                'language': region['language'],
            }
            ctx['platform_region'] = region
            # روابط تبديل الدولة (مصر 🇪🇬 / الإمارات 🇦🇪) لمبدّل الهيدر
            ctx['platform_regions'] = region_links(request)
        ctx['tenant_localization'] = loc
        ctx['tenant_currency'] = loc['currency']
        # 🐛 [FIX]: الرمز كان بلغة الفرع الافتراضية — «ج.م» حتى والواجهة إنجليزي.
        from django.utils.translation import get_language
        ui_lang = (get_language() or loc['language'] or 'ar')[:2]
        ctx['tenant_currency_symbol'] = currency_symbol(loc['currency'], ui_lang)
        ctx['tenant_vat_rate'] = loc['vat_rate']
    except Exception:
        pass

    # 🏢 مبدّل الفروع — للموظف متعدد الفروع، وللأدمن/superuser للتركيز على فرع
    try:
        if (
            connection.schema_name != 'public'
            and getattr(request, 'user', None)
            and request.user.is_authenticated
        ):
            u = request.user
            prof = getattr(u, 'employee_profile', None)
            is_admin = u.is_superuser or (prof is not None and prof.is_admin_like)
            active_id = getattr(u, '_active_branch_id', None)
            from inventory.models import Branch

            if is_admin:
                # الأدمن يشوف كل الفروع + خيار «كل الفروع» للرجوع للمجمّع
                brs = list(Branch.objects.all().order_by('name'))
                if len(brs) > 1:
                    ctx['branch_switcher'] = {
                        'branches': brs,
                        'active_id': active_id,
                        'active_name': next((b.name for b in brs if b.id == active_id), ''),
                        'can_edit_active': True,       # الأدمن يعدّل في أي فرع
                        'allow_all': True,             # يظهر خيار «كل الفروع»
                    }
            else:
                allowed = prof.allowed_branch_ids() if prof else None
                if allowed and len(allowed) > 1:
                    brs = list(Branch.objects.filter(id__in=allowed).order_by('name'))
                    ctx['branch_switcher'] = {
                        'branches': brs,
                        'active_id': active_id,
                        'active_name': next((b.name for b in brs if b.id == active_id), ''),
                        'can_edit_active': (prof.can_edit_branch(active_id) if prof else False),
                        'allow_all': False,
                    }
    except Exception:
        pass

    # 🧩 وحدات النظام الظاهرة للمستخدم — لإخفاء عناصر القائمة غير المسموح بها
    try:
        if (
            connection.schema_name != 'public'
            and getattr(request, 'user', None)
            and request.user.is_authenticated
        ):
            u = request.user
            if u.is_superuser:
                from inventory.models import EmployeeProfile
                ctx['visible_modules'] = EmployeeProfile.all_module_keys()
                ctx['nav_role'] = 'admin'
            else:
                prof = getattr(u, 'employee_profile', None)
                ctx['visible_modules'] = prof.allowed_modules() if prof else set()
                # 🐛 [FIX]: الدور بعد التوحيد (زي role_required) — القائمة بتخفي اللينكات اللي
                # هتطلع للموظف 403 (الجرد/الاستيراد/التحويلات للكاشير والفني) بدل دورة مقفولة.
                role = getattr(prof, 'role', None)
                ctx['nav_role'] = {'owner': 'admin', 'supervisor': 'manager'}.get(role, role) or ''
    except Exception:
        pass

    if 'nav_role' in ctx:
        ctx['nav_can'] = _nav_permissions(ctx['nav_role'])

    try:
        ctx['email_verify_banner'] = _email_verify_banner(request)
    except Exception:
        ctx['email_verify_banner'] = None
    return ctx


class _ModuleFlags:
    """{{ module_on.robot }} في القوالب — بيتحسب بس لو القالب سأل."""

    def __getitem__(self, code):
        from clients.services.modules import is_enabled
        return is_enabled(code)

    def __contains__(self, code):
        return True


def _email_verify_banner(request):
    """✉️ شريط «أكّد إيميلك» — ظاهر لحد ما صاحب الشركة يأكّد (مفيش قفل)."""
    tenant = getattr(request, 'tenant', None)
    user = getattr(request, 'user', None)
    if (tenant is None or getattr(tenant, 'schema_name', 'public') == 'public'
            or not getattr(user, 'is_authenticated', False)
            or getattr(tenant, 'email_verify_deadline', None) is None):
        return None
    # 🐛 [FIX]: الشريط كان بيختفي بعد ٤٨ ساعة (ساعتها كان الدخول بيتقفل). القفل اتشال،
    #    فالشريط بيفضل ظاهر لحد ما يأكّد.
    return {'email': tenant.email}


def _nav_permissions(role):
    """أي شاشات المخزون يقدر الدور يفتحها — نفس الأدوار اللي على الـ views نفسها."""
    try:
        from inventory.views_serials import VIEW_ROLES as serial_roles
        from inventory.views_stock_count import COUNT_ROLES
        from inventory.views_transfers import TRANSFER_ROLES
        from inventory.views_lightning.services_catalog import SERVICE_ROLES
    except Exception:
        return {}
    stock_roles = ('admin', 'manager', 'stock')  # الاستيراد/التصوير/استوديو الصور
    return {
        'transfers': role in TRANSFER_ROLES,
        'stock_count': role in COUNT_ROLES,
        'serials': role in serial_roles,
        'stock_tools': role in stock_roles,
        'services': role in SERVICE_ROLES,      # 🛠️ كتالوج الخدمات والمصنعيات
    }


def platform_modules(request):
    """🧩 حالة الموديولات الاختيارية (لوحة المالك ← «الموديولات») عشان القوالب تخفي لينكاتها."""
    return {'module_on': _ModuleFlags()}


def marketing(request):
    """📣 رقم Meta Pixel للصفحات العامة (فاضي ⇒ مفيش سكريبت فيسبوك خالص)."""
    from django.conf import settings
    ctx = {'META_PIXEL_ID': getattr(settings, 'META_PIXEL_ID', '')}
    # 📣 حدث بيتسجّل قبل redirect (مثلاً مطبعة اتسجلت في السوق ⇒ تتحوّل للوحة) — بيتبعت مرة
    #    واحدة في أول صفحة كاملة بعدها. القالب بيقرأ pixel_event / pixel_event_id (_meta_pixel.html).
    if ctx['META_PIXEL_ID'] and getattr(request, 'session', None) is not None:
        try:
            pending = request.session.pop('pixel_event', None)
        except Exception:
            pending = None
        if isinstance(pending, dict) and pending.get('name'):
            ctx['pixel_event'] = str(pending['name'])
            ctx['pixel_event_id'] = str(pending.get('id') or '')
    return ctx


def _support_wa_digits():
    """رقم دعم المنصة بأرقام دولية فقط (201xxxxxxxxx) — مصدر واحد في الإعدادات."""
    return ''.join(ch for ch in str(getattr(settings, 'SUPPORT_WHATSAPP', '')) if ch.isdigit())


def _support_wa_local():
    """نفس الرقم بالصيغة المحلية 01xxxxxxxxx — للعرض في النصوص والرسائل."""
    d = _support_wa_digits()
    return ('0' + d[2:]) if d.startswith('20') and len(d) > 10 else d


def payment_handles(request):
    """🏦 بيانات الدفع اليدوي للمنصة في كل القوالب (من الإعدادات — مكان واحد يتغيّر منه)."""
    from django.conf import settings
    from clients.services.design_offers import design_offers_public
    return {'INSTAPAY_HANDLE': getattr(settings, 'INSTAPAY_HANDLE', ''),
            'INSTAPAY_LINK': getattr(settings, 'INSTAPAY_LINK', ''),
            # 🎨 عروض التصميم مقفولة؟ القوالب بتعرض سطر «كلّمنا على واتساب» مكانها
            'DESIGN_OFFERS_PUBLIC': design_offers_public(),
            'SUPPORT_WHATSAPP_DIGITS': _support_wa_digits(),
            'SUPPORT_WHATSAPP_LOCAL': _support_wa_local()}
