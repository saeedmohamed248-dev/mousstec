"""فلاتر متجر الروبوتات: النص حسب اللغة، السطور، المواصفات، وعداد الطلبات الجديدة للسوبر أدمن."""
from django import template
from django.utils import translation

register = template.Library()


def _is_en():
    return (translation.get_language() or 'ar').startswith('en')


@register.filter
def tr(obj, field):
    """{{ p|tr:"name" }} ⇒ name_en لو الصفحة إنجليزي ومش فاضي، وإلا name."""
    if obj is None:
        return ''
    if _is_en():
        v = getattr(obj, f'{field}_en', '')
        if v:
            return v
    return getattr(obj, field, '')


@register.filter
def lines(text):
    return [ln.strip(' •-\t') for ln in str(text or '').splitlines() if ln.strip(' •-\t')]


@register.filter
def specpairs(text):
    out = []
    for ln in lines(text):
        k, sep, v = ln.partition(':')
        out.append((k.strip(), v.strip()) if sep else ('', ln))
    return out


@register.filter
def has_cap(product, cap):
    """جدول المقارنة: هل الروبوت ده فيه الميزة دي (من غير استعلام لكل خانة)."""
    ids = getattr(product, '_cap_ids', None)
    if ids is None:
        ids = product._cap_ids = {c.pk for c in product.capabilities.all()}
    return cap.pk in ids


@register.simple_tag
def robot_new_orders():
    """عدد طلبات الروبوتات الجديدة/المدفوعة اللي محتاجة متابعة — للزرار في السوبر أدمن."""
    from robot_store.models import RobotOrder
    try:
        return RobotOrder.objects.filter(status__in=('new', 'paid')).count()
    except Exception:  # noqa: BLE001 — الجدول مش موجود قبل المهاجرة
        return 0


@register.filter
def money(v):
    """30000 ⇒ «30,000» (الفاصلة ثابتة في كل اللغات)."""
    try:
        return f'{int(round(float(v))):,}'
    except (TypeError, ValueError):
        return v


@register.filter
def cssval(v):
    """قيمة متغيّر CSS من إعدادات الديزاين — حروف/أرقام/# ومسافة وشرطة ونقطة وعلامة ' بس."""
    import re
    from django.utils.safestring import mark_safe
    return mark_safe(re.sub(r"[^#A-Za-z0-9 .'\-]", '', str(v)))


@register.filter
def without_lang(request):
    """رابط الصفحة الحالية من غير ?lang= — عشان زرار «English/عربي» مايرجعش للغة اللي في لينك الإعلان."""
    q = request.GET.copy()
    q.pop('lang', None)
    return f'{request.path}?{q.urlencode()}' if q else request.path
