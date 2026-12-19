"""
🎨 عروض التصميم مقفولة للجمهور (قرار المالك، ديسمبر ٢٠٢٦).

* مفيش «تصاميم هدية» ولا متجر تصاميم ولا باقات تصميم على الصفحات العامة —
  مكانها سطر «عاوز تصميم؟ ابعتلنا على واتساب».
* شراء باقة تصميم جديدة (متجر أو top-up للعملاء والمصممين) بيترفض بـ 410.
* التصاميم المجانية مبتشتغلش؛ الرصيد المدفوع القديم بيكمّل عادي.
* الدفع بالكارت مش معروض («قريباً») — إنستاباي وفودافون كاش بس.
"""
from __future__ import annotations

import json
from decimal import Decimal

from django.test import Client, TestCase, override_settings

from clients.models import DesignPackage, DesignPurchase
from clients.tests.test_printing_customer_flow import (
    _client_for, _new_customer, _TenantDomainMixin,
)

STORE = '/marketplace/design-store/'


@override_settings(ALLOWED_HOSTS=['*'], DESIGN_OFFERS_PUBLIC=False)
class DesignOffersClosedTests(_TenantDomainMixin, TestCase):

    def setUp(self):
        self.pkg, _ = DesignPackage.objects.update_or_create(slug='d20', defaults=dict(
            target_audience='designer', name_ar='باقة 20 تصميم', designs_count=20,
            designer_designs_count=20, price_egp=Decimal('149.00'), is_active=True))
        self.customer = _new_customer()
        self.c = _client_for(self.customer)

    def test_homepage_has_no_free_design_offers(self):
        html = Client().get('/').content.decode()
        self.assertNotIn('10 تصاميم هدية', html)
        self.assertNotIn('25 تصميم بـ 32 جنيه', html)
        self.assertNotIn('href="/marketplace/design-store/"', html)
        self.assertIn('عاوز تصميم؟ ابعتلنا على واتساب', html)
        self.assertIn('https://wa.me/', html)

    def test_printing_landing_has_no_design_packages(self):
        html = Client().get('/printing/').content.decode()
        self.assertNotIn('AI Design Store', html)
        self.assertNotIn('تصميم واحد مجاني', html)
        self.assertNotIn('سوق تصاميم بضمان دفع آمن', html)
        self.assertNotIn('باقات تصاميم جاهزة تشتريها', html)
        self.assertIn('عاوز تصميم؟ ابعتلنا على واتساب', html)

    def test_store_shows_contact_page_without_paid_balance(self):
        for client in (Client(), self.c):
            r = client.get(STORE)
            self.assertEqual(r.status_code, 200)
            self.assertTemplateUsed(r, 'clients/marketplace/design_store_closed.html')

    def test_paid_balance_keeps_the_store_open(self):
        DesignPurchase.objects.create(customer=self.customer, package=self.pkg, designs_total=20,
                                      price_paid=Decimal('149.00'), payment_method='instapay',
                                      status='paid')
        r = self.c.get(STORE)
        self.assertTemplateUsed(r, 'clients/marketplace/design_store.html')

    def test_new_design_purchases_are_refused(self):
        r = self.c.post(f'{STORE}buy/d20/', {'payment_method': 'instapay'})
        self.assertEqual(r.status_code, 410)
        r = self.c.post('/printing-copilot/api/topup/purchase/', json.dumps(
            {'package_slug': 'cust_20', 'audience': 'customer', 'payment_method': 'instapay'}),
            content_type='application/json')
        self.assertEqual(r.status_code, 410)
        self.assertFalse(DesignPurchase.objects.filter(customer=self.customer).exists())

    def test_free_designs_are_not_used(self):
        self.customer.free_designs_total = 3
        self.customer.save(update_fields=['free_designs_total'])
        r = self.c.post(f'{STORE}generate/', {'title': 'لوجو', 'description': 'لوجو مطبعة'})
        self.assertEqual(r.status_code, 403)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.free_designs_used, 0)

    def test_open_flag_brings_offers_back(self):
        with self.settings(DESIGN_OFFERS_PUBLIC=True):
            html = Client().get('/').content.decode()
            self.assertIn('href="/marketplace/design-store/"', html)
            self.assertTemplateUsed(Client().get(STORE), 'clients/marketplace/design_store.html')


@override_settings(ALLOWED_HOSTS=['*'], PAYMOB_CARD_SUBSCRIPTIONS=False)
class NoCardPaymentTests(_TenantDomainMixin, TestCase):

    def test_pricing_shows_no_card_option(self):
        html = Client().get('/pricing/').content.decode()
        self.assertNotIn('بطاقة فيزا / ماستركارد', html)
        self.assertIn('فودافون كاش', html)
        self.assertIn('InstaPay', html)

    def test_terms_list_instapay_and_vodafone_cash_only(self):
        for path in ('/terms/', '/terms/?lang=en'):
            html = Client().get(path).content.decode()
            self.assertNotIn('Paymob', html)


class DesignStoreFeatureLineTests(TestCase):
    """🐛 [FIX]: سطر «متجر التصاميم» في كتالوج المميزات بيختفي طول ما العروض مقفولة."""

    def _titles(self):
        from clients.services.feature_catalog import build_sections
        return [row['title'] for sec in build_sections(is_en=False) for row in sec['items']]

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_hidden_while_closed(self):
        self.assertNotIn('متجر التصاميم', self._titles())

    @override_settings(DESIGN_OFFERS_PUBLIC=True)
    def test_back_when_reopened(self):
        self.assertIn('متجر التصاميم', self._titles())


@override_settings(ALLOWED_HOSTS=['*'])
class AiDesignLinesHiddenTests(_TenantDomainMixin, TestCase):
    """🎨 «شيلهم» (المالك، ١٩ ديسمبر): AI Studio و«عينات تصميم» و«N تصميم AI/شهر» مش على الصفحات العامة."""

    PAGES = ('/pricing/', '/printing/')

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_hidden_while_design_offers_are_closed(self):
        home = Client().get('/').content.decode()
        self.assertNotIn('شوف عينات تصميم', home)
        self.assertNotIn('ai-studio-section', home)
        self.assertNotIn('صمم احترافياً بالذكاء الاصطناعي', home)
        for url in self.PAGES:
            r = Client().get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertNotIn('تصميم AI/شهر', r.content.decode(), url)

    @override_settings(DESIGN_OFFERS_PUBLIC=True)
    def test_back_when_design_offers_reopen(self):
        home = Client().get('/').content.decode()
        self.assertIn('ai-studio-section', home)
        self.assertIn('شوف عينات تصميم', home)
        self.assertIn('تصميم AI/شهر', Client().get('/pricing/').content.decode())
