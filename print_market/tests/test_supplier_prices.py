"""📒 دفتر أسعار الموردين (طلب سعيد): سوبر أدمن بس، السعر القديم مابيتمسحش،
والبحث من شاشة طلبات التسعير بسعر العميل = سعر المورد + ٢٠٪."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import Client as HttpClient, TestCase, override_settings
from django.utils import timezone

from clients.models import CatalogQuoteRequest
from clients.tests.test_printing_customer_flow import _TenantDomainMixin
from print_market.models import MarketAccount, SupplierPrice
from print_market.supplier_prices import find_supplier_prices, parse_qty


@override_settings(ALLOWED_HOSTS=['*'])
class SupplierPriceBookTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        self.owner = User.objects.create(username='book_owner@test.com', is_staff=True, is_superuser=True)
        self.c = HttpClient()
        self.c.force_login(self.owner)
        self.shop = MarketAccount.objects.create(role=MarketAccount.ROLE_SHOP, email='shop@x.com', name='مطبعة الهدى')
        today = timezone.localdate()
        self.cards = SupplierPrice.objects.create(
            shop=self.shop, category='كروت', item='كارت بزنس', material='كوشيه مط', paper_gsm=350, colors='4/4',
            min_qty=500, max_qty=1999, unit_price=D('1.100'), quoted_on=today, valid_until=today + timedelta(days=30))
        self.old = SupplierPrice.objects.create(
            supplier_name='مطبعة قديمة', category='كروت', item='كارت بزنس', min_qty=1, unit_price=D('0.900'),
            quoted_on=today - timedelta(days=60), valid_until=today - timedelta(days=1))
        self.dtf = SupplierPrice.objects.create(
            supplier_name='ورشة DTF', category='DTF', item='طباعة DTF على القماش', unit='meter', roll_width_cm=D('60'),
            min_qty=1, unit_price=D('180'))

    def test_lookup_matches_words_quantity_and_skips_expired(self):
        rows = find_supplier_prices('كارت بزنس 350 جم', 1000)
        self.assertEqual(rows, [self.cards])                       # المنتهي والـDTF برّه
        self.assertEqual(self.cards.customer_unit_price, D('1.32'))  # 1.10 + 20%
        self.assertEqual(find_supplier_prices('كارت بزنس', 5000), [])  # برّه شريحة الكمية
        self.assertIn(self.old, find_supplier_prices('كارت بزنس', include_expired=True))
        self.assertEqual(find_supplier_prices('DTF قماش'), [self.dtf])
        self.assertEqual((parse_qty('١٠٠٠ كارت'), parse_qty('1,500'), parse_qty('')), (1000, 1500, None))

    def test_editing_a_price_adds_a_new_row_and_nothing_is_deleted(self):
        url = f'/secure-portal/print_market/supplierprice/{self.cards.pk}/change/'
        page = self.c.get(url)
        self.assertEqual(page.status_code, 200)
        data = {'shop': self.shop.pk, 'supplier_name': '', 'supplier_phone': '', 'category': 'كروت',
                'item': 'كارت بزنس', 'size': '', 'material': 'كوشيه مط', 'paper_gsm': '350', 'colors': '4/4',
                'finishing': '', 'roll_width_cm': '', 'unit': 'piece', 'min_qty': '500', 'max_qty': '1999',
                'unit_price': '1.250', 'currency': 'EGP', 'quoted_on': str(timezone.localdate()),
                'valid_until': '', 'source': 'phone', 'notes': ''}
        resp = self.c.post(url, data)
        self.assertEqual(resp.status_code, 302)
        self.cards.refresh_from_db()
        self.assertEqual(self.cards.unit_price, D('1.100'))        # القديم زي ما هو
        new = SupplierPrice.objects.exclude(pk__in=[self.cards.pk, self.old.pk, self.dtf.pk]).get()
        self.assertEqual((new.unit_price, new.created_by), (D('1.250'), self.owner))
        self.assertEqual(self.c.post(f'/secure-portal/print_market/supplierprice/{self.old.pk}/delete/',
                                     {'post': 'yes'}).status_code, 403)
        self.assertTrue(SupplierPrice.objects.filter(pk=self.old.pk).exists())

    def test_supplier_or_name_required(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            SupplierPrice(category='فلاير', item='فلاير A5', unit_price=D('1')).full_clean()

    def test_quote_desk_shows_prices_and_use_button_writes_note(self):
        req = CatalogQuoteRequest.objects.create(item_title='كارت بزنس', sector='printing', name='سارة',
                                                 phone='01099998888', quantity='1000 كارت', details='كوشيه 350')
        page = self.c.get('/superadmin/catalog/requests/')
        for text in ('مطبعة الهدى', '1.32', 'name="use_supplier_price"'):
            self.assertContains(page, text)
        self.assertNotContains(page, 'مطبعة قديمة')
        self.c.post(f'/superadmin/catalog/requests/{req.pk}/update/',
                    {'use_supplier_price': str(self.cards.pk), 'next': '/superadmin/catalog/requests/'})
        req.refresh_from_db()
        self.assertIn('مطبعة الهدى', req.admin_notes)
        self.assertIn('1.32', req.admin_notes)
        self.assertEqual(req.status, 'new')
        admin_page = self.c.get(f'/secure-portal/clients/catalogquoterequest/{req.pk}/change/')
        self.assertContains(admin_page, 'استخدم السعر ده')

    def test_connector_reads_the_book(self):
        from claude_connector.tools import list_supplier_prices
        r = list_supplier_prices({'query': 'كارت بزنس', 'quantity': 1000}, None)
        self.assertEqual(r['count'], 1)
        self.assertEqual(r['prices'][0]['customer_unit_price_plus_20'], D('1.32'))
        self.assertEqual(list_supplier_prices({}, None)['count'], 2)   # من غير المنتهي
