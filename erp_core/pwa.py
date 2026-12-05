"""📱 manifest الـ PWA — بيتغيّر حسب نشاط الشركة (سيارات / مطابع) عشان الاختصارات
اللي بتظهر بالضغطة الطويلة على أيقونة التطبيق تبقى على شغل الشركة نفسها."""
from django.conf import settings
from django.db import connection
from django.http import JsonResponse

_ICON = [{'src': '/static/icon-192.png', 'sizes': '192x192', 'type': 'image/png'}]

# (الاسم، الاسم المختصر، اللينك)
_ACCOUNTING = [
    ('الحسابات', 'الحسابات', '/system/accounting/'),
    ('الخزائن', 'الخزائن', '/system/treasuries/'),
]
_SHORTCUTS = {
    'automotive': [
        ('كارت شغل جديد', 'كارت شغل', '/system/job-card/'),
        ('نقطة البيع', 'POS', '/system/pos/'),
        *_ACCOUNTING,
    ],
    'printing': [
        ('لوحة المطبعة', 'المطبعة', '/printing/dashboard/'),
        ('AI Studio', 'AI', '/printing/ai/history/'),
        ('حسابات المطبعة', 'الحسابات', '/printing/accounting/'),
        ('الخزائن', 'الخزائن', '/system/treasuries/'),
    ],
}
_PUBLIC_SHORTCUTS = [
    ('لوحة التحكم', 'الرئيسية', '/'),
    ('السوق المفتوح', 'السوق', '/marketplace/merchant/feed/'),
]
_NAMES = {
    'automotive': ('Mouss Tec — ورش وقطع غيار', 'Mouss Tec'),
    'printing': ('Mouss Tec — مطابع وتصميم', 'Mouss Tec Print'),
}


def _tenant_industry():
    tenant = getattr(connection, 'tenant', None)
    schema = getattr(tenant, 'schema_name', None)
    if not schema or schema == getattr(settings, 'PUBLIC_SCHEMA_NAME', 'public'):
        return None
    return getattr(tenant, 'industry', None)


def manifest(request):
    industry = _tenant_industry()
    name, short = _NAMES.get(industry, ('Mouss Tec ERP', 'Mouss Tec'))
    shortcuts = _SHORTCUTS.get(industry, _PUBLIC_SHORTCUTS)
    data = {
        'name': name,
        'short_name': short,
        'description': 'نظام إدارة الورش ومراكز الصيانة والمطابع المتكامل — حسابات وخزائن ومخزون',
        'start_url': '/?source=pwa',
        'scope': '/',
        'id': '/',
        'display': 'standalone',
        'display_override': ['standalone', 'minimal-ui'],
        'orientation': 'any',
        'background_color': '#0f172a',
        'theme_color': '#7c3aed',
        'lang': 'ar',
        'dir': 'rtl',
        'categories': ['business', 'productivity', 'finance'],
        'icons': [
            {'src': '/static/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'maskable'},
            {'src': '/static/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
        'shortcuts': [{'name': n, 'short_name': s, 'url': u, 'icons': _ICON} for n, s, u in shortcuts],
        'prefer_related_applications': False,
    }
    resp = JsonResponse(data, json_dumps_params={'ensure_ascii': False})
    resp['Content-Type'] = 'application/manifest+json; charset=utf-8'
    # كل دومين شركة ليه manifest مختلف — ماينفعش كاش مشترك
    resp['Cache-Control'] = 'public, max-age=3600'
    resp['Vary'] = 'Host'
    return resp
