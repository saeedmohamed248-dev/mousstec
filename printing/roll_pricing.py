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
from django.utils.translation import gettext_lazy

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
# 💰 تكلفة المتر — بند بند، جزئين: مباشرة + نصيب المتر من الثابت
# ─────────────────────────────────────────────────────────────────────
DIRECT, FIXED = 'direct', 'fixed'


@dataclass
class CostLine:
    key: str
    label: str
    formula: str = ''
    value: Decimal | None = None
    missing: list = field(default_factory=list)
    group: str = DIRECT

    @property
    def display(self):
        return _q(self.value)

    @property
    def reason(self):
        """سبب إن البند «مش محسوب»: الخانات الناقصة (من غير تكرار اسم البند نفسه)."""
        if self.value is not None:
            return ''
        return '، '.join(m for m in self.missing if not m.startswith(self.label)) or self.label


@dataclass
class MeterCost:
    """تكلفة المتر من اللي المطبعة دخّلته (قرار المالك: الرقم الناقص مايمنعش الحساب).

    per_meter = مجموع السطور اللي اتحسبت بس، وcomplete بيقول لو فيه سطور ناقصة (missing)."""
    lines: list
    per_meter: Decimal | None            # None = ولا سطر اتحسب
    missing: list                        # أسامي الخانات الناقصة (من غير تكرار)
    basis: str | None = None             # الثابت متقسم على إيه: capacity (الطاقة الطبيعية) / actual (شغل الشهر)
    basis_meters: Decimal | None = None

    @property
    def complete(self):
        return self.per_meter is not None and not self.missing

    def _sum(self, group):
        vals = [ln.value for ln in self.lines if ln.group == group and ln.value is not None]
        return sum(vals, Decimal('0')) if vals else None

    @property
    def direct(self):
        return self._sum(DIRECT)

    @property
    def fixed(self):
        return self._sum(FIXED)

    @property
    def missing_lines(self):
        """السطور اللي ماتحسبتش، وجنب كل سطر الخانة الناقصة بالظبط لو اسمها غير اسم السطر."""
        out = []
        for ln in self.lines:
            if ln.value is not None:
                continue
            fields = [m for m in ln.missing if not m.startswith(ln.label)]
            out.append(f"{ln.label} ({_('ناقص')}: {'، '.join(fields)})" if fields else ln.label)
        return out

    @property
    def direct_lines(self):
        return [ln for ln in self.lines if ln.group == DIRECT]

    @property
    def fixed_lines(self):
        return [ln for ln in self.lines if ln.group == FIXED]


def _need(profile, *names):
    """(القيم، الناقص) — القيمة الفاضية ناقصة، مش صفر."""
    vals = [getattr(profile, n) for n in names]
    missing = [_label(profile, n) for n, v in zip(names, vals) if v is None]
    return vals, missing


def _num(v):
    """رقم مقروء من غير أصفار زيادة: 2500.00 ⇒ 2,500 و 0.50 ⇒ 0.5"""
    s = f"{Decimal(v):,f}"
    return s.rstrip('0').rstrip('.') if '.' in s else s


def _div_line(profile, key, label, num, den, unit, group, zero_den_name=None):
    """قسمة خانتين (سعر ÷ عمر أو مصروف ÷ أمتار)."""
    (a, b), missing = _need(profile, num, den)
    if not missing and b == 0:
        missing = [_label(profile, zero_den_name or den)]
    if missing:
        return CostLine(key, label, missing=missing, group=group)
    return CostLine(key, label, f"{_num(a)} ÷ {_num(b)} {unit}", Decimal(a) / Decimal(b), group=group)


def _consumption_line(profile, key, label, qty, qty_name, price_name, unit, factor=None, factor_txt=''):
    """استهلاك (مل أو جرام للمتر) × سعر (اللتر أو الكيلو) ÷ 1000 [× نسبة]."""
    p = getattr(profile, price_name)
    missing = ([] if qty is not None else [_label(profile, qty_name)]) + \
              ([] if p is not None else [_label(profile, price_name)])
    if missing:
        return CostLine(key, label, missing=missing)
    v = Decimal(qty) * Decimal(p) / THOUSAND
    f = f"{_num(qty)} {unit} × {_num(p)} ÷ 1000"
    if factor is not None:
        v, f = v * factor, f + factor_txt
    return CostLine(key, label, f, v)


def actual_monthly_meters(profile):
    """أمتار الشهر الفعلية: الرولات اللي بتشتريها × طول الرول، أو «أمتار الشهر» لو مكتوبة."""
    r, length = profile.rolls_per_month, profile.film_roll_length_m
    if r is not None and length:
        return Decimal(r) * Decimal(length)
    return Decimal(profile.monthly_meters) if profile.monthly_meters else None


def fixed_basis(profile):
    """المصاريف الثابتة بتتقسم على إيه (تصحيح سعيد ٢٥ ديسمبر): الطاقة الطبيعية للماكينة، مش شغل الشهر.
    التقسيم على شغل الشهر بيعمل دوامة: الشهر الواقف ⇒ تكلفة أعلى ⇒ سعر أعلى ⇒ عملاء أقل.
    لو الطاقة الطبيعية مش مكتوبة بنرجع لأمتار الشهر الفعلية، والحاسبة بتنبّه إن الرقم ممكن يطلع منفوخ."""
    cap = profile.capacity_meters_month
    if cap:
        return Decimal(cap), 'capacity'
    actual = actual_monthly_meters(profile)
    if actual:
        return actual, 'actual'
    return None, None


def _per_month_meters(profile, monthly_value):
    """مصروف شهري ÷ الطاقة الطبيعية (أو أمتار الشهر لو مش مكتوبة)."""
    den, _basis = fixed_basis(profile)
    if den is None:
        return None, [_label(profile, 'capacity_meters_month')]
    return Decimal(monthly_value) / den, []


def _month_txt(profile):
    den, _basis = fixed_basis(profile)
    return f"{_num(den)} {_('متر في الشهر')}"


def meter_cost(profile, *, white_percent=None) -> MeterCost:
    """تكلفة المتر للمطبعة. white_percent: نسبة الأبيض في الشغلانة (فاضية ⇒ النسبة المعتادة في الإعدادات)."""
    lines = []
    # ── التكلفة المباشرة ──
    film = _div_line(profile, 'film', _("الفيلم/الورق"), 'film_roll_price', 'film_roll_length_m', _("متر"), DIRECT)
    lines.append(film)
    w, r = profile.film_waste_m_per_run, profile.run_length_m
    fw = CostLine('film_waste', _("هالك الفيلم"))
    if w is None:
        fw.missing = [_label(profile, 'film_waste_m_per_run')]
    elif r is None or r == 0:
        fw.missing = [_label(profile, 'run_length_m')]
    elif film.value is None:
        fw.missing = list(film.missing)
    else:
        fw.value = Decimal(w) / Decimal(r) * film.value
        fw.formula = f"{_num(w)} ÷ {_num(r)} {_('متر')} × {_q(film.value)}"
    lines.append(fw)
    lines.append(_consumption_line(profile, 'ink', _("الحبر الملون"), profile.ink_cmyk_ml_per_m,
                                   'ink_cmyk_ml_per_m', 'ink_cmyk_price_per_liter', _("مل")))
    if profile.uses_white():
        pct = white_percent if white_percent is not None else profile.white_percent_default
        if pct is None:
            lines.append(CostLine('white', _("الحبر الأبيض"), missing=[_label(profile, 'white_percent_default')]))
        else:
            lines.append(_consumption_line(profile, 'white', _("الحبر الأبيض"), profile.ink_white_ml_per_m,
                                           'ink_white_ml_per_m', 'ink_white_price_per_liter', _("مل"),
                                           Decimal(pct) / HUNDRED, f" × {_num(pct)}%"))
    if profile.uses_powder():
        lines.append(_consumption_line(profile, 'powder', _("البودر"), profile.powder_g_per_m,
                                       'powder_g_per_m', 'powder_price_per_kg', _("جم")))
    purge = CostLine('purge', _("حبر التنظيف"))
    (ml, days, price), miss = _need(profile, 'ink_purge_ml_per_day', 'work_days_per_month', 'ink_cmyk_price_per_liter')
    per_m, miss_m = (None, []) if miss else _per_month_meters(profile, Decimal(ml) * Decimal(days) * Decimal(price) / THOUSAND)
    if miss or miss_m:
        purge.missing = miss or miss_m
    else:
        purge.value = per_m
        purge.formula = f"{_num(ml)} {_('مل')} × {_num(days)} {_('يوم')} × {_num(price)} ÷ 1000 ÷ {_month_txt(profile)}"
    lines.append(purge)
    direct = [ln.value for ln in lines if ln.value is not None]
    rp = profile.reprint_percent
    reprint = CostLine('reprint', _("إعادة الطباعة"))
    if rp is None:
        reprint.missing = [_label(profile, 'reprint_percent')]
    elif direct:
        base = sum(direct, Decimal('0'))
        reprint.value, reprint.formula = base * Decimal(rp) / HUNDRED, f"{_num(rp)}% × {_q(base)}"
    else:
        reprint.missing = [_("التكلفة المباشرة")]
    lines.append(reprint)

    # ── نصيب المتر من التكلفة الثابتة (مصاريف المكان الشهرية + الإهلاك) ÷ الطاقة الطبيعية ──
    for key, label, name in PLACE_ITEMS:
        lines.append(_monthly_line(profile, key, label, name))
    lines.append(_life_line(profile, 'machine', _("إهلاك الماكينة"), 'machine_price', 'machine_life_m',
                            'machine_life_years', Decimal('12')))
    # الهيد بالشهور أولى (الماكينة الواقفة بتسدّه أسرع) — تصحيح سعيد ٢٥ ديسمبر
    lines.append(_life_line(profile, 'head', _("إهلاك الهيد"), 'head_price', 'head_life_m', 'head_life_months',
                            Decimal('1'), time_first=True))

    missing = list(dict.fromkeys(m for ln in lines for m in ln.missing))
    vals = [ln.value for ln in lines if ln.value is not None]
    den, basis = fixed_basis(profile)
    return MeterCost(lines, sum(vals, Decimal('0')) if vals else None, missing, basis, den)


# 🏠 مصاريف المكان الشهرية (تصحيح سعيد: مش «إيجار وكهربا» بس)
PLACE_ITEMS = (('rent', gettext_lazy("الإيجار"), 'monthly_rent'),
               ('electricity', gettext_lazy("الكهربا"), 'monthly_electricity'),
               ('labor', gettext_lazy("العمالة"), 'monthly_labor'),
               ('other', gettext_lazy("النت والتكييف وغيره"), 'monthly_other'),
               ('cleaning', gettext_lazy("محلول وحبر التنظيف"), 'monthly_cleaning'))
PLACE_KEYS = tuple(k for k, _l, _n in PLACE_ITEMS)


def _monthly_line(profile, key, label, name):
    v = getattr(profile, name)
    ln = CostLine(key, str(label), group=FIXED)
    if v is None:
        ln.missing = [_label(profile, name)]
        return ln
    per_m, miss = _per_month_meters(profile, v)
    if miss:
        ln.missing = miss
    else:
        ln.value, ln.formula = per_m, f"{_num(v)} ÷ {_month_txt(profile)}"
    return ln


def _life_line(profile, key, label, price_name, life_m_name, life_t_name, months_per_unit, time_first=False):
    """إهلاك بالعمر: بالأمتار (السعر ÷ الأمتار) أو بالزمن (السعر ÷ الشهور ÷ الطاقة الطبيعية).
    الماكينة: الأمتار أولى لو مكتوبة. الهيد (time_first): الشهور أولى."""
    price, life_m, life_t = (getattr(profile, n) for n in (price_name, life_m_name, life_t_name))
    ln = CostLine(key, label, group=FIXED)
    by_time = life_t and (time_first or not life_m)
    if price is None:
        ln.missing = [_label(profile, price_name)]
    elif life_m and not by_time:
        ln.value, ln.formula = Decimal(price) / Decimal(life_m), f"{_num(price)} ÷ {_num(life_m)} {_('متر')}"
    elif by_time:
        months = Decimal(life_t) * months_per_unit
        per_m, miss = _per_month_meters(profile, Decimal(price) / months)
        if miss:
            ln.missing = miss
        else:
            ln.value = per_m
            ln.formula = f"{_num(price)} ÷ {_num(months)} {_('شهر')} ÷ {_month_txt(profile)}"
    else:
        ln.missing = [_("%(a)s أو %(b)s") % {'a': _label(profile, life_m_name), 'b': _label(profile, life_t_name)}]
    return ln


def workshop_summary(profile, cost: MeterCost):
    """🏭 بيانات الماكينة والورشة اللي بتتسجل مرة واحدة ⇒ بنود بالاسم في تكلفة المتر.

    * إهلاك الماكينة للمتر = سعر الماكينة ÷ (العمر بالسنين × 12 × الطاقة الطبيعية) — أو ÷ العمر بالأمتار.
    * إهلاك الهيد = سعر الهيد ÷ عمره بالشهور ÷ الطاقة الطبيعية.
    * مصاريف المكان للمتر = (إيجار + كهربا + عمالة + نت وتكييف + تنظيف) ÷ الطاقة الطبيعية.
    البند الناقص بيرجع «مش محسوب» ومعاه السبب، مش صفر."""
    by_key = {ln.key: ln for ln in cost.lines}
    parts = [by_key[k] for k in PLACE_KEYS]
    place = CostLine('place', _("مصاريف المكان الشهرية"), group=FIXED)
    done = [ln for ln in parts if ln.value is not None]
    if done:
        place.value = sum((ln.value for ln in done), Decimal('0'))
        total = sum((Decimal(getattr(profile, n)) for k, _l, n in PLACE_ITEMS if by_key[k].value is not None),
                    Decimal('0'))
        place.formula = f"{_num(total)} ÷ {_month_txt(profile)}"
    place.missing = list(dict.fromkeys(m for ln in parts if ln.value is None for m in ln.missing))
    return {'machine': by_key['machine'], 'head': by_key['head'], 'place': place, 'place_parts': parts}


def suspicious_lines(profile, cost: MeterCost):
    """🚨 بنود رقمها لوحده أكبر من سعر بيع المتر — غالباً خانة مكتوبة بوحدة غلط
    (زي عمر الهيد «1» بدل 2000 متر). بنقول البند ومعادلته عشان الغلطة تبان."""
    price = profile.sell_price_per_m
    if price is None or price <= 0:
        return []
    return [ln for ln in cost.lines if ln.value is not None and ln.value > Decimal(price)]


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


def _below(cost, price):
    """السعر تحت التكلفة؟ حتى التكلفة الناقصة لو هي لوحدها أكبر من السعر يبقى أكيد تحت التكلفة."""
    return cost.per_meter is not None and Decimal(price) < cost.per_meter


def check_tier_prices(profile, tiers, cost: MeterCost | None = None):
    """كل شريحة: مش أقل من «أقل سعر للمتر»، ومش أقل من التكلفة من غير تأكيد صريح. بيرجّع رسايل الغلط."""
    cost = cost or meter_cost(profile)
    errors = []
    for m, p in _tiers(profile, tiers):
        if profile.floor_price_per_m is not None and p < profile.floor_price_per_m:
            errors.append(_("شريحة %(m)s متر: السعر (%(p)s) أقل من أقل سعر للمتر (%(f)s).")
                          % {'m': _num(m), 'p': _q(p), 'f': _q(profile.floor_price_per_m)})
        elif _below(cost, p) and not profile.below_cost_confirmed:
            errors.append(_("⛔ شريحة %(m)s متر: السعر (%(p)s) أقل من تكلفة المتر (%(c)s). لو ده مقصود علّم "
                            "«موافق إن سعر البيع أقل من التكلفة».")
                          % {'m': _num(m), 'p': _q(p), 'c': _q(cost.per_meter)})
    return errors


def check_sell_price(profile, cost: MeterCost | None = None):
    """الحفظ بسعر بيع أقل من التكلفة محتاج تأكيد صريح (below_cost_confirmed)."""
    cost = cost or meter_cost(profile)
    p = profile.sell_price_per_m
    if p is None:
        return
    if profile.floor_price_per_m is not None and p < profile.floor_price_per_m:
        raise ValidationError({'sell_price_per_m': _("سعر البيع (%(p)s) أقل من أقل سعر للمتر اللي حطيته (%(f)s).")
                               % {'p': _q(p), 'f': _q(profile.floor_price_per_m)}})
    if _below(cost, p) and not profile.below_cost_confirmed:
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
    presses: int | None = None             # الكبسات = القطع × أماكن الطباعة على القطعة
    locations: int | None = None           # أماكن الطباعة على القطعة
    press_excluded: bool = False           # سعر الكبسة مش متسجل ⇒ العرض من غير كبس
    price_per_m: Decimal | None = None
    price_source: str = 'profile'          # profile / tier / job
    tier_min: Decimal | None = None        # الشريحة اللي اتطبقت (من كام متر)
    cost_total: Decimal | None = None      # من اللي اتسجل بس (ممكن تبقى ناقصة)
    price_total: Decimal | None = None
    missing: list = field(default_factory=list)       # خانات تكلفة ناقصة (مابتوقفش السعر)
    blocking: list = field(default_factory=list)      # خانات من غيرها مفيش سعر (العرض، سعر البيع)
    below_cost: bool = False
    min_applied: bool = False
    design: bool = False                   # فيه تصميم جديد للشغلانة (أجر المصمم مرة واحدة)
    design_fee: Decimal | None = None
    base_meters: Decimal | None = None     # طول الشغل من غير هالك أمر التشغيل
    run_waste_cm: Decimal | None = None    # الهالك لكل أمر تشغيل (مرة واحدة على الشغلانة)
    run_waste_percent: Decimal | None = None   # نسبته من طول الشغل
    run_waste_missing: bool = False        # الخانة مش متسجلة ⇒ الهالك مش داخل في الأمتار
    below_direct: bool = False             # السعر تحت حد الخسارة (التكلفة المباشرة) ⇒ خسارة من الجيب

    @property
    def complete(self):
        """فيه سعر للعميل (حتى لو التكلفة ناقصة — قرار المالك)."""
        return not self.blocking and self.price_total is not None

    @property
    def cost_complete(self):
        return not self.missing and self.cost_total is not None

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
              tiers=None, white_percent=None, design=False) -> JobQuote:
    """تسعير شغلانة: إما بالمتر مباشرة (meters)، أو بالقطعة من رص التصميمات (designs + pieces).

    price_per_m: سعر للشغلانة دي بدل سعر المطبعة الأساسي (خصم/عرض) — مايقلش عن «أقل سعر للمتر».
    white_percent: نسبة الأبيض في الشغلانة (لون القماش) — فاضية ⇒ النسبة المعتادة في الإعدادات.
    الخانات الناقصة في التكلفة مابتوقفش السعر؛ بيوقفه بس اللي من غيره مفيش أمتار أو مفيش سعر بيع."""
    cost = meter_cost(profile, white_percent=white_percent)
    q = JobQuote(cost=cost, pressing=bool(pressing), design=bool(design))
    missing, blocking = list(cost.missing), []

    if designs:
        if not pieces or int(pieces) <= 0:
            raise ValidationError(_("اكتب عدد القطع."))
        if int(pieces) > MAX_PIECES:
            raise ValidationError(_("عدد القطع كبير قوي — راجع الرقم."))
        if len(designs) > MAX_DESIGNS:
            raise ValidationError(_("أقصى عدد تصميمات في الشغلانة %(n)s.") % {'n': MAX_DESIGNS})
        q.pieces = int(pieces)
        q.locations = sum(int(d.per_piece) for d in designs)
        net, miss_w = usable_width(profile)
        if profile.gap_cm is None:
            miss_w = miss_w + [_label(profile, 'gap_cm')]
        if miss_w:
            blocking += miss_w
        else:
            q.layout = nest(designs, pieces=q.pieces, width_cm=net, gap_cm=profile.gap_cm)
            q.meters = q.layout.meters
    elif meters is not None:
        if Decimal(meters) <= 0:
            raise ValidationError(_("اكتب عدد الأمتار."))
        q.meters = Decimal(meters).quantize(CENT, rounding=ROUND_CEILING)
    else:
        raise ValidationError(_("اكتب عدد الأمتار، أو مقاسات التصميمات وعدد القطع."))

    if q.meters is not None:
        # ♻️ الهالك لكل أمر تشغيل: مرة واحدة على الشغلانة مهما اتكرر التصميم (٥٠ تيشيرت = هالك واحد)
        q.base_meters = q.meters
        per = profile.waste_cm_per_run
        if per is None:
            q.run_waste_missing = True
            missing.append(_label(profile, 'waste_cm_per_run'))
        elif per > 0:
            base_cm = q.layout.length_cm if q.layout else q.meters * HUNDRED
            q.run_waste_cm = Decimal(per)
            q.meters = ((base_cm + q.run_waste_cm) / HUNDRED).quantize(CENT, rounding=ROUND_CEILING)
            if base_cm > 0:
                q.run_waste_percent = (q.run_waste_cm / base_cm * HUNDRED).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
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
            blocking.append(_label(profile, 'sell_price_per_m'))

    if q.pressing:
        if not q.pieces:
            raise ValidationError(_("الكبس بيتحسب بالقطعة — اكتب مقاسات التصميمات وعدد القطع."))
        q.presses = q.pieces * q.locations
        if profile.press_cost_per_press is None:
            missing.append(_label(profile, 'press_cost_per_press'))
        if profile.press_price_per_press is None:
            missing.append(_label(profile, 'press_price_per_press'))
            q.press_excluded = True

    if q.design:
        # أجر التصميم تكلفة على الشغلانة مرة واحدة (١٠ متر بنفس التصميم = أجر واحد)
        if profile.design_fee_per_job is None:
            missing.append(_label(profile, 'design_fee_per_job'))
        else:
            q.design_fee = Decimal(profile.design_fee_per_job)

    q.missing = list(dict.fromkeys(missing))
    q.blocking = list(dict.fromkeys(blocking))
    if q.billable_m is not None:
        if cost.per_meter is not None:
            ct = cost.per_meter * q.billable_m
            # سعر الكبسة مش متسجل ⇒ العرض من غير كبس، فتكلفة الكبس كمان برا (من غير كده بتطلع خسارة وهمية)
            if q.pressing and not q.press_excluded and profile.press_cost_per_press is not None:
                ct += Decimal(profile.press_cost_per_press) * q.presses
            if q.design_fee is not None:
                ct += q.design_fee
            q.cost_total = _q(ct)
        if q.price_per_m is not None and not q.blocking:
            pt = q.price_per_m * q.billable_m
            if q.pressing and not q.press_excluded:
                pt += Decimal(profile.press_price_per_press) * q.presses
            q.price_total = _q(pt)
    if q.price_per_m is not None:
        q.below_cost = _below(cost, q.price_per_m)
        q.below_direct = cost.direct is not None and q.price_per_m < cost.direct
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
    if q.pressing and not q.press_excluded:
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


# ─────────────────────────────────────────────────────────────────────
# 🔗 من الحاسبة لعرض السعر الرسمي والأوردر (المطبعة ماتكتبش الرقم تاني)
# ─────────────────────────────────────────────────────────────────────
def job_specs_text(saved) -> str:
    """مواصفات أمر الشغل من عرض المتر المتحفظ: بتتنقل لملاحظات عرض السعر ومنه للأوردر."""
    p = saved.profile
    lines = [_("📏 شغل بالمتر — %(n)s (%(p)s)") % {'n': p.name, 'p': p.get_process_display()}]
    if p.roll_width_cm is not None:
        lines.append(_("عرض الرول: %(w)s سم") % {'w': _num(p.roll_width_cm)})
    lines.append(_("الطول: %(m)s متر") % {'m': _num(saved.meters)})
    if saved.pieces:
        lines.append(_("عدد القطع: %(n)s") % {'n': saved.pieces})
    for d in saved.designs or []:
        lines.append(_("• %(l)s: %(w)s×%(h)s سم × %(n)s في القطعة")
                     % {'l': d.get('label') or _("تصميم"), 'w': d.get('w'), 'h': d.get('h'), 'n': d.get('n') or 1})
    if saved.presses:
        lines.append(_("الكبسات: %(n)s") % {'n': saved.presses})
    for label, value in ((_("نوع الفيلم"), saved.film_type),
                         (_("نسبة الأبيض"), f"{_num(saved.white_percent)}%" if saved.white_percent is not None else ''),
                         (_("حرارة الكبس"), f"{saved.press_temp_c}°" if saved.press_temp_c else ''),
                         (_("ثواني الكبس"), saved.press_seconds or ''),
                         (_("رابط الملف"), saved.file_link), (_("مدة التنفيذ"), saved.lead_time),
                         (_("ملاحظات"), saved.notes)):
        if value:
            lines.append(f"{label}: {value}")
    return '\n'.join(lines)


def to_price_quotation(saved, *, user=None, accepted=False):
    """عرض متر متحفظ ⇒ عرض سعر رسمي (بند الأمتار + بند الكبس) بنفس الأرقام بالظبط. مرة واحدة بس."""
    from django.db import transaction
    from printing.models import PriceQuotation, QuotationLine, RollQuote
    with transaction.atomic():
        saved = RollQuote.objects.select_for_update(of=('self',)).select_related('profile', 'customer').get(pk=saved.pk)
        if saved.price_quotation_id:
            return saved.price_quotation
        p = saved.profile
        title = (_("%(p)s — %(n)s قطعة") % {'p': p.get_process_display(), 'n': saved.pieces} if saved.pieces
                 else _("%(p)s — %(m)s متر") % {'p': p.get_process_display(), 'm': _num(saved.meters)})
        q = PriceQuotation.objects.create(
            customer=saved.customer, customer_name='' if saved.customer_id else saved.customer_name,
            title=title[:200], notes=job_specs_text(saved), created_by=user,
            status='accepted' if accepted else 'draft')
        width = f" — {_('عرض')} {_num(p.roll_width_cm)} {_('سم')}" if p.roll_width_cm is not None else ''
        QuotationLine.objects.create(
            quotation=q, sort_order=1, quantity=saved.meters, unit_price=saved.price_per_m,
            description=(_("طباعة %(p)s بالمتر الطولي") % {'p': p.get_process_display()} + width)[:300])
        if saved.presses and saved.press_price_per_press is not None:
            QuotationLine.objects.create(
                quotation=q, sort_order=2, quantity=saved.presses, unit_price=saved.press_price_per_press,
                description=_("كبس وقص — %(n)s كبسة (القطع × أماكن الطباعة)") % {'n': saved.presses})
        q.recalc_totals()
        saved.price_quotation = q
        saved.save(update_fields=['price_quotation'])
        return q


def to_print_order(saved, *, user=None, confirm_below=False):
    """عرض متر متحفظ ⇒ أوردر مؤكد (من خلال عرض سعر مقبول، زي أي أوردر من عرض).
    لو السعر كان تحت التكلفة لازم تأكيد صريح هنا كمان (مش في الحفظ بس)."""
    from printing.views.finance import convert_quotation
    if saved.below_cost and not confirm_below:
        raise ValidationError(_("السعر ده كان أقل من التكلفة — علّم «عارف إني بخسر» عشان تحوّله لأوردر."))
    q = to_price_quotation(saved, user=user, accepted=True)
    if q.converted_order_id:
        return q.converted_order
    if q.status != 'accepted':
        q.status = 'accepted'
        q.save(update_fields=['status'])
    order = convert_quotation(q, user=user)
    # أول مهمة = بند الأمتار (عرض السعر بيتعمل بالترتيب ده) — منها بيتخصم المخزون لما تتطبع
    saved.print_job = order.jobs.order_by('pk').first()
    saved.save(update_fields=['print_job'])
    return order


# ═════════════════════════════════════════════════════════════════════
# 📊 نقطة التعادل (تقرير لوحده — طلب سعيد في ملاحظات Instinct): كام متر في الشهر
# لازم تتباع عشان المصاريف الثابتة تتغطى. مبنية على نفس أرقام المطبعة ومن غير أي رقم من عندنا.
# ═════════════════════════════════════════════════════════════════════
@dataclass
class BreakEven:
    price_per_m: Decimal | None
    variable_per_m: Decimal | None       # بيزيد مع كل متر: خامات + هالك + إعادة طباعة + إهلاك بالأمتار
    fixed_monthly: Decimal | None        # بيتدفع كل شهر مهما اشتغلت
    fixed_items: list                    # [(الاسم، المبلغ في الشهر)]
    missing: list
    contribution: Decimal | None = None  # اللي بيفضل من المتر بعد المتغيّر
    meters: Decimal | None = None        # أمتار التعادل في الشهر
    monthly_meters: Decimal | None = None
    monthly_profit: Decimal | None = None  # على أمتار الشهر المعتادة
    impossible: bool = False             # السعر مابيغطيش حتى المتغيّر
    # ⚡ الطاقة غير المستغلة (تصحيح سعيد ٢٥ ديسمبر): الثابت متقسم على الطاقة الطبيعية، والفرق مصروف شهري لوحده
    capacity: Decimal | None = None      # الطاقة الطبيعية في الشهر
    actual_m: Decimal | None = None      # الشغل الفعلي في الشهر
    actual_source: str = ''              # system (من الشغل اللي اتطبع آخر ٣٠ يوم) / estimate (تقدير المطبعة)
    idle_monthly: Decimal | None = None  # نصيب الطاقة الفاضية من الثابت في الشهر
    utilization: Decimal | None = None   # الشغل ÷ الطاقة %

    def cost_at(self, meters):
        """تكلفة المتر لو الماكينة طلّعت الأمتار دي في الشهر (المتغيّر + الثابت ÷ الأمتار)."""
        if self.variable_per_m is None or self.fixed_monthly is None or not meters:
            return None
        return _q(self.variable_per_m + self.fixed_monthly / Decimal(meters))

    @property
    def cost_actual(self):
        return self.cost_at(self.actual_m)

    @property
    def cost_half(self):
        return self.cost_at(self.capacity / 2) if self.capacity else None

    @property
    def cost_full(self):
        return self.cost_at(self.capacity)

    @property
    def complete(self):
        return self.meters is not None and not self.missing


def system_meters(profile, days=30):
    """الأمتار اللي اتطبعت فعلاً على الخط ده آخر ٣٠ يوم (من شغل الحاسبة اللي اتطبع على السيستم)."""
    if not profile.pk:
        return None
    from datetime import timedelta

    from django.db.models import Sum
    from django.utils import timezone

    from printing.models import RollConsumption
    v = (RollConsumption.objects.filter(profile=profile, created_at__gte=timezone.now() - timedelta(days=days))
         .aggregate(s=Sum('meters_run'))['s'])
    return Decimal(v) if v else None


def break_even(profile, price_per_m=None) -> BreakEven:
    cost = meter_cost(profile)
    missing = []
    variable = [ln.value for ln in cost.direct_lines if ln.key != 'purge' and ln.value is not None]
    missing += [m for ln in cost.direct_lines if ln.key != 'purge' for m in ln.missing]

    fixed = []
    for _key, label, name in PLACE_ITEMS:
        label = str(label)
        v = getattr(profile, name)
        if v is None:
            missing.append(_label(profile, name))
        else:
            fixed.append((label, Decimal(v)))
    ml, days, ink = profile.ink_purge_ml_per_day, profile.work_days_per_month, profile.ink_cmyk_price_per_liter
    if ml is not None and days is not None and ink is not None:
        fixed.append((_("حبر التنظيف"), Decimal(ml) * Decimal(days) * Decimal(ink) / 1000))
    else:
        missing += [_label(profile, n) for n, v in (('ink_purge_ml_per_day', ml), ('work_days_per_month', days),
                                                    ('ink_cmyk_price_per_liter', ink)) if v is None]
    # الإهلاك: لو عمره بالأمتار يبقى متغيّر مع كل متر، ولو بالزمن يبقى مبلغ ثابت كل شهر
    for label, price_n, life_m_n, life_t_n, months_per in (
            (_("إهلاك الماكينة"), 'machine_price', 'machine_life_m', 'machine_life_years', 12),
            (_("الهيد"), 'head_price', 'head_life_m', 'head_life_months', 1)):
        price, life_m, life_t = (getattr(profile, n) for n in (price_n, life_m_n, life_t_n))
        by_time = life_t and (months_per == 1 or not life_m)     # الهيد بالشهور أولى
        if price is None:
            missing.append(_label(profile, price_n))
        elif life_m and not by_time:
            variable.append(Decimal(price) / Decimal(life_m))
        elif by_time:
            fixed.append((label, Decimal(price) / (Decimal(life_t) * months_per)))
        else:
            missing.append(_("%(a)s أو %(b)s") % {'a': _label(profile, life_m_n), 'b': _label(profile, life_t_n)})

    price = Decimal(price_per_m) if price_per_m is not None else (
        Decimal(profile.sell_price_per_m) if profile.sell_price_per_m is not None else None)
    if price is None:
        missing.append(_label(profile, 'sell_price_per_m'))
    be = BreakEven(price_per_m=price, variable_per_m=_q(sum(variable, Decimal('0'))) if variable else None,
                   fixed_monthly=_q(sum((v for _l, v in fixed), Decimal('0'))) if fixed else None,
                   fixed_items=[(lbl, _q(v)) for lbl, v in fixed], missing=list(dict.fromkeys(missing)),
                   monthly_meters=actual_monthly_meters(profile))
    be.capacity = Decimal(profile.capacity_meters_month) if profile.capacity_meters_month else None
    sys_m = system_meters(profile)
    if sys_m:
        be.actual_m, be.actual_source = sys_m, 'system'
    elif be.monthly_meters:
        be.actual_m, be.actual_source = be.monthly_meters, 'estimate'
    if be.capacity and be.actual_m is not None:
        used = min(be.actual_m / be.capacity, Decimal('1'))
        be.utilization = (used * HUNDRED).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        if be.fixed_monthly is not None:
            be.idle_monthly = _q(be.fixed_monthly * (1 - used))
    if price is not None and be.variable_per_m is not None:
        be.contribution = _q(price - be.variable_per_m)
        if be.contribution <= 0:
            be.impossible = True
        elif be.fixed_monthly is not None:
            be.meters = (be.fixed_monthly / be.contribution).quantize(Decimal('1'), rounding=ROUND_CEILING)
            if be.monthly_meters:
                be.monthly_profit = _q(be.contribution * Decimal(be.monthly_meters) - be.fixed_monthly)
    return be


def idle_capacity_rows(start, end):
    """⚡ «طاقة غير مستغلة» لتقرير الأرباح: لكل خط ليه طاقة طبيعية، الأمتار اللي اتطبعت فعلاً في الفترة
    قصاد الطاقة، ونصيب الطاقة الفاضية من المصاريف الثابتة. معلومة للمطبعة، مش قيد في الدفاتر."""
    from django.db.models import Sum

    from printing.models import RollConsumption, RollCostProfile
    rows = []
    for p in RollCostProfile.objects.filter(is_active=True, capacity_meters_month__gt=0).order_by('name'):
        be = break_even(p)
        printed = (RollConsumption.objects.filter(profile=p, created_at__date__gte=start, created_at__date__lt=end)
                   .aggregate(s=Sum('meters_run'))['s']) or Decimal('0')
        cap = Decimal(p.capacity_meters_month)
        used = min(Decimal(printed) / cap, Decimal('1'))
        rows.append({'profile': p, 'printed': _q(Decimal(printed)), 'capacity': cap,
                     'utilization': (used * HUNDRED).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                     'fixed_monthly': be.fixed_monthly,
                     'idle_cost': _q(be.fixed_monthly * (1 - used)) if be.fixed_monthly is not None else None})
    return rows
