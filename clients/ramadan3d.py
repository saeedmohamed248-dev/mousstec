"""🌙 متجر رمضان 3D (mousstec.com/ramadan) — منتجات بتتطبع على مكنة Mouss Tec (Elegoo Centauri Carbon 2).

من غير موديلات جديدة: متجر واحد عادي في الكتالوج (CatalogStore) ومنتجاته CatalogItem، فـ«اطلب سعر»
والإشعارات وصفحة الطلبات في السوبر أدمن شغالين زي أي منتج. التقسيم محفوظ في CatalogItem.options:

    {"kind": "keychain", "for": ["companies", "gifts"], "key": "keychain-onion-swirl", "sizes": …, "colors": …}

* البيانات: clients/ramadan3d_products.json — والصور: clients/ramadan3d_photos/<key>.webp
* الزرع: ``manage.py setup_ramadan_store`` (بيتشغّل لوحده في النشر، وآمن يتكرر: مابيكتبش فوق تعديلات الأدمن).
* إخفاء رمضان بعد الموسم (الصفحة + البانر في الرئيسية): شيل «is_active» من المتجر في الأدمن.
"""
import json
from pathlib import Path

from django.utils.translation import gettext_lazy as _

STORE_SLUG = 'ramadan-3d'
_BASE = Path(__file__).resolve().parent
PRODUCTS_FILE = _BASE / 'ramadan3d_products.json'
PHOTOS_DIR = _BASE / 'ramadan3d_photos'
STORAGE_DIR = 'catalog/ramadan'

# لمين المنتج — الفلتر الرئيسي في الصفحة: (المفتاح، الاسم، جملة، أيقونة)
AUDIENCES = (
    ('companies', _('للشركات'), _('لوجوك على هدية رمضان لعملائك وموظفينك'), 'fa-building'),
    ('gifts', _('للأفراد'), _('أسماء وهدايا لحبايبك وأصحابك'), 'fa-gift'),
    ('personal', _('للاستخدام الشخصي'), _('زينة بيتك وسفرتك ومطبخك'), 'fa-house'),
)
# نوع المنتج: (المفتاح، الاسم)
KINDS = (
    ('keychain', _('ميداليات فوانيس')), ('name', _('ميداليات أسماء')), ('business', _('فوانيس دعاية')),
    ('magnet', _('مغناطيس تلاجة')), ('ornament', _('زينة تعليق')), ('coaster', _('كوسترات')),
    ('topper', _('توبر كيك')), ('cutter', _('قطّاعات بسكويت')), ('bookmark', _('فواصل كتب')),
    ('tag', _('تاجات هدايا')),
    ('lantern', _('فوانيس كبيرة')), ('cups', _('كوبايات ومجات')), ('table', _('أطباق ومناديل')),
    ('stand', _('ستاندات')), ('figure', _('مجسمات')), ('toys', _('ألعاب')), ('decor', _('ديكور')),
)
AUDIENCE_KEYS = tuple(a[0] for a in AUDIENCES)
KIND_KEYS = tuple(k[0] for k in KINDS)

STORE = {
    'sector': 'printing', 'name': 'رمضان 3D', 'name_en': 'Ramadan 3D',
    'tagline': 'فوانيس وزينة وهدايا رمضان مطبوعة 3D', 'tagline_en': '3D printed Ramadan lanterns, decor and gifts',
    'description': 'فوانيس وميداليات وزينة وهدايا رمضان بتتصمم وتتطبع 3D عند Mouss Tec، باسمك أو بلوجو شركتك.',
    'description_en': 'Ramadan lanterns, keychains, decor and gifts designed and 3D printed by Mouss Tec, '
                      'with your name or company logo.',
    'icon': 'fa-moon', 'color': '#A3182A', 'sort': 0,
}
SIZE_CUSTOM = ['مقاس خاص', 'Custom size']      # نفس catalog_options.CUSTOM_SIZE — معاه المقاس بالسنتي إجباري
SHAPES = [['زي الصورة', 'As pictured'], ['باسم أو لوجو من عندي', 'With my name or logo']]
FINISHES = [['خامة PLA', 'PLA'], ['خامة PETG (بتستحمل الحرارة أكتر)', 'PETG (more heat resistant)']]

# 💰 الأسعار حسب الكمية (سعيد وافق على جدول التسعير، ٣١ ديسمبر ٢٠٢٦) — [من، لحد (None = وأكتر)، السعر بالجنيه].
#    الميداليات والقطع الصغيرة بالقطعة، والكوستر بالطقم (٤ قطع).
#    بتتحفظ في CatalogItem.options['prices'] ⇒ تعديلها من الأدمن مابيترجعش في النشر الجاي.
def by_qty(prices, unit='piece', **extra):
    """٦ أسعار (١ / ١٠ / ٥٠ / ١٠٠ / ٥٠٠ / ١٠٠٠ قطعة) ⇒ شرايح السلة وصفحة المنتج."""
    starts = (1, 10, 50, 100, 500, 1000)
    ends = [n - 1 for n in starts[1:]] + [None]
    return {'unit': unit, 'tiers': [list(t) for t in zip(starts, ends, prices, strict=True)], **extra}


def one_price(price, unit='piece', **extra):
    """سعر واحد مهما كانت الكمية (الحاجات اللي بتتباع مفرد)."""
    return {'unit': unit, 'tiers': [[1, None, price]], **extra}


_KEYCHAIN_PRICES = {'unit': 'piece', 'tiers': [[1, 10, 90], [11, 50, 75], [51, 99, 60], [100, 149, 50],
                                               [150, 499, 40], [500, 999, 35], [1000, None, 30]]}
# ✍️ ميدالية الاسم: القطعة من ١ لـ ١٠ بـ ١٥٥ — والكميات الأكبر زي باقي الميداليات
_NAME_PRICES = {'unit': 'piece', 'tiers': [[1, 10, 155], *_KEYCHAIN_PRICES['tiers'][1:]]}
PRICES = {
    'keychain': _KEYCHAIN_PRICES, 'name': _NAME_PRICES, 'business': _KEYCHAIN_PRICES,
    # 🏢 اللي الشركات بتطلبه بكميات: السعر بيقل مع الكمية
    'coaster': by_qty([249, 235, 225, 215, 205, 195], 'set4'),
    'magnet': by_qty([45, 35, 32, 30, 27, 25]),
    'ornament': by_qty([40, 35, 32, 30, 28, 25]),
    'bookmark': by_qty([30, 25, 20, 18, 16, 15]),
    'tag': by_qty([30, 25, 22, 20, 18, 17]),
    # 🛍️ اللي بيتباع مفرد: سعر واحد
    'topper': one_price(40), 'cutter': one_price(35),
}
# أسعار قديمة اتزرعت قبل كده — لو المنتج لسه عليها (الأدمن ماغيّرهاش) الزرع بيحدّثها للسعر الجديد
_OLD_KEYCHAIN = {'unit': 'piece', 'tiers': [[1, 10, 90], [11, 50, 75], [51, 99, 60], [100, 149, 50], [150, None, 40]]}
_OLD_PRICES = {
    'keychain': [_OLD_KEYCHAIN], 'business': [_OLD_KEYCHAIN],
    'name': [_OLD_KEYCHAIN, {'unit': 'piece', 'tiers': [[1, 10, 155], *_OLD_KEYCHAIN['tiers'][1:]]}],
    'coaster': [{'unit': 'set4', 'tiers': [[1, 10, 445], [11, 25, 400], [26, None, 360]]},
                by_qty([395, 315, 285, 255, 230, 215], 'set4')],
    'magnet': [by_qty([50, 35, 35, 30, 25, 25])], 'ornament': [by_qty([50, 40, 35, 35, 30, 30])],
    'topper': [by_qty([40, 30, 30, 25, 25, 20])], 'cutter': [by_qty([35, 25, 25, 20, 20, 20])],
    'bookmark': [by_qty([30, 25, 20, 20, 15, 15])], 'tag': [by_qty([30, 25, 25, 20, 20, 20])],
}


def _prices_for(kind):
    spec = PRICES.get(kind)
    return {'unit': spec['unit'], 'tiers': [list(t) for t in spec['tiers']]} if spec else None


def _needs_price_update(options, kind):
    current = options.get('prices')
    if current is None:
        return True
    return current != _prices_for(kind) and current in _OLD_PRICES.get(kind, [])


def price_info(item):
    """شرايح السعر للعرض (الكارت وصفحة المنتج)، أو None لو المنتج من غير سعر."""
    prices = (item.options or {}).get('prices') or {}
    tiers = [t for t in prices.get('tiers') or [] if isinstance(t, (list, tuple)) and len(t) == 3]
    if not tiers:
        return None
    rows = [{'lo': lo, 'hi': hi, 'price': price} for lo, hi, price in tiers]
    return {'set': prices.get('unit') == 'set4', 'first': rows[0]['price'], 'rows': rows,
            'single': len(rows) == 1}


def load_products(path=PRODUCTS_FILE):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def item_fields(p, sort):
    size = [f"{p['w']} × {p['h']} مم", f"{p['w']} × {p['h']} mm"]
    options = {'key': p['key'], 'kind': p['kind'], 'for': p['for'], 'sizes': [size, SIZE_CUSTOM],
               'colors': p['colors'], 'shapes': SHAPES, 'finishes': FINISHES}
    if _prices_for(p['kind']):
        options['prices'] = _prices_for(p['kind'])
    return {
        'title': p['ar'], 'title_en': p['en'], 'description': p['dar'], 'description_en': p['den'],
        'category': 'ramadan', 'icon': 'fa-moon', 'sort': sort, 'options': options,
    }


def seed(Store, Item, storage=None, photos=True):
    """يزرع المتجر والمنتجات الناقصة والصور الناقصة بس. بيرجّع (منتجات جديدة، صور جديدة)."""
    from django.core.files.base import ContentFile
    if storage is None:
        from django.core.files.storage import default_storage as storage
    store, _created = Store.objects.get_or_create(slug=STORE_SLUG, defaults={**STORE, 'is_active': True})
    # المفتاح في options ⇒ تغيير الاسم من الأدمن مايعملش نسخة تانية من نفس المنتج
    have = {(it.options or {}).get('key'): it for it in Item.objects.filter(store=store)}
    new = shots = 0
    for sort, p in enumerate(load_products()):
        item = have.get(p['key'])
        if item is None:
            item = Item.objects.create(store=store, **item_fields(p, sort))
            new += 1
        elif _prices_for(p['kind']) and _needs_price_update(item.options or {}, p['kind']):
            # 💰 المنتجات اللي اتزرعت قبل الأسعار (أو بسعر قديم) — مابنكتبش فوق سعر حطّه الأدمن
            item.options = {**(item.options or {}), 'prices': _prices_for(p['kind'])}
            item.save(update_fields=['options'])
        if photos and not item.image:
            src = PHOTOS_DIR / f"{p['key']}.webp"
            if src.exists():
                item.image.name = storage.save(f"{STORAGE_DIR}/{p['key']}.webp", ContentFile(src.read_bytes()))
                item.save(update_fields=['image'])
                shots += 1
    return new, shots


def active_store(slug=STORE_SLUG):
    """المتجر لو ظاهر، وإلا None (بعد الموسم أو قبل أول زرع)."""
    from clients.models import CatalogStore
    return CatalogStore.objects.filter(slug=slug, is_active=True).first()
