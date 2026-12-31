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

# 💰 أسعار المجموعات (أول كلمة في مفتاح المنتج) — طلب سعيد، ٣١ ديسمبر ٢٠٢٦: سعر منافس للسوق وفيه مكسب،
#    والكميات للي الشركات بتطلبه بس.
# 🏢 للشركات: لـ ١ / ١٠ / ٥٠ / ١٠٠ / ٥٠٠ / ١٠٠٠ قطعة
_COMPANY_PRICES = {
    ('pencup', 'cup'): [195, 185, 175, 160, 150, 145],
    ('deskname',): [250, 200, 165, 140, 125, 115],
    ('phonestand', 'phone'): [149, 140, 135, 125, 120, 115],
    ('organizer',): [229, 220, 215, 205, 200, 195],
    ('coasterstand',): [275, 265, 255, 245, 235, 230],
}
# 🛍️ مفرد: سعر واحد
_SINGLE_PRICES = {
    ('keepbox', 'giftbox', 'jar'): 299, ('dish', 'plate'): 199, ('tray',): 269, ('dates',): 229,
    ('fanous', 'biglantern', 'lantern'): 475, ('ledholder', 'tealight'): 189, ('wallclock', 'clock'): 390,
    ('artframe', 'wallart'): 149, ('flutevase', 'vase'): 229, ('pot', 'planter'): 179, ('doorname',): 135,
    ('photoframe', 'frame'): 165, ('nameplate',): 219, ('bookend',): 139, ('hook',): 115, ('sleeve',): 99,
    ('napkin',): 149, ('tissue',): 329, ('rahle',): 189,
    # ألعاب ومجسمات
    ('pal', 'animal'): 120, ('figure', 'character'): 99, ('flexi',): 135, ('ride',): 149, ('cart',): 179,
    ('spintop',): 65, ('finger',): 120, ('stacker',): 199, ('xo',): 189, ('bank',): 289,
}
PRICES = {family: prices for table in (_COMPANY_PRICES, _SINGLE_PRICES)
          for families, prices in table.items() for family in families}
# أول أسعار اتزرعت (نفس اليوم، قبل الموازنة) — المنتج اللي لسه عليها بيتحدّث، واللي الأدمن غيّره بيفضل
_FIRST_PRICES = {
    'pencup': [265, 210, 190, 170, 155, 145],
    'cup': [265, 210, 190, 170, 155, 145],
    'keepbox': [515, 415, 375, 330, 300, 280],
    'giftbox': [515, 415, 375, 330, 300, 280],
    'jar': [530, 425, 380, 340, 310, 285],
    'deskname': [275, 200, 165, 140, 125, 115],
    'doorname': [150, 120, 110, 95, 90, 80],
    'dish': [330, 265, 235, 210, 190, 180],
    'plate': [330, 265, 235, 210, 190, 180],
    'tray': [500, 400, 360, 320, 290, 270],
    'fanous': [835, 670, 600, 535, 485, 450],
    'biglantern': [835, 670, 600, 535, 485, 450],
    'lantern': [835, 670, 600, 535, 485, 450],
    'ledholder': [320, 260, 230, 205, 190, 175],
    'tealight': [320, 260, 230, 205, 190, 175],
    'wallclock': [730, 585, 525, 470, 425, 395],
    'clock': [730, 585, 525, 470, 425, 395],
    'artframe': [180, 145, 130, 120, 105, 100],
    'wallart': [180, 145, 130, 120, 105, 100],
    'flutevase': [385, 305, 275, 245, 225, 210],
    'vase': [385, 305, 275, 245, 225, 210],
    'pot': [310, 250, 225, 200, 180, 170],
    'planter': [310, 250, 225, 200, 180, 170],
    'pal': [150, 120, 110, 95, 85, 80],
    'animal': [150, 120, 110, 95, 85, 80],
    'figure': [105, 85, 75, 70, 60, 60],
    'character': [105, 85, 75, 70, 60, 60],
    'flexi': [195, 140, 125, 110, 100, 95],
    'ride': [210, 165, 150, 135, 120, 115],
    'cart': [250, 200, 180, 160, 145, 135],
    'spintop': [95, 75, 70, 60, 55, 50],
    'finger': [160, 130, 115, 105, 95, 85],
    'stacker': [350, 280, 250, 225, 205, 190],
    'xo': [325, 260, 235, 210, 190, 175],
    'bank': [520, 415, 375, 335, 305, 280],
    'coasterstand': [460, 370, 330, 295, 265, 250],
    'photoframe': [245, 195, 175, 155, 145, 135],
    'frame': [245, 195, 175, 155, 145, 135],
    'phonestand': [215, 175, 155, 140, 125, 120],
    'phone': [215, 175, 155, 140, 125, 120],
    'organizer': [400, 320, 290, 260, 235, 220],
    'bookend': [185, 145, 135, 120, 105, 100],
    'napkin': [225, 180, 160, 145, 130, 120],
    'tissue': [595, 475, 430, 380, 345, 320],
    'rahle': [260, 205, 185, 165, 150, 140],
    'sleeve': [140, 110, 100, 90, 80, 75],
    'dates': [405, 325, 295, 260, 235, 220],
    'hook': [160, 125, 115, 100, 95, 85],
    'nameplate': [190, 150, 135, 120, 110, 100],
}


def prices_for(key):
    """سعر المنتج حسب مجموعته. «quote» = السعر ظاهر والطلب بـ«اطلب سعر» من غير سلة ولا دفع مقدّم،
    لحد ما المنتج يتجرّب على المكنة والمالك يفتح شراؤه من السوبر أدمن."""
    prices = PRICES.get(key.rsplit('-', 1)[0])
    if prices is None:
        return None
    return (ramadan3d.by_qty if isinstance(prices, list) else ramadan3d.one_price)(prices, quote=True)


def _update_price(item, key):
    """💰 يحط السعر للي مالوش، ويحدّث أول سعر اتزرع. سعر الأدمن (حتى لو فاضي) وفتح الشراء مابيتلمسوش."""
    opts, prices = item.options or {}, prices_for(key)
    current, first = opts.get('prices'), _FIRST_PRICES.get(key.rsplit('-', 1)[0])
    if prices is None:
        return
    if current is not None:
        if not first or current.get('tiers') != ramadan3d.by_qty(first)['tiers'] or current['tiers'] == prices['tiers']:
            return
        prices = {**current, 'tiers': prices['tiers']}
    item.options = {**opts, 'prices': prices}
    item.save(update_fields=['options'])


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
    two, prices = bool(p.get('two')), prices_for(p['key'])
    return {
        'title': p['ar'], 'title_en': p['en'], 'description': p['dar'], 'description_en': p['den'],
        'category': 'gifts' if two else 'ramadan', 'icon': 'fa-cube' if two else 'fa-moon', 'sort': sort,
        'options': {'key': p['key'], 'kind': p['kind'], 'for': p['for'],
                    'sizes': [[f"{p['size']} مم", f"{p['size']} mm"], ramadan3d.SIZE_CUSTOM], 'colors': p['colors'],
                    'rev': p.get('rev', 1), 'shapes': DESIGNS if two else ramadan3d.SHAPES, 'finishes': ramadan3d.FINISHES,
                    **({'prices': prices} if prices else {})},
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
            item = have[p['key']]
            _update_price(item, p['key'])
            shots += _refresh(item, p, save)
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
