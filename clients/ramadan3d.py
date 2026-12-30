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
    ('stand', _('ستاندات')), ('figure', _('مجسمات')), ('toys', _('ألعاب')),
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


def load_products(path=PRODUCTS_FILE):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def item_fields(p, sort):
    size = [f"{p['w']} × {p['h']} مم", f"{p['w']} × {p['h']} mm"]
    return {
        'title': p['ar'], 'title_en': p['en'], 'description': p['dar'], 'description_en': p['den'],
        'category': 'ramadan', 'icon': 'fa-moon', 'sort': sort,
        'options': {'key': p['key'], 'kind': p['kind'], 'for': p['for'], 'sizes': [size, SIZE_CUSTOM],
                    'colors': p['colors'], 'shapes': SHAPES, 'finishes': FINISHES},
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
