"""🧊 متجر منتجات الـ3D العام (mousstec.com/3d) — ألعاب وديكور ومكتب ومطبخ… من غير أي حاجة سيارات.

أخو متجر رمضان (clients/ramadan3d.py) بنفس الفكرة: متجر كتالوج عادي من غير موديلات جديدة، والتقسيم في
CatalogItem.options (kind / for / key). الفرق إن الصور روابط من إعلانات صاحب المنصة على نون، فالسيرفر
بينزّلها ويصغّرها وقت النشر. المنتج مابيظهرش في الصفحة غير لما صورته توصل، واللي فشل بيتجرّب النشر اللي بعده.
"""
import io
import logging
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from django.utils.translation import gettext_lazy as _

from clients import ramadan3d

logger = logging.getLogger('mouss_tec_core')

STORE_SLUG = 'mousstec-3d'
PRODUCTS_FILE = Path(__file__).resolve().parent / 'shop3d_products.json'
STORAGE_DIR = 'catalog/3d'
IMAGE_HOSTS = ('z.nooncdn.com',)      # الروابط من ملف في المشروع، والقفل ده عشان محدش يضيف مصدر تاني بالغلط
IMAGE_MAX = 8 * 1024 * 1024

KINDS = (
    ('toys', _('ألعاب')), ('decor', _('ديكور')), ('desk', _('للمكتب')), ('kitchen', _('للمطبخ')),
    ('bath', _('للحمام')), ('jewelry', _('مجوهرات وإكسسوارات')), ('tech', _('موبايل وأجهزة')),
    ('cups', _('كوبايات ومجات')), ('table', _('أطباق ومناديل')), ('stand', _('ستاندات')), ('figure', _('مجسمات')),
    ('tools', _('أدوات وتنظيم')), ('garden', _('للجنينة')), ('hobby', _('هوايات')),
)
KIND_KEYS = tuple(k[0] for k in KINDS)
# نفس فئات رمضان بجمل مناسبة للمنتجات العامة
AUDIENCES = (
    ('companies', _('للشركات'), _('مكاتب مرتّبة وهدايا بلوجو شركتك'), 'fa-building'),
    ('gifts', _('للأفراد'), _('ألعاب وهدايا لحبايبك وأصحابك'), 'fa-gift'),
    ('personal', _('للاستخدام الشخصي'), _('حاجات عملية لبيتك ومطبخك'), 'fa-house'),
)

STORE = {
    'sector': 'printing', 'name': 'منتجات 3D', 'name_en': '3D products',
    'tagline': 'ألعاب وديكور وأدوات مطبوعة 3D', 'tagline_en': '3D printed toys, decor and tools',
    'description': 'ألعاب وديكور وأدوات للمكتب والمطبخ والبيت بتتطبع 3D عند Mouss Tec باللون اللي تختاره.',
    'description_en': 'Toys, decor and tools for the desk, kitchen and home, 3D printed by Mouss Tec in your colour.',
    'icon': 'fa-cube', 'color': '#12468F', 'sort': 0,
}
SIZES = [['زي الصورة', 'As pictured'], ramadan3d.SIZE_CUSTOM]
COLORS = ['black', 'white', 'navy', 'red', 'green', 'yellow', 'orange', 'pink', 'purple', 'grey', 'gold', 'silver']


def prices_for(p):
    """💰 سعر المنتج على نون (سعيد، ٣١ ديسمبر ٢٠٢٦؛ والتلاتة اللي مالهمش سعر هناك من التكلفة): سعر واحد، أو None. اللي معروض للبيع فعلاً على نون («sell»)
    بيتشري من الموقع، والباقي سعره ظاهر والطلب بـ«اطلب سعر» لحد ما المالك يفتح شراؤه من السوبر أدمن."""
    if not p.get('price'):
        return None
    return ramadan3d.one_price(p['price'], **({} if p.get('sell') else {'quote': True}))


def _update_price(item, p):
    """💰 يحط السعر للي مالوش، ويحدّث سعرنا القديم («was» في الملف). سعر الأدمن (حتى لو فاضي) وفتح الشراء مابيتلمسوش."""
    opts, new = item.options or {}, prices_for(p)
    current = opts.get('prices')
    if new is None:
        return
    if current is not None:
        if not p.get('was') or current.get('tiers') != [[1, None, p['was']]]:
            return
        new = {**current, 'tiers': new['tiers']}
    item.options = {**opts, 'prices': new}
    item.save(update_fields=['options'])


def item_fields(p, sort):
    prices = prices_for(p)
    return {
        'title': p['ar'], 'title_en': p['en'], 'description': p['dar'], 'description_en': p['den'],
        'category': 'gifts', 'icon': 'fa-cube', 'sort': sort,
        'options': {'key': p['key'], 'kind': p['kind'], 'for': p['for'], 'sizes': SIZES, 'colors': COLORS,
                    'shapes': ramadan3d.SHAPES, 'finishes': ramadan3d.FINISHES,
                    **({'prices': prices} if prices else {})},
    }


def fetch_image(url):
    """الصورة WEBP مصغّرة، أو None لو الرابط مش مسموح أو التنزيل فشل (بنحاول تاني النشر الجاي)."""
    parts = urlparse(url)
    if parts.scheme != 'https' or parts.hostname not in IMAGE_HOSTS:
        return None
    try:
        from PIL import Image
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (MoussTec catalog import)'})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(IMAGE_MAX + 1)
        if len(raw) > IMAGE_MAX:
            return None
        img = Image.open(io.BytesIO(raw)).convert('RGB')
        img.thumbnail((1000, 1000))
        out = io.BytesIO()
        img.save(out, 'WEBP', quality=84, method=5)
        return out.getvalue()
    except Exception as e:  # noqa: BLE001 — صورة واحدة ماتوقّفش الباقي ولا النشر
        logger.warning('[SHOP3D] image failed %s: %s', url, e)
        return None


def seed(Store, Item, storage=None, fetch=fetch_image):
    """المنتجات الناقصة والصور الناقصة بس. بيرجّع (منتجات جديدة، صور جديدة، صور فشلت)."""
    from django.core.files.base import ContentFile
    if storage is None:
        from django.core.files.storage import default_storage as storage
    store, _created = Store.objects.get_or_create(slug=STORE_SLUG, defaults={**STORE, 'is_active': True})
    have = {(it.options or {}).get('key'): it for it in Item.objects.filter(store=store)}
    new = shots = failed = 0
    for sort, p in enumerate(ramadan3d.load_products(PRODUCTS_FILE)):
        item = have.get(p['key'])
        if item is None:
            item = Item.objects.create(store=store, **item_fields(p, sort))
            new += 1
        else:
            _update_price(item, p)
        if fetch is None or item.image or failed >= 10:      # النت مقطوع ⇒ مانعطّلش النشر على ١٣٠ محاولة
            continue
        data = fetch(p['image'])
        if data is None:
            failed += 1
            continue
        item.image.name = storage.save(f"{STORAGE_DIR}/{p['key']}.webp", ContentFile(data))
        item.save(update_fields=['image'])
        shots += 1
    return new, shots, failed


def visible_items(store):
    return store.items.filter(is_active=True).exclude(image='').exclude(image__isnull=True)
