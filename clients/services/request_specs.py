"""📋 مواصفات إجبارية لطلب السوق المفتوح حسب القطاع.

العميل كان بيكتب سطرين («محتاج عرض سعر طباعة») والشركات ماتقدرش تسعّر — فبتسأل أو بتسيب الطلب.
دلوقتي الفورم بيطلب المواصفات الأساسية كخانات، والسيرفر بيرفض الطلب لو ناقص،
وبيحطها في أول التفاصيل بشكل منظّم («• الكمية: ٥٠٠»).
"""
from django.utils.translation import gettext_lazy as _

DESIGN_ONLY = 'design'

# key, label, placeholder, choices (أو None = نص)، required: True / 'print' (مطلوب لو فيه طباعة) / False
SPECS = {
    'printing': [
        ('kind', _('نوع الطلب'), '', [('print', _('طباعة بس (التصميم جاهز)')), ('design', _('تصميم بس')),
                                      ('both', _('تصميم + طباعة'))], True),
        ('product', _('المنتج'), _('كروت شخصية، فلاير، كتاب، علب، تيشرت، بنر…'), None, True),
        ('quantity', _('الكمية'), _('مثلاً: 500 نسخة'), None, 'print'),
        ('size', _('المقاس'), _('مثلاً: A4 أو 9×5 سم'), None, 'print'),
        ('material', _('الخامة / الورق'), _('مثلاً: كوشيه 300 جم — أو «مش متأكد، اقترحوا»'), None, 'print'),
        ('colors', _('الألوان'), '', [('full', _('ألوان كاملة')), ('one', _('لون واحد')), ('bw', _('أبيض وأسود')),
                                      ('unsure', _('مش متأكد'))], 'print'),
        ('finishing', _('التشطيب (اختياري)'), _('سلوفان مط، سبوت يو في، تكسير، تجليد…'), None, False),
        ('deadline', _('محتاجه إمتى؟'), _('مثلاً: خلال أسبوع / يوم 10 ديسمبر'), None, True),
        ('delivery', _('الاستلام'), '', [('pickup', _('هستلم من المطبعة')), ('ship', _('توصيل لعنواني'))], True),
    ],
    'automotive': [
        ('make', _('الماركة'), _('مثلاً: BMW'), None, True),
        ('model', _('الموديل'), _('مثلاً: 320i / MINI R56'), None, True),
        ('year', _('سنة الصنع'), _('مثلاً: 2012'), None, True),
        ('item', _('القطعة أو الخدمة'), _('مثلاً: طرمبة بنزين / صيانة 60 ألف'), None, True),
        ('condition', _('حالة القطعة'), '', [('new', _('جديدة')), ('used', _('مستعملة')), ('any', _('أي حاجة'))], True),
        ('vin', _('رقم الشاسيه VIN (اختياري)'), _('17 حرف — بيخلي السعر أدق'), None, False),
    ],
}


class SpecError(Exception):
    pass


def specs_for(sector):
    return SPECS.get(sector, [])


def build_specs(sector, data, *, has_file=False):
    """يرجّع نص المواصفات المنظّم أو يرفع SpecError بأول خانة ناقصة."""
    fields = specs_for(sector)
    if not fields:
        return ''
    values = {k: (data.get(f'spec_{k}') or '').strip()[:200] for k, *_ in fields}
    design_only = values.get('kind') == DESIGN_ONLY
    lines = []
    for key, label, _ph, choices, required in fields:
        val = values[key]
        if choices:
            val = dict(choices).get(val, '')
        need = required is True or (required == 'print' and not design_only)
        if need and not val:
            raise SpecError(f'لازم تكتب «{label}» — الشركات محتاجاها عشان تسعّر صح.')
        if val:
            lines.append(f'• {str(label).replace(" (اختياري)", "")}: {val}')
    if sector == 'printing' and values.get('kind') == 'print' and not has_file:
        raise SpecError('اخترت إن التصميم جاهز — ارفع ملف الشغل أو صورة منه.')
    return '📋 المواصفات:\n' + '\n'.join(lines)
