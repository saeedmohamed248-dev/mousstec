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
        self.assertNotIn('استوديو تصميم بالذكاء الاصطناعي', home)
        for url in self.PAGES:
            r = Client().get(url)
            self.assertEqual(r.status_code, 200, url)
            body = r.content.decode()
            for text in ('تصميم AI/شهر', 'تصاميم AI/شهر', 'تصاميم AI في الشهر'):
                self.assertNotIn(text, body, url)

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_plural_feature_line_and_compare_row_hidden(self):
        # 🐛 باقة Lite مكتوب فيها «10 تصاميم AI/شهر» (جمع) — ماكانتش بتتطابق مع «تصميم»
        from decimal import Decimal as D
        from django.core.cache import cache
        from clients.models import Plan
        self.addCleanup(cache.clear)   # كتالوج الباقات متخزّن في الكاش — مايسيبش أثر للاختبارات التانية
        Plan.objects.update_or_create(slug='print-lite-t', defaults=dict(
            name='Lite', industry='printing', monthly_price=D('400'), is_active=True,
            monthly_ai_designs_quota=10, features=['10 تصاميم AI/شهر', 'طلبات طباعة']))
        for url in self.PAGES:
            body = Client().get(url).content.decode()
            self.assertNotIn('10 تصاميم AI/شهر', body, url)
        from clients.services.plan_compare import compare_table
        table = compare_table(Plan.objects.filter(slug='print-lite-t'), {})
        self.assertNotIn('تصاميم AI في الشهر', [r['label'] for r in table['rows']])

    @override_settings(DESIGN_OFFERS_PUBLIC=True)
    def test_back_when_design_offers_reopen(self):
        home = Client().get('/').content.decode()
        self.assertIn('ai-studio-section', home)
        self.assertIn('شوف عينات تصميم', home)
        self.assertIn('تصميم AI/شهر', Client().get('/pricing/').content.decode())


@override_settings(ALLOWED_HOSTS=['*'])
class PrintingAiStudioHiddenTests(_TenantDomainMixin, TestCase):
    """🎨 «اه» (المالك، ١٩ ديسمبر): صفحة المطابع والبوت من غير AI Studio ولا «تصاميم بالذكاء الاصطناعي»."""

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_printing_page_has_no_ai_studio(self):
        r = Client().get('/printing/')
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertNotIn('AI Studio', body)
        self.assertNotIn('تصاميم بالذكاء الاصطناعي', body)
        self.assertNotIn('بالذكاء الاصطناعي.', body)   # مقدمة قسم المطابع
        self.assertIn('من عرض السعر لحد التسليم والتحصيل.', body)
        self.assertNotIn('توليد تصاميم بالذكاء الاصطناعي', body)

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_feature_catalog_and_bot_hide_ai_designs(self):
        from clients.services.feature_catalog import build_sections
        from clients.views._shared import _landing_bot_local_reply
        from clients.views.ai_assistant_views import landing_bot_knowledge
        titles = [row['title'] for sec in build_sections(is_en=False) for row in sec['items']]
        self.assertNotIn('تصاميم بالذكاء الاصطناعي', titles)
        for text in (_landing_bot_local_reply('عندكم نظام للمطابع؟'), landing_bot_knowledge()):
            self.assertNotIn('AI Studio', text)
            self.assertNotIn('تصميم AI مجاني', text)
            self.assertNotIn('متجر التصميم', text)
        self.assertNotIn('{AI_STUDIO_LINE}', landing_bot_knowledge())

    @override_settings(DESIGN_OFFERS_PUBLIC=True)
    def test_back_when_design_offers_reopen(self):
        from clients.views.ai_assistant_views import landing_bot_knowledge
        self.assertIn('AI Studio', Client().get('/printing/').content.decode())
        self.assertIn('AI Studio', landing_bot_knowledge())


class NoWelcomeDesignGiftTests(TestCase):
    """🎁 «شيلهم» (المالك، ١٩ ديسمبر): مفيش تصاميم هدية تلقائية للعملاء الجداد طول ما العروض مقفولة."""

    def _tenant(self, suffix):
        from clients.models import AIBonusGrant, Client as Tenant
        t = Tenant(schema_name=f'gift_{suffix}', name=f'Gift {suffix}', owner_name='Owner', phone='01000000000')
        t.auto_create_schema = False
        t.save()
        return list(AIBonusGrant.objects.filter(tenant=t).values_list('granted_designs', 'granted_whatsapp'))

    @override_settings(DESIGN_OFFERS_PUBLIC=False)
    def test_no_free_designs_while_closed(self):
        self.assertEqual(self._tenant('off'), [(0, 5)])
        self.assertEqual(_new_customer().free_designs_total or 0, 0)

    @override_settings(DESIGN_OFFERS_PUBLIC=True)
    def test_gift_back_when_reopened(self):
        self.assertEqual(self._tenant('on'), [(10, 5)])
        cust = _new_customer()
        cust.refresh_from_db()
        self.assertGreater(cust.free_designs_total, 0)


class TermsWithoutCardAutoRenewTests(TestCase):
    """«شيلهم»: الشروط والخصوصية مابتتكلمش عن التجديد التلقائي بالكارت المحفوظ."""

    def test_terms_and_privacy(self):
        from django.template.loader import render_to_string
        for name in ('terms_ar', 'terms_en', 'privacy_ar', 'privacy_en'):
            html = render_to_string(f'clients/legal/{name}.html')
            for text in ('التجديد التلقائي', 'حفظ الكارت', 'Auto-renewal', 'auto-renewal', 'saved-card'):
                self.assertNotIn(text, html, name)
