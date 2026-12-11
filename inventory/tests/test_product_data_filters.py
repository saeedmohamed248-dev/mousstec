"""🎛️ فلاتر البيانات في قائمة الأصناف (جديد/استيراد، من غير سعر، من غير صور…)."""
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from inventory.models import Product

from .base import ERPTenantTestCase
from .factories import make_product


@override_settings(ALLOWED_HOSTS=['*'])
class ProductDataFiltersTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        self.host = self.domain.domain
        self.a = make_product(part_number='DF-USED-NOPRICE', name='كالون', retail_price='0')
        self.b = make_product(part_number='DF-NEW-PRICED', name='فلتر', retail_price='100')
        Product.objects.filter(pk=self.a.pk).update(condition='used')
        Product.objects.filter(pk=self.b.pk).update(condition='new')
        boss = User.objects.create_user('df_boss', password='x', is_staff=True, is_superuser=True)
        self.c = Client()
        self.c.force_login(boss)

    def _list(self, *filters):
        qs = '&'.join(f'f={f}' for f in filters)
        r = self.c.get(reverse('inventory:product_list') + '?' + qs, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_condition_and_price_filters_combine(self):
        html = self._list('cond_used', 'no_price')
        self.assertIn('DF-USED-NOPRICE', html)
        self.assertNotIn('DF-NEW-PRICED', html)
        html = self._list('cond_new')
        self.assertIn('DF-NEW-PRICED', html)
        self.assertNotIn('DF-USED-NOPRICE', html)

    def test_every_filter_renders(self):
        from inventory.views_lightning.product_list import PRODUCT_DATA_FILTERS
        for key, _label, _cond in PRODUCT_DATA_FILTERS:
            self._list(key)

    def test_unknown_filter_ignored(self):
        html = self._list('nope')
        self.assertIn('DF-NEW-PRICED', html)
