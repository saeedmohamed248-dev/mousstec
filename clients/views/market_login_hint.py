"""🛒 حساب سوق (مطابع/سيارات) داخل من صفحة دخول الشركات ⇒ نعرف نوجّهه لدخول السوق."""
import logging

from django.urls import reverse
from django_tenants.utils import get_public_schema_name, schema_context

logger = logging.getLogger(__name__)


def market_account_login_url(identifier):
    """لو الإيميل ده حساب سوق (مش شركة) ⇒ رابط دخول السوق المناسب، وإلا None."""
    if not identifier or '@' not in identifier:
        return None
    try:
        with schema_context(get_public_schema_name()):
            from print_market.models import MarketAccount
            if MarketAccount.objects.filter(email=identifier).exists():
                return reverse('print_market:login')
            from clients.models.marketplace_c2c import MarketplaceCustomer
            if MarketplaceCustomer.objects.filter(email__iexact=identifier).exists():
                return '/marketplace/login/'
    except Exception:
        logger.exception("[LOGIN] market account lookup failed")
    return None
