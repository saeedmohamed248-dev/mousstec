"""🌙 صفحة رمضان (/ramadan) و🧊 صفحة منتجات الـ3D (/3d) — مقسومين: للشركات / للأفراد / للاستخدام الشخصي.

عرض وفلترة بس؛ صفحة المنتج و«اطلب سعر» هما صفحة منتج الكتالوج العادية (catalog_views.catalog_item).
"""
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render

from clients import catalog_cart, ramadan3d, shop3d, store3d
from clients.services.search_text import text_filter

PER_PAGE = 36


def _url(path, **params):
    """لينك الفلتر من غير القيم الفاضية (والصفحة بترجع للأولى مع أي فلتر جديد)."""
    q = urlencode({k: v for k, v in params.items() if v})
    return path + (f'?{q}' if q else '') + '#products'


def _listing(request, path, store, kinds, **extra):
    base = store3d.page_items(store)
    who = request.GET.get('for', '')
    who = who if who in ramadan3d.AUDIENCE_KEYS else ''
    kind = request.GET.get('kind', '')
    q = (request.GET.get('q') or '').strip()[:80]
    items = base.filter(options__for__contains=[who]) if who else base
    if q:
        items = items.filter(text_filter(q, ('title', 'title_en', 'description', 'description_en')))
    # الأنواع الموجودة فعلاً مع الفلتر الحالي — مانعرضش زرار بيودّي على صفحة فاضية
    present = set(items.values_list('options__kind', flat=True))
    kind = kind if kind in present and kind in dict(kinds) else ''
    if kind:
        items = items.filter(options__kind=kind)
    page = Paginator(items.order_by('sort', 'id'), PER_PAGE).get_page(request.GET.get('page'))
    for it in page.object_list:
        sizes = (it.options or {}).get('sizes') or []
        it.size_ar, it.size_en = sizes[0] if sizes else ('', '')
        it.photo = store3d.page_photo(it, store)
        it.prices = ramadan3d.price_info(it)
    state = {'for': who, 'kind': kind, 'q': q}
    return render(request, 'clients/ramadan.html', {
        'store': store, 'page': page, 'q': q, 'who': who, 'kind': kind, 'path': path,
        'audiences': [{'name': n, 'icon': i, 'on': k == who, 'url': _url(path, **{'for': '' if k == who else k, 'q': q}),
                       'text': t} for k, n, t, i in extra.pop('audiences')],
        'kinds': [{'name': n, 'on': k == kind, 'url': _url(path, **{**state, 'kind': k})}
                  for k, n in kinds if k in present],
        'all_kinds_url': _url(path, **{**state, 'kind': ''}), 'reset_url': f'{path}#products',
        'cart_count': catalog_cart.cart_count(request),
        'prev_url': _url(path, **state, page=page.previous_page_number()) if page.has_previous() else '',
        'next_url': _url(path, **state, page=page.next_page_number()) if page.has_next() else '',
        **extra,
    })


def ramadan_home(request):
    store = ramadan3d.active_store()
    if store is None:
        raise Http404
    general = ramadan3d.active_store(shop3d.STORE_SLUG)
    return _listing(request, '/ramadan/', store, ramadan3d.KINDS,
                    audiences=ramadan3d.AUDIENCES, is_ramadan=True,
                    other_url='/3d/' if general and shop3d.visible_items(general).exists() else '')


def shop3d_home(request):
    store = ramadan3d.active_store(shop3d.STORE_SLUG)
    if store is None:
        raise Http404
    return _listing(request, '/3d/', store, shop3d.KINDS, audiences=shop3d.AUDIENCES,
                    is_ramadan=False, other_url='/ramadan/' if ramadan3d.active_store() else '')
