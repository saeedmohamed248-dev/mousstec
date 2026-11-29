"""🎭 «الروبوت الحي» — ديزاين متقطّع طبقات (جسم + راس + عيون + لمبة) عشان يتحرك في صفحة التجربة.

الصور في static/robot_store/rigs/<key>/ (head/body/full.webp)، اتقطّعت من صور الديزاين نفسها:
العيون ولمبة الصدر اتمسحوا من الصورة — الصفحة بترسمهم بنفسها عشان تنوّر وترمش وتبص.
الأرقام نسب مئوية من صورة الروبوت الكاملة (والعيون نسبة من صندوق الراس عشان بتلف معاها).
"""
from django.templatetags.static import static
from django.utils.translation import gettext_lazy as _

RIGS = {
    'mouss-classic': {
        'name': _('موس الكلاسيك'),
        'ratio': '1117 / 2042',
        'head': (7.789, 0.0, 84.333, 37.12),
        'body': (0.0, 32.272, 100.0, 67.728),
        'bar': (29.454, 55.191, 41.003, 0.686),
        'eyes': ((28.556, 41.425, 10.297, 20.58), (61.146, 41.425, 10.297, 20.58)),
        'eye': '#43F1FF',
    },
}
CHOICES = [('', _('من غير حركة (صورة الراس بتلف كلها)'))] + [(k, v['name']) for k, v in RIGS.items()]


def _box(b):
    left, top, width, height = b
    return f'left:{left}%;top:{top}%;width:{width}%;height:{height}%'


def rig_for(key):
    """dict جاهز للقالب (روابط الصور + مواضع CSS) — أو None لو الديزاين مالوش حركة."""
    r = RIGS.get(key or '')
    if r is None:
        return None
    base = f'robot_store/rigs/{key}/'
    return {
        'key': key, 'ratio': r['ratio'], 'eye': r['eye'],
        'head_src': static(base + 'head.webp'), 'body_src': static(base + 'body.webp'),
        'full_src': static(base + 'full.webp'),
        'head_css': _box(r['head']), 'body_css': _box(r['body']), 'bar_css': _box(r['bar']),
        'eyes_css': [_box(e) for e in r['eyes']],
    }
