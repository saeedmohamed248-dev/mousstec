"""💲 بند ١١ عند Instinct: بنود عرض السعر من قايمة الأسعار + لينك حاسبة المتر + ضريبة لكل بند."""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings

from inventory.tests.base import ERPTenantTestCase

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class QuoteLinesPriceListTests(ERPTenantTestCase):

    def setUp(self):
        from printing.models import PrintPriceRule, PrintPriceTier
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        self.rule = PrintPriceRule.objects.create(name='كارت بزنس 350 جم', unit_label='كارت')
        PrintPriceTier.objects.create(rule=self.rule, min_qty=1, unit_price=D('2.00'))
        PrintPriceTier.objects.create(rule=self.rule, min_qty=500, unit_price=D('1.20'))
        self.boss = User.objects.create_superuser('ql_boss', 'ql@x.com', 'x')
        self.c = Client()
        self.c.force_login(self.boss)

    def _quote(self, **kw):
        from printing.models import PriceQuotation
        return PriceQuotation.objects.create(title='كروت', customer_name='عميل', customer_phone='01055556666', **kw)

    def test_product_from_price_list_fills_description_and_tier_price(self):
        from printing.models import QuotationLine
        q = self._quote()
        line = QuotationLine.objects.create(quotation=q, price_rule=self.rule, quantity=D('1000'))
        self.assertEqual((line.description, line.unit_price, line.line_total),
                         ('كارت بزنس 350 جم', D('1.20'), D('1200.00')))
        typed = QuotationLine.objects.create(quotation=q, price_rule=self.rule, description='كروت مخصوصة',
                                             quantity=D('100'), unit_price=D('3'))
        self.assertEqual((typed.description, typed.unit_price), ('كروت مخصوصة', D('3')))  # المكتوب بالإيد بيفضل

    def test_admin_add_with_product_only_and_calculator_link(self):
        from printing.models import PriceQuotation
        url = '/secure-portal/printing/pricequotation/add/'
        page = self.c.get(url, HTTP_HOST=self.domain.domain)
        for text in ('name="lines-0-price_rule"', 'name="lines-0-tax_percent"', '/printing/pricing/meter/'):
            self.assertContains(page, text)
        data = {'title': 'عرض كروت', 'customer_name': 'شركة الأمل', 'customer_phone': '01066667777',
                'discount': '0', 'tax_percent': '0', 'status': 'draft', 'notes': '',
                'lines-TOTAL_FORMS': '1', 'lines-INITIAL_FORMS': '0', 'lines-MIN_NUM_FORMS': '0',
                'lines-MAX_NUM_FORMS': '1000', 'lines-0-price_rule': str(self.rule.pk), 'lines-0-description': '',
                'lines-0-quantity': '500', 'lines-0-unit_price': '0', 'lines-0-tax_percent': '',
                'lines-0-sort_order': '0'}
        resp = self.c.post(url, data, HTTP_HOST=self.domain.domain)
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and resp.context.get('errors'))
        q = PriceQuotation.objects.get(title='عرض كروت')
        line = q.lines.get()
        self.assertEqual((line.description, line.unit_price), ('كارت بزنس 350 جم', D('1.20')))
        self.assertEqual(q.total, D('600.00'))

    def test_line_without_product_or_description_is_refused(self):
        from django.core.exceptions import ValidationError
        from printing.models import QuotationLine
        line = QuotationLine(quotation=self._quote(), quantity=D('1'), unit_price=D('10'))
        with self.assertRaises(ValidationError):
            line.full_clean()

    def test_per_line_tax_with_discount_flows_to_total_page_and_order(self):
        from printing.models import QuotationLine
        from printing.views.finance import convert_quotation
        q = self._quote(discount=D('100'), tax_percent=D('14'))
        QuotationLine.objects.create(quotation=q, description='طباعة', quantity=D('1'), unit_price=D('600'))
        QuotationLine.objects.create(quotation=q, description='تصميم معفي', quantity=D('1'), unit_price=D('400'),
                                     tax_percent=D('0'))
        q.refresh_from_db()
        # الخصم 100 من 1000 = 10% ⇒ الضريبة = 600 × 14% × 0.9 = 75.60
        self.assertEqual(q.compute_tax(), D('75.60'))
        self.assertEqual(q.total, D('975.60'))
        page = self.c.get(f'/printing/quotation/view/{q.share_token}/', HTTP_HOST=self.domain.domain)
        self.assertContains(page, 'ضريبة البند 0%')
        self.assertContains(page, '75.60')
        q.status = 'accepted'
        q.save()
        order = convert_quotation(q)
        self.assertEqual((order.tax_amount, order.discount), (D('75.60'), D('100.00')))

    def test_quote_without_line_tax_keeps_old_math(self):
        from printing.models import QuotationLine
        q = self._quote(discount=D('50'), tax_percent=D('14'))
        QuotationLine.objects.create(quotation=q, description='بنر', quantity=D('2'), unit_price=D('250'))
        q.refresh_from_db()
        self.assertEqual((q.tax_amount, q.total), (D('63.00'), D('513.00')))   # (500 − 50) × 14%
