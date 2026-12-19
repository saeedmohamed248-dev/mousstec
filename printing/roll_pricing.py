"""📏 حسبة تسعير الرول بالمتر الطولي (printing.models.RollCostProfile).

الحسبة في خطوات واضحة، وكل بند بيطلع لوحده بمعادلته:
    تكلفة المتر المطبوع = فيلم + حبر ملون + أبيض + بودر + إهلاك الهيد + (كهربا + عمالة + إيجار) ÷ أمتار الشهر
    + الهدر (% من اللي فوق) + احتياطي إعادة الطباعة (% من اللي فوق) = تكلفة المتر الحقيقية
ومن رص التصميمات على العرض الصافي للرول بيطلع: كام متر طولي، وكام قطعة في المتر، وتكلفة وسعر القطعة.

⚠️ «إحنا مش بنحدد أسعار حد» (المالك): مفيش أي رقم افتراضي هنا. أي خانة مش متسجلة بتطلع «مش متسجل»
والبند ده مابيتحسبش، والإجمالي مابيطلعش لحد ما المطبعة تكمّل مدخلاتها.

وضعين منفصلين:
* تسعير المطبعة لنفسها: سعرها هي (sell_price_per_m) من غير أي إضافة.
* تسعير Mouss Tec لعميل (platform_customer_price): سعر المطبعة × نسبة المنصة (قاعدة المالك ٢٠٪) —
  مابيظهرش للمطبعة خالص.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

CENT = Decimal('0.01')
HUNDRED = Decimal('100')
THOUSAND = Decimal('1000')
MAX_PIECES = 100_000          # حماية من أرقام غلط (مفيش شغلانة بالحجم ده)
MAX_DESIGNS = 20


def _q(v):
    return None if v is None else Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def _label(profile, name):
    return str(profile._meta.get_field(name).verbose_name)


def parse_decimal(raw, *, label, allow_blank=True, positive=False):
    """رقم من فورم (بيقبل الأرقام العربية والفاصلة) — فاضي = None."""
    s = str(raw or '').strip().translate(str.maketrans('٠١٢٣٤٥٦٧٨٩٫،', '0123456789..')).replace(',', '')
    if not s:
        if allow_blank:
            return None
        raise ValidationError(_("اكتب %(f)s.") % {'f': label})
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValidationError(_("«%(f)s» لازم يبقى رقم.") % {'f': label})
    if not v.is_finite() or v < 0 or (positive and v == 0):
        raise ValidationError(_("«%(f)s» لازم يبقى رقم أكبر من صفر.") % {'f': label})
    return v


# ─────────────────────────────────────────────────────────────────────
# 💰 تكلفة المتر — بند بند
# ─────────────────────────────────────────────────────────────────────
@dataclass
class CostLine:
    key: str
    label: str
    formula: str = ''
    value: Decimal | None = None
    missing: list = field(default_factory=list)

    @property
    def display(self):
        return _q(self.value)


@dataclass
class MeterCost:
    lines: list
    per_meter: Decimal | None            # None = المدخلات مش كاملة
    missing: list                        # أسامي الخانات الناقصة (من غير تكرار)

    @property
    def complete(self):
        return self.per_meter is not None


def _need(profile, *names):
    """(القيم، الناقص) — القيمة الفاضية ناقصة، مش صفر."""
    vals = [getattr(profile, n) for n in names]
    missing = [_label(profile, n) for n, v in zip(names, vals) if v is None]
    return vals, missing


def _ratio_line(profile, key, label, num, den, fmt):
    (a, b), missing = _need(profile, num, den)
    if not missing and b == 0:
        missing = [_label(profile, den)]
    if missing:
        return CostLine(key, label, missing=missing)
    return CostLine(key, label, fmt.format(a=_num(a), b=_num(b)), Decimal(a) / Decimal(b))


def _consumption_line(profile, key, label, qty_name, price_name, unit):
    """استهلاك (مل أو جرام للمتر) × سعر (اللتر أو الكيلو) ÷ 1000."""
    (q, p), missing = _need(profile, qty_name, price_name)
    if missing:
        return CostLine(key, label, missing=missing)
    return CostLine(key, label, f"{_num(q)} {unit} × {_num(p)} ÷ 1000", Decimal(q) * Decimal(p) / THOUSAND)


def _num(v):
    """رقم مقروء من غير أصفار زيادة: 2500.00 ⇒ 2,500 و 0.50 ⇒ 0.5"""
    s = f"{Decimal(v):,f}"
    return s.rstrip('0').rstrip('.') if '.' in s else s


def meter_cost(profile) -> MeterCost:
    lines = [
        _ratio_line(profile, 'film', _("الفيلم/الورق"), 'film_roll_price', 'film_roll_length_m', "{a} ÷ {b} " + _("متر")),
        _consumption_line(profile, 'ink', _("الحبر الملون"), 'ink_cmyk_ml_per_m', 'ink_cmyk_price_per_liter', _("مل")),
    ]
    if profile.uses_white():
        lines.append(_consumption_line(profile, 'white', _("الحبر الأبيض"), 'ink_white_ml_per_m',
                                       'ink_white_price_per_liter', _("مل")))
    if profile.uses_powder():
        lines.append(_consumption_line(profile, 'powder', _("البودر"), 'powder_g_per_m', 'powder_price_per_kg', _("جم")))
    lines.append(_ratio_line(profile, 'head', _("إهلاك الهيد"), 'head_price', 'head_life_m', "{a} ÷ {b} " + _("متر")))
    for key, label, name in (('electricity', _("الكهربا"), 'monthly_electricity'),
                             ('labor', _("العمالة"), 'monthly_labor'),
                             ('rent', _("الإيجار"), 'monthly_rent')):
        lines.append(_ratio_line(profile, key, label, name, 'monthly_meters', "{a} ÷ {b} " + _("متر في الشهر")))

    printed = None if any(ln.value is None for ln in lines) else sum((ln.value for ln in lines), Decimal('0'))
    w = profile.waste_percent
    waste = CostLine('waste', _("الهدر"), missing=[] if w is not None else [_label(profile, 'waste_percent')])
    if w is not None and printed is not None:
        waste.formula, waste.value = f"{_num(w)}% × {_q(printed)}", printed * Decimal(w) / HUNDRED
    lines.append(waste)
    r = profile.reprint_percent
    reprint = CostLine('reprint', _("احتياطي إعادة الطباعة"), missing=[] if r is not None else [_label(profile, 'reprint_percent')])
    if r is not None and waste.value is not None:
        base = printed + waste.value
        reprint.formula, reprint.value = f"{_num(r)}% × {_q(base)}", base * Decimal(r) / HUNDRED
    lines.append(reprint)

    missing = list(dict.fromkeys(m for ln in lines for m in ln.missing))
    total = None if missing else sum((ln.value for ln in lines), Decimal('0'))
    return MeterCost(lines, total, missing)


def margin_percent(cost, price):
    """ربح المطبعة كنسبة من سعر البيع."""
    if cost is None or price in (None, 0):
        return None
    return ((Decimal(price) - Decimal(cost)) / Decimal(price) * HUNDRED).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


def _tiers(profile, tiers=None):
    """شرايح الكمية [(من متر، سعر المتر)] مترتبة — من المدخلات أو من الداتابيز."""
    if tiers is None:
        tiers = [(t.min_meters, t.price_per_m) for t in profile.tiers.all()] if profile.pk else []
    return sorted(((Decimal(m), Decimal(p)) for m, p in tiers), key=lambda t: t[0])


def check_tier_prices(profile, tiers, cost: MeterCost | None = None):
    """كل شريحة: مش أقل من «أقل سعر للمتر»، ومش أقل من التكلفة من غير تأكيد صريح. بيرجّع رسايل الغلط."""
    cost = cost or meter_cost(profile)
    errors = []
    for m, p in _tiers(profile, tiers):
        if profile.floor_price_per_m is not None and p < profile.floor_price_per_m:
            errors.append(_("شريحة %(m)s متر: السعر (%(p)s) أقل من أقل سعر للمتر (%(f)s).")
                          % {'m': _num(m), 'p': _q(p), 'f': _q(profile.floor_price_per_m)})
        elif cost.complete and p < cost.per_meter and not profile.below_cost_confirmed:
            errors.append(_("⛔ شريحة %(m)s متر: السعر (%(p)s) أقل من تكلفة المتر (%(c)s). لو ده مقصود علّم "
                            "«موافق إن سعر البيع أقل من التكلفة».")
                          % {'m': _num(m), 'p': _q(p), 'c': _q(cost.per_meter)})
    return errors


def check_sell_price(profile, cost: MeterCost | None = None):
    """الحفظ بسعر بيع أقل من التكلفة محتاج تأكيد صريح (below_cost_confirmed)."""
    cost = cost or meter_cost(profile)
    p = profile.sell_price_per_m
    if p is None or not cost.complete:
        return
    if profile.floor_price_per_m is not None and p < profile.floor_price_per_m:
        raise ValidationError({'sell_price_per_m': _("سعر البيع (%(p)s) أقل من أقل سعر للمتر اللي حطيته (%(f)s).")
                               % {'p': _q(p), 'f': _q(profile.floor_price_per_m)}})
    if p < cost.per_meter and not profile.below_cost_confirmed:
        raise ValidationError({'sell_price_per_m': _(
            "⛔ سعر بيعك للمتر (%(p)s) أقل من تكلفته الحقيقية (%(c)s) — يعني بتخسر %(l)s في كل متر. "
            "لو ده مقصود علّم «موافق إن سعر البيع أقل من التكلفة».")
            % {'p': _q(p), 'c': _q(cost.per_meter), 'l': _q(cost.per_meter - p)}})


# ─────────────────────────────────────────────────────────────────────
# 🧩 رص التصميمات على عرض الرول (Shelf packing)
# ─────────────────────────────────────────────────────────────────────
@dataclass
class Design:
    width_cm: Decimal
    height_cm: Decimal
    per_piece: int = 1
    label: str = ''


@dataclass
class Layout:
    length_cm: Decimal
    rows: int
    usable_width_cm: Decimal
    placements: list            # [(label, w, h, rotated, per_row, count)]

    @property
    def meters(self):
        return (self.length_cm / HUNDRED).quantize(CENT, rounding=ROUND_CEILING)


def usable_width(profile):
    (w, m), missing = _need(profile, 'roll_width_cm', 'side_margin_cm')
    if missing:
        return None, missing
    net = Decimal(w) - 2 * Decimal(m)
    if net <= 0:
        raise ValidationError(_("الهامش أكبر من عرض الرول — راجع إعدادات «%(n)s».") % {'n': profile.name})
    return net, []


def nest(designs, *, pieces, width_cm, gap_cm) -> Layout:
    """رص كل نسخ التصميمات (التصميم × عدد في القطعة × عدد القطع) في صفوف على العرض الصافي.

    كل تصميم بيتلف 90° لو ده بيقصّر الطول. الصفوف الأطول الأول، والتصميمات الأقصر بتملأ الفراغ
    اللي في آخر صفوف قبلها لو ارتفاعها يسمح (First-Fit Decreasing Height). الصف المتكرر بيتحسب
    مرة واحدة × عدده، فالحسبة سريعة حتى مع آلاف القطع."""
    W, gap = Decimal(width_cm), Decimal(gap_cm)
    prepared = []
    for d in designs:
        w, h, count = Decimal(d.width_cm), Decimal(d.height_cm), int(d.per_piece) * int(pieces)
        if count <= 0:
            continue
        options = []
        for ww, hh, rot in ((w, h, False), (h, w, True)):
            if ww <= W:
                per_row = 1 + int((W - ww) // (ww + gap))
                options.append((math.ceil(count / per_row) * (hh + gap), rot, ww, hh, per_row))
        if not options:
            raise ValidationError(_("التصميم «%(l)s» (%(w)s×%(h)s سم) أعرض من العرض الصافي للرول (%(n)s سم).")
                                  % {'l': d.label or _("تصميم"), 'w': _num(w), 'h': _num(h), 'n': _num(W)})
        _len, rot, ww, hh, per_row = min(options, key=lambda o: (o[0], o[1]))
        prepared.append((hh, ww, count, rot, per_row, d.label))
    prepared.sort(key=lambda p: -p[0])

    shelves = []                 # [ارتفاع الصف، الفاضي في آخره، عدد الصفوف المتطابقة]
    placements = []
    for hh, ww, count, rot, per_row, label in prepared:
        total = count
        step = ww + gap
        for sh in shelves:       # ملء آخر الصفوف اللي قبلها (أطول أو قدّه)
            if count == 0:
                break
            fits = int(sh[1] // step) if sh[0] >= hh else 0
            if fits <= 0:
                continue
            capacity = fits * sh[2]
            if count >= capacity:
                sh[1] -= fits * step
                count -= capacity
            else:                # بيملأ جزء من الصفوف دي بس ⇒ نقسمها
                full, rest = divmod(count, fits)
                if full:
                    shelves.append([sh[0], sh[1] - fits * step, full])
                    sh[2] -= full
                if rest:
                    shelves.append([sh[0], sh[1] - rest * step, 1])
                    sh[2] -= 1
                count = 0
        if count:
            full, rest = divmod(count, per_row)
            used_full = per_row * ww + (per_row - 1) * gap
            if full:
                shelves.append([hh, W - used_full, full])
            if rest:
                shelves.append([hh, W - (rest * ww + (rest - 1) * gap), 1])
        shelves = [s for s in shelves if s[2] > 0]
        placements.append((label, ww, hh, rot, per_row, total))

    rows = sum(s[2] for s in shelves)
    length = sum(s[0] * s[2] for s in shelves) + gap * max(rows - 1, 0)
    return Layout(length, rows, W, placements)


# ─────────────────────────────────────────────────────────────────────
# 🧾 تسعير شغلانة
# ─────────────────────────────────────────────────────────────────────
@dataclass
class JobQuote:
    cost: MeterCost
    meters: Decimal | None = None          # الطول الحقيقي بعد الرص
    billable_m: Decimal | None = None      # بعد الحد الأدنى
    pieces: int | None = None
    layout: Layout | None = None
    pressing: bool = False
    price_per_m: Decimal | None = None
    price_source: str = 'profile'          # profile / tier / job
    tier_min: Decimal | None = None        # الشريحة اللي اتطبقت (من كام متر)
    cost_total: Decimal | None = None
    price_total: Decimal | None = None
    missing: list = field(default_factory=list)
    below_cost: bool = False
    min_applied: bool = False

    @property
    def complete(self):
        return not self.missing and self.price_total is not None

    @property
    def cost_per_piece(self):
        return _q(self.cost_total / self.pieces) if self.pieces and self.cost_total is not None else None

    @property
    def price_per_piece(self):
        return _q(self.price_total / self.pieces) if self.pieces and self.price_total is not None else None

    @property
    def pieces_per_meter(self):
        if not self.pieces or not self.meters:
            return None
        return (Decimal(self.pieces) / self.meters).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)

    @property
    def margin(self):
        return margin_percent(self.cost_total, self.price_total)

    @property
    def profit_total(self):
        if self.cost_total is None or self.price_total is None:
            return None
        return _q(self.price_total - self.cost_total)


def quote_job(profile, *, meters=None, designs=(), pieces=None, pressing=False, price_per_m=None,
              tiers=None) -> JobQuote:
    """تسعير شغلانة: إما بالمتر مباشرة (meters)، أو بالقطعة من رص التصميمات (designs + pieces).

    price_per_m: سعر للشغلانة دي بدل سعر المطبعة الأساسي (خصم/عرض) — مايقلش عن «أقل سعر للمتر»."""
    cost = meter_cost(profile)
    q = JobQuote(cost=cost, pressing=bool(pressing))
    missing = list(cost.missing)

    if designs:
        if not pieces or int(pieces) <= 0:
            raise ValidationError(_("اكتب عدد القطع."))
        if int(pieces) > MAX_PIECES:
            raise ValidationError(_("عدد القطع كبير قوي — راجع الرقم."))
        if len(designs) > MAX_DESIGNS:
            raise ValidationError(_("أقصى عدد تصميمات في الشغلانة %(n)s.") % {'n': MAX_DESIGNS})
        q.pieces = int(pieces)
        net, miss_w = usable_width(profile)
        gap = profile.gap_cm
        if gap is None:
            miss_w = miss_w + [_label(profile, 'gap_cm')]
        if miss_w:
            missing += miss_w
        else:
            q.layout = nest(designs, pieces=q.pieces, width_cm=net, gap_cm=gap)
            q.meters = q.layout.meters
    elif meters is not None:
        if Decimal(meters) <= 0:
            raise ValidationError(_("اكتب عدد الأمتار."))
        q.meters = Decimal(meters).quantize(CENT, rounding=ROUND_CEILING)
    else:
        raise ValidationError(_("اكتب عدد الأمتار، أو مقاسات التصميمات وعدد القطع."))

    if q.meters is not None:
        q.billable_m = q.meters
        if profile.min_billable_m is not None and q.meters < profile.min_billable_m:
            q.billable_m, q.min_applied = Decimal(profile.min_billable_m), True

    if price_per_m is not None:
        q.price_per_m, q.price_source = Decimal(price_per_m), 'job'
        if profile.floor_price_per_m is not None and q.price_per_m < profile.floor_price_per_m:
            raise ValidationError(_("السعر ده (%(p)s للمتر) أقل من أقل سعر للمتر في إعدادات «%(n)s» (%(f)s).")
                                  % {'p': _q(q.price_per_m), 'n': profile.name, 'f': _q(profile.floor_price_per_m)})
    else:
        tier = None
        if q.billable_m is not None:
            for m, p in _tiers(profile, tiers):       # أعلى شريحة الأمتار وصلتلها
                if m <= q.billable_m:
                    tier = (m, p)
        if tier:
            q.price_per_m, q.price_source, q.tier_min = tier[1], 'tier', tier[0]
        elif profile.sell_price_per_m is not None:
            q.price_per_m = Decimal(profile.sell_price_per_m)
        else:
            missing.append(_label(profile, 'sell_price_per_m'))

    if q.pressing:
        if not q.pieces:
            raise ValidationError(_("الكبس بيتحسب بالقطعة — اكتب مقاسات التصميمات وعدد القطع."))
        for name in ('press_cost_per_piece', 'press_price_per_piece'):
            if getattr(profile, name) is None:
                missing.append(_label(profile, name))

    q.missing = list(dict.fromkeys(missing))
    if q.billable_m is not None:
        if cost.complete:
            ct = cost.per_meter * q.billable_m
            if q.pressing and profile.press_cost_per_piece is not None:
                ct += Decimal(profile.press_cost_per_piece) * q.pieces
            q.cost_total = _q(ct)
        if q.price_per_m is not None and not q.missing:
            pt = q.price_per_m * q.billable_m
            if q.pressing:
                pt += Decimal(profile.press_price_per_piece) * q.pieces
            q.price_total = _q(pt)
    if cost.complete and q.price_per_m is not None:
        q.below_cost = q.price_per_m < cost.per_meter
    return q


def compare_lines(profiles, **job):
    """نفس الشغلانة على كل خطوط الإنتاج اللي مدخلاتها كاملة ⇒ [(profile, quote)] الأرخص للعميل الأول.
    الخط اللي الشغل مايدخلش عليه (تصميم أعرض من الرول) أو ناقص بيانات مابيظهرش."""
    out = []
    for p in profiles:
        try:
            q = quote_job(p, **job)
        except ValidationError:
            continue
        if q.complete:
            out.append((p, q))
    return sorted(out, key=lambda pq: (pq[1].price_total, pq[1].meters))


def last_customer_quote(profile, *, customer=None, customer_name=''):
    """آخر عرض سعر متحفظ لنفس العميل على نفس خط الإنتاج (سجل أسعار العميل)."""
    from printing.models import RollQuote
    qs = RollQuote.objects.filter(profile=profile)
    if customer is not None:
        qs = qs.filter(customer=customer)
    elif customer_name:
        qs = qs.filter(customer__isnull=True, customer_name__iexact=customer_name.strip())
    else:
        return None
    return qs.order_by('-created_at').first()


# ─────────────────────────────────────────────────────────────────────
# 💬 عرض السعر للعميل (من غير أي بند تكلفة)
# ─────────────────────────────────────────────────────────────────────
def whatsapp_quote(profile, q: JobQuote, *, customer_name='', lead_time='', currency='ج.م'):
    if not q.complete:
        return ''
    lines = [_("عرض سعر — %(p)s") % {'p': profile.get_process_display()}]
    if customer_name:
        lines.append(_("للأستاذ/ة: %(n)s") % {'n': customer_name})
    lines.append('')
    if profile.roll_width_cm is not None:
        lines.append(_("• عرض الرول: %(w)s سم") % {'w': _num(profile.roll_width_cm)})
    if q.pieces:
        lines.append(_("• عدد القطع: %(n)s") % {'n': q.pieces})
        if q.layout:
            for label, w, h, rot, _per_row, count in q.layout.placements:
                lines.append(_("• %(l)s: %(w)s×%(h)s سم") % {'l': label or _("تصميم"), 'w': _num(w if not rot else h),
                                                             'h': _num(h if not rot else w)})
    lines.append(_("• الطول: %(m)s متر") % {'m': _num(q.billable_m)})
    if q.min_applied:
        lines.append(_("  (أقل طول بنحاسب عليه %(m)s متر)") % {'m': _num(q.billable_m)})
    lines.append(_("• سعر المتر: %(p)s %(c)s") % {'p': _q(q.price_per_m), 'c': currency})
    if q.pressing:
        lines.append(_("• شامل الكبس والقص"))
    if q.pieces:
        lines.append(_("• سعر القطعة: %(p)s %(c)s") % {'p': q.price_per_piece, 'c': currency})
    lines.append('')
    lines.append(_("الإجمالي: %(t)s %(c)s") % {'t': q.price_total, 'c': currency})
    if lead_time:
        lines.append(_("مدة التنفيذ: %(d)s") % {'d': lead_time})
    return '\n'.join(lines)


# ─────────────────────────────────────────────────────────────────────
# 🏷️ وضع Mouss Tec: المنصة بتسعّر لعميل من سعر المطبعة
# ─────────────────────────────────────────────────────────────────────
def platform_markup() -> Decimal:
    """نسبة المنصة (قاعدة المالك: سعر العميل = سعر المطبعة × 1.2). قابلة للتغيير من الإعدادات
    MOUSSTEC_CUSTOMER_MARKUP — مابتظهرش لأي مطبعة."""
    raw = getattr(settings, 'MOUSSTEC_CUSTOMER_MARKUP', None) or os.getenv('MOUSSTEC_CUSTOMER_MARKUP') or '1.20'
    try:
        v = Decimal(str(raw))
    except InvalidOperation:
        v = Decimal('1.20')
    return v if v >= 1 else Decimal('1.20')


def platform_customer_price(shop_price) -> Decimal:
    """سعر العميل = سعر المطبعة × نسبة المنصة، مقرّب لأقرب جنيه."""
    return (Decimal(shop_price) * platform_markup()).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
