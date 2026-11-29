"""🛒 حساب سوق داخل من «دخول الشركات» (/login/) ⇒ نوجّهه لصفحة دخول السوق بدل «لا يوجد حساب» بس."""
from django.core.cache import cache
from django.db import connection
from django.test import override_settings

from inventory.tests.base import ERPTenantTestCase


@override_settings(ALLOWED_HOSTS=['*'])
class LoginMarketHintTests(ERPTenantTestCase):
    PUBLIC_HOST = 'market-hint-public.test'

    def setUp(self):
        super().setUp()
        cache.clear()
        from django_tenants.utils import get_tenant_domain_model, get_tenant_model
        connection.set_schema_to_public()
        Tenant, Domain = get_tenant_model(), get_tenant_domain_model()
        public = Tenant.objects.filter(schema_name='public').first()
        if public is None:
            public = Tenant(schema_name='public', name='Public', owner_name='T', phone='000')
            public.auto_create_schema = False
            public.save(verbosity=0)
        Domain.objects.get_or_create(domain=self.PUBLIC_HOST, defaults={'tenant': public, 'is_primary': False})

    def _login(self, email):
        from django.test import Client
        return Client().post('/login/', {'email': email, 'password': 'Wrong#Pass2026'}, HTTP_HOST=self.PUBLIC_HOST)

    def test_print_market_account_gets_hint(self):
        from print_market.models import MarketAccount
        acc = MarketAccount(role='customer', email='souq_buyer@x.com', name='Buyer')
        acc.set_password('Good#Pass2026')
        acc.save()
        r = self._login('souq_buyer@x.com')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['market_login_url'], '/marketplace/print-market/login/')
        self.assertContains(r, 'data-market-hint')

    def test_unknown_email_has_no_hint(self):
        r = self._login('nobody@x.com')
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.context['market_login_url'])
        self.assertNotContains(r, 'data-market-hint')
