"""فلاتر صغيرة لصفحة إعدادات المتجر في السوبر أدمن."""
from django import template

register = template.Library()


@register.filter
def split(value, sep):
    return [x.strip() for x in str(value).split(sep) if x.strip()]


@register.filter
def field(form, name):
    return form[name]
