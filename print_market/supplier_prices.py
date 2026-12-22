"""📒 البحث في دفتر أسعار الموردين — من شاشة طلب التسعير ومن وصلة Claude.

أقرب مطابقة: كلمات الطلب في الصنف/الفئة/الخامة/المقاس/التشطيب، والكمية جوه شريحة السعر،
والسعر لسه ساري. سعر العميل = سعر المورد + ٢٠٪ (قاعدة سعيد).
"""
import re

from django.db.models import Q
from django.utils import timezone

_FIELDS = ('item', 'category', 'material', 'size', 'finishing', 'colors')
_STOP = {'من', 'في', 'على', 'عن', 'مع', 'او', 'أو', 'و', 'لون', 'عدد', 'the', 'and', 'for'}


def _tokens(text):
    words = re.findall(r'[\w]+', (text or '').lower())
    return [w for w in words if len(w) > 1 and not w.isdigit() and w not in _STOP][:12]


def parse_qty(text):
    """«500 كارت» أو «١٠٠٠» ⇒ رقم، وإلا None."""
    digits = (text or '').translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    m = re.search(r'\d+', digits.replace(',', ''))
    return int(m.group()) if m else None


def valid_prices(qs=None):
    from .models import SupplierPrice
    qs = SupplierPrice.objects.all() if qs is None else qs
    today = timezone.localdate()
    return qs.filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today))


def find_supplier_prices(text, qty=None, *, limit=5, include_expired=False):
    """أقرب أسعار للنص ده (والكمية لو معروفة)، الأحسن مطابقة والأحدث الأول."""
    from .models import SupplierPrice
    words = _tokens(text)
    if not words:
        return []
    cond = Q()
    for w in words:
        for f in _FIELDS:
            cond |= Q(**{f'{f}__icontains': w})
    qs = SupplierPrice.objects.filter(cond).select_related('shop')
    if not include_expired:
        qs = valid_prices(qs)
    if qty:
        qs = qs.filter(min_qty__lte=qty).filter(Q(max_qty__isnull=True) | Q(max_qty__gte=qty))
    rows = list(qs.order_by('-quoted_on', '-id')[:200])

    def score(p):
        hay = ' '.join(str(getattr(p, f) or '') for f in _FIELDS).lower()
        return sum(1 for w in words if w in hay)

    rows.sort(key=lambda p: (-score(p), -p.quoted_on.toordinal(), -p.pk))
    return rows[:limit]


def as_dict(p):
    return {'price_id': p.pk, 'supplier': p.supplier_display, 'supplier_phone': p.supplier_phone,
            'category': p.category, 'item': p.item, 'specs': p.specs, 'unit': p.unit,
            'min_qty': p.min_qty, 'max_qty': p.max_qty, 'supplier_unit_price': p.unit_price,
            'customer_unit_price_plus_20': p.customer_unit_price, 'currency': p.currency,
            'quoted_on': p.quoted_on, 'valid_until': p.valid_until, 'is_valid': p.is_valid,
            'source': p.source, 'notes': p.notes}


def note_line(p):
    """سطر «استخدم السعر ده» في ملاحظات طلب التسعير."""
    from django.utils.translation import gettext as _
    return _('💰 سعر مورد: %(s)s — %(u)s %(c)s للوحدة (%(d)s)، للعميل %(cu)s %(c)s (+20%%). [سعر #%(id)s]') % {
        's': p.supplier_display, 'u': p.unit_price.normalize(), 'c': p.currency, 'd': p.quoted_on,
        'cu': p.customer_unit_price, 'id': p.pk}


def append_to_notes(notes, price_id, limit=3000):
    from .models import SupplierPrice
    p = SupplierPrice.objects.select_related('shop').filter(pk=int(price_id)).first() if str(price_id).isdigit() else None
    if p is None:
        return notes
    return f'{notes or ""}\n{note_line(p)}'.strip()[:limit]
