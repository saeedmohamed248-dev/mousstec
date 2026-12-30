"""🧊🌙 المشترك بين متجر رمضان (/ramadan) ومتجر الـ3D العام (/3d): الصورتين، المنتجات الجديدة، وظهور المنتج في الصفحتين.

أي منتج غير الفوانيس ليه صورتين: واحدة رمضانية وواحدة عادية. الأساسية في ``CatalogItem.image`` والتانية مسارها في
``options['image2']`` (من غير مهاجرة). المنتج اللي ليه صورة تانية بيظهر في الصفحتين، وكل صفحة بتعرض صورتها:
رمضان يخلص ⇒ متجر رمضان يتقفل والمنتج يفضل في /3d بصورته العادية.

التحكم من السوبر أدمن: /superadmin/store3d/ (clients/views/store3d_admin.py).
"""
import json
from pathlib import Path

from django.core.cache import cache
from django.db.models import Q

from clients import ramadan3d, shop3d

_BASE = Path(__file__).resolve().parent
PRODUCTS_FILE = _BASE / 'store3d_products.json'
PHOTOS_DIR = _BASE / 'store3d_photos'
STORAGE_DIR = 'catalog/store3d'
FIRST = 125        # أول دفعات بتظهر الأول، والتشكيلة الكبيرة بعد المنتجات اللي ليها أسعار
SLUGS = (ramadan3d.STORE_SLUG, shop3d.STORE_SLUG)
DESIGNS = [['التصميم اللي في الصورة', 'Design as pictured'], ['التصميم الرمضاني', 'Ramadan design'],
           ['التصميم العادي', 'Everyday design'], ['باسم أو لوجو من عندي', 'With my name or logo']]


def kinds(slug):
    return ramadan3d.KINDS if slug == ramadan3d.STORE_SLUG else shop3d.KINDS


def storage_url(name):
    from django.core.files.storage import default_storage
    return default_storage.url(name) if name else ''


def second_url(item):
    return storage_url((item.options or {}).get('image2'))


def is_render(item):
    """صورة المنتج تصميم كمبيوتر (مش صورة حقيقية) ⇒ العميل لازم يعرف. بتتشال أول ما الأدمن يرفع صورته."""
    opts = item.options or {}
    if item.store.slug not in SLUGS or opts.get('own_photo') or str(opts.get('key', '')).startswith('admin-'):
        return False
    return item.store.slug == ramadan3d.STORE_SLUG or 'image2' in opts


def page_items(store):
    """منتجات صفحة المتجر + منتجات المتجر التاني (لو ظاهر) اللي ليها صورة تناسب الصفحة دي."""
    from clients.models import CatalogItem
    items = CatalogItem.objects.select_related('store').filter(
        Q(store=store) | Q(store__slug__in=SLUGS, store__is_active=True, options__has_key='image2'), is_active=True)
    # صور المتجر العام بتتنزّل من النت ⇒ المنتج يستخبى لحد ما صورته توصل
    return items.exclude(image='').exclude(image__isnull=True) if store.slug == shop3d.STORE_SLUG else items


def page_photo(item, store):
    """الصورة المناسبة للصفحة: منتج المتجر نفسه بصورته الأساسية، والضيف من المتجر التاني بصورته التانية."""
    if item.store_id != store.pk:
        return second_url(item) or item.image.url
    return item.image.url if item.image else ''


def ramadan_strip(limit=12):
    """🌙 شريط رمضان في سوق الطباعة: منتجات متنوعة (واحد من كل نوع بالدور) بصورها الرمضانية. فاضي بعد الموسم."""
    store = ramadan3d.active_store()
    if store is None:
        return {'items': [], 'count': 0}
    items = page_items(store).exclude(image='').exclude(image__isnull=True)
    # المتجر فيه آلاف المنتجات وصفحة السوق عليها زحمة ⇒ الاختيار بيتحفظ ١٠ دقايق (المخفي بيتشال فوراً من in_bulk)
    saved = cache.get(f'store3d:strip:{limit}')
    if saved is None:
        seen, ranked = {}, []
        for pk, kind in items.values_list('pk', 'options__kind').order_by('sort', 'id'):
            seen[kind] = seen.get(kind, 0) + 1
            ranked.append((seen[kind], pk))
        saved = [pk for _n, pk in sorted(ranked, key=lambda r: r[0])[:limit]], len(ranked)
        cache.set(f'store3d:strip:{limit}', saved, 600)
    pks, total = saved
    by_pk = items.in_bulk(pks)
    out = [by_pk[pk] for pk in pks if pk in by_pk]
    for it in out:
        it.photo = page_photo(it, store)
        it.prices = ramadan3d.price_info(it)
    return {'items': out, 'count': total}


def load_products():
    with open(PRODUCTS_FILE, encoding='utf-8') as fh:
        return json.load(fh)


def item_fields(p, sort):
    two = bool(p.get('two'))
    return {
        'title': p['ar'], 'title_en': p['en'], 'description': p['dar'], 'description_en': p['den'],
        'category': 'gifts' if two else 'ramadan', 'icon': 'fa-cube' if two else 'fa-moon', 'sort': sort,
        'options': {'key': p['key'], 'kind': p['kind'], 'for': p['for'],
                    'sizes': [[f"{p['size']} مم", f"{p['size']} mm"], ramadan3d.SIZE_CUSTOM], 'colors': p['colors'],
                    'rev': p.get('rev', 1), 'shapes': DESIGNS if two else ramadan3d.SHAPES, 'finishes': ramadan3d.FINISHES},
    }


def _refresh(item, p, save):
    """تصميم اتعدّل (rev زاد في الملف) ⇒ صورنا بس تتجدّد؛ أي صورة رفعها الأدمن تفضل زي ما هي. بيرجّع عدد الصور."""
    opts, rev = dict(item.options or {}), p.get('rev', 1)
    if opts.get('rev', 1) >= rev:
        return 0
    n, main = 0, 'n' if p.get('two') else 'r'
    if (item.image.name or '').startswith(f"{STORAGE_DIR}/{p['key']}-{main}"):
        item.image.name = save(p, main)
        n += 1
    if p.get('two') and str(opts.get('image2', '')).startswith(f"{STORAGE_DIR}/{p['key']}-r"):
        opts['image2'] = save(p, 'r')
        n += 1
    item.options = {**opts, 'rev': rev}
    item.save(update_fields=['image', 'options'])
    return n


def seed(Store, Item, storage=None):
    """المنتجات الجديدة الناقصة وصورها بس — تعديلات السوبر أدمن مابتتلمسش. بيرجّع (منتجات، صور)."""
    from django.core.files.base import ContentFile
    if storage is None:
        from django.core.files.storage import default_storage as storage
    stores = {s.slug: s for s in Store.objects.filter(slug__in=SLUGS)}
    have = {(i.options or {}).get('key'): i for i in Item.objects.filter(store__slug__in=SLUGS)}
    new = shots = 0

    def save(p, tag):
        src = PHOTOS_DIR / f"{p['key']}-{tag}.webp"
        return storage.save(f'{STORAGE_DIR}/{src.name}', ContentFile(src.read_bytes()))

    for sort, p in enumerate(load_products()):
        store = stores.get(shop3d.STORE_SLUG if p.get('two') else ramadan3d.STORE_SLUG)
        if store is None:
            continue
        if p['key'] in have:
            shots += _refresh(have[p['key']], p, save)
            continue
        item = Item(store=store, **item_fields(p, sort - 1000 if sort < FIRST else sort + 1000))
        item.image.name = save(p, 'n' if p.get('two') else 'r')
        shots += 1
        if p.get('two'):
            item.options['image2'] = save(p, 'r')
            shots += 1
        item.save()
        new += 1
    return new, shots
