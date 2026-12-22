from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class PrintingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'printing'
    # 🐛 [FIX]: كان بيظهر عربي في مسار التنقّل والعناوين وانت مختار الإنجليزي
    verbose_name = _('🎨 إدارة المطابع والتصميم')

    def ready(self):
        from . import signals  # noqa: F401
        from .jazzmin_search import install
        install()   # 🔎 مربع البحث اللي فوق حسب مجال الشركة
        _add_meter_links()
        _single_page_forms()


def _add_meter_links():
    """📏 حاسبة المتر ونقطة التعادل في قايمة المطابع (settings.py مقفول حجمه، فبتتضاف هنا)."""
    from django.conf import settings
    links = getattr(settings, 'JAZZMIN_SETTINGS', {}).setdefault('custom_links', {}).setdefault('printing', [])
    for item in (
        {'name': _("📏 حاسبة المتر"), 'url': '/printing/pricing/meter/', 'icon': 'fas fa-ruler-horizontal',
         'permissions': ['printing.view_rollcostprofile']},
        {'name': _("📊 نقطة التعادل"), 'url': '/printing/pricing/break-even/', 'icon': 'fas fa-balance-scale',
         'permissions': ['printing.view_rollcostprofile']},
    ):
        if not any(link.get('url') == item['url'] for link in links):
            links.append(item)


def _single_page_forms():
    """🧾 عرض السعر في صفحة واحدة (ملاحظة Instinct): بتابات Jazzmin كان بيفتح على «بيانات العميل»
    والعنوان والبنود في تابات تانية، فأول شاشة كانت بتبان فاضية."""
    from django.conf import settings
    jazz = getattr(settings, 'JAZZMIN_SETTINGS', None)
    if isinstance(jazz, dict):
        jazz.setdefault('changeform_format_overrides', {}).setdefault('printing.pricequotation', 'single')
