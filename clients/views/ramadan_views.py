"""🌙 صفحة رمضان (mousstec.com/ramadan) — منتجات 3D مقسومة: للشركات / للأفراد / للاستخدام الشخصي.

عرض وفلترة بس؛ صفحة المنتج و«اطلب سعر» هما صفحة منتج الكتالوج العادية (catalog_views.catalog_item).
"""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render

from clients import ramadan3d
from clients.services.search_text import text_filter

PER_PAGE = 36


def _url(**params):
    """لينك الفلتر من غير القيم الفاضية (والصفحة بترجع للأولى مع أي فلتر جديد)."""
    q = urlencode({k: v for k, v in params.items() if v})
    return '/ramadan/' + (f'?{q}' if q else '') + '#products'


def ramadan_home(request):
    store = ramadan3d.active_store()
    if store is None:
        raise Http404
    who = request.GET.get('for', '')
    who = who if who in ramadan3d.AUDIENCE_KEYS else ''
    kind = request.GET.get('kind', '')
    q = (request.GET.get('q') or '').strip()[:80]

    base = store.items.filter(is_active=True)
    total = base.count()
    items = base.filter(options__for__contains=[who]) if who else base
    if q:
        items = items.filter(text_filter(q, ('title', 'title_en', 'description', 'description_en')))
    # الأنواع الموجودة فعلاً مع الفلتر الحالي — مانعرضش زرار بيودّي على صفحة فاضية
    present = set(items.values_list('options__kind', flat=True))
    kind = kind if kind in present and kind in ramadan3d.KIND_KEYS else ''
    if kind:
        items = items.filter(options__kind=kind)
    page = Paginator(items.order_by('sort', 'id'), PER_PAGE).get_page(request.GET.get('page'))
    for it in page.object_list:
        sizes = (it.options or {}).get('sizes') or []
        it.size_ar, it.size_en = sizes[0] if sizes else ('', '')
    state = {'for': who, 'kind': kind, 'q': q}
    return render(request, 'clients/ramadan.html', {
        'store': store, 'page': page, 'total': total, 'q': q, 'who': who, 'kind': kind,
        'audiences': [{'key': k, 'name': n, 'text': t, 'icon': i, 'on': k == who,
                       'url': _url(**{'for': '' if k == who else k, 'q': q})} for k, n, t, i in ramadan3d.AUDIENCES],
        'kinds': [{'key': k, 'name': n, 'on': k == kind, 'url': _url(**{**state, 'kind': k})}
                  for k, n in ramadan3d.KINDS if k in present],
        'all_kinds_url': _url(**{**state, 'kind': ''}), 'reset_url': '/ramadan/#products',
        'prev_url': _url(**state, page=page.previous_page_number()) if page.has_previous() else '',
        'next_url': _url(**state, page=page.next_page_number()) if page.has_next() else '',
    })
