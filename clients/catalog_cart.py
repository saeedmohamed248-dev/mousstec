"""🛒 سلة الكتالوج — للمنتجات اللي عليها سعر بشرايح الكمية (دلوقتي ميداليات وكوستر رمضان 3D).

* السلة في الـ session (العميل مش لازم يكون مسجّل): ``[{"code": "<item_code>", "qty": 12, "text": "مريم", "color": "red"}]``
* السعر بيتحسب من ``CatalogItem.options['prices']`` (نفس اللي ظاهر في صفحة المنتج — clients/ramadan3d.price_info).
* 💰 الشريحة بتتحسب على مجموع الكمية للمنتجات اللي ليها نفس جدول الأسعار: ٥ ميداليات فانوس + ٦ ميداليات اسم
  = ١١ قطعة ⇒ كلهم بسعر شريحة ١١–٥٠. كده الشركة اللي بتطلب كذا تصميم بتاخد سعر الكمية.
* السعر بيتحسب تاني من الداتابيز وقت الطلب — مش من اللي في الـ session ولا من الفورم.
"""
from __future__ import annotations

from django.utils.translation import gettext as _

SESSION_KEY = 'catalog_cart'
MAX_LINES = 30
MAX_QTY = 2000          # للسطر الواحد
TEXT_MAX = 60           # الاسم/الكلام اللي يتطبع
# أنواع لازم يتكتب لها الاسم اللي يتطبع (ميدالية الاسم من غير اسم مالهاش معنى)
TEXT_REQUIRED_KINDS = ('name',)
TEXT_KINDS = ('name', 'business', 'keychain')


def item_prices(item):
    """جدول الأسعار الصالح للشراء {'unit', 'tiers'} أو None (من غير سعر، أو سعره للعرض بس ⇒ «اطلب سعر»)."""
    prices = (item.options or {}).get('prices') or {}
    if prices.get('quote'):
        return None
    tiers = []
    for t in prices.get('tiers') or []:
        if not (isinstance(t, (list, tuple)) and len(t) == 3):
            return None
        lo, hi, price = t
        if not (isinstance(lo, int) and (hi is None or isinstance(hi, int)) and isinstance(price, (int, float))):
            return None
        if price <= 0:
            return None
        tiers.append((lo, hi, price))
    if not tiers:
        return None
    return {'unit': prices.get('unit') or 'piece', 'tiers': tiers}


def tier_price(tiers, qty):
    """سعر الوحدة للكمية دي. أقل من أول شريحة ⇒ سعر أول شريحة؛ بعد آخر شريحة ⇒ سعر آخر شريحة."""
    for lo, hi, price in tiers:
        if qty >= lo and (hi is None or qty <= hi):
            return price
    if qty < tiers[0][0]:
        return tiers[0][2]
    return tiers[-1][2]


def _clean_qty(raw):
    try:
        qty = int(str(raw).strip().translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')))
    except (TypeError, ValueError):
        return 0
    return max(0, min(qty, MAX_QTY))


def get_cart(request):
    raw = request.session.get(SESSION_KEY) or []
    out = []
    for e in raw if isinstance(raw, list) else []:
        if isinstance(e, dict) and e.get('code') and _clean_qty(e.get('qty')) > 0:
            out.append({'code': str(e['code']), 'qty': _clean_qty(e['qty']),
                        'text': str(e.get('text') or '')[:TEXT_MAX], 'color': str(e.get('color') or '')[:30]})
    return out[:MAX_LINES]


def save_cart(request, cart):
    request.session[SESSION_KEY] = cart[:MAX_LINES]
    request.session.modified = True


def cart_count(request):
    return len(get_cart(request))


def add_to_cart(request, item, qty, text='', color=''):
    """يضيف سطر (أو يزوّد الكمية لو نفس المنتج بنفس الاسم واللون). بيرجّع رسالة خطأ أو ''."""
    if item_prices(item) is None:
        return _('المنتج ده من غير سعر ثابت — اطلب سعر وهنكلمك.')
    qty = _clean_qty(qty)
    if qty < 1:
        return _('اكتب الكمية (رقم من ١ لفوق).')
    text = ' '.join((text or '').split())[:TEXT_MAX]
    kind = (item.options or {}).get('kind', '')
    if kind in TEXT_REQUIRED_KINDS and not text:
        return _('اكتب الاسم اللي عايزه يتطبع على الميدالية.')
    cart = get_cart(request)
    code = str(item.item_code)
    for e in cart:
        if e['code'] == code and e['text'] == text and e['color'] == color:
            e['qty'] = min(e['qty'] + qty, MAX_QTY)
            save_cart(request, cart)
            return ''
    if len(cart) >= MAX_LINES:
        return _('السلة فيها منتجات كتير — كمّل الطلب ده الأول.')
    cart.append({'code': code, 'qty': qty, 'text': text, 'color': color})
    save_cart(request, cart)
    return ''


def price_lines(entries):
    """entries: [(item, qty, text, color_label)] ⇒ (lines, total).

    كل سطر: dict فيه المنتج والكمية وسعر الوحدة حسب الشريحة (على مجموع الكمية لنفس جدول الأسعار) والإجمالي.
    المنتجات اللي اتشال سعرها أو اتقفلت بتتشال من الحساب.
    """
    rows = []
    pooled = {}
    for item, qty, text, color in entries:
        spec = item_prices(item)
        if spec is None or qty < 1:
            continue
        key = (spec['unit'], tuple(spec['tiers']))
        pooled[key] = pooled.get(key, 0) + qty
        rows.append((item, qty, text, color, spec, key))
    lines, total = [], 0
    for item, qty, text, color, spec, key in rows:
        unit_price = tier_price(spec['tiers'], pooled[key])
        line_total = unit_price * qty
        total += line_total
        lines.append({
            'item': item, 'item_id': item.pk, 'code': str(item.item_code), 'title': item.title,
            'kind': (item.options or {}).get('kind', ''), 'unit': spec['unit'], 'qty': qty,
            'group_qty': pooled[key], 'price': unit_price, 'line_total': line_total,
            'text': text, 'color': color,
        })
    return lines, total


def snapshot(lines):
    """نسخة ثابتة من السطور تتحفظ على الطلب (لو السعر أو الاسم اتغيّر بعدين الطلب يفضل زي ما هو)."""
    return [{k: line[k] for k in ('item_id', 'code', 'title', 'kind', 'unit', 'qty', 'price', 'line_total',
                                  'text', 'color')} for line in lines]
