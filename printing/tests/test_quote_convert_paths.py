"""بند ٢ عند Instinct: تحويل عرض السعر المقبول لأوردر — من زرار صفحة العرض ومن الإجراء الجماعي في الليستة."""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings

from inventory.tests.base import ERPTenantTestCase
from printing.models import PriceQuotation, QuotationLine

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class QuoteConvertPathsTests(ERPTenantTestCase):
    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        self.host = self.domain.domain
        self.c = Client()
        self.c.force_login(User.objects.create_superuser('conv_boss', 'cv@x.com', 'x'))

    def _quote(self, status='accepted'):
        q = PriceQuotation.objects.create(customer_name='زبون', customer_phone='01012121212', title='كروت',
                                          status=status)
        QuotationLine.objects.create(quotation=q, description='كروت', quantity=1, unit_price=D('300'))
        return q

    def test_accepted_quote_page_has_a_working_convert_button(self):
        q = self._quote()
        page = self.c.get(f'/secure-portal/printing/pricequotation/{q.pk}/change/', HTTP_HOST=self.host)
        self.assertContains(page, f'/secure-portal/printing/pricequotation/{q.pk}/convert/')
        self.c.post(f'/secure-portal/printing/pricequotation/{q.pk}/convert/', HTTP_HOST=self.host)
        q.refresh_from_db()
        self.assertEqual(q.status, 'converted')
        page = self.c.get(f'/secure-portal/printing/pricequotation/{q.pk}/change/', HTTP_HOST=self.host)
        self.assertContains(page, q.converted_order.order_number)          # رقم الأوردر مكان «-»

    def test_bulk_action_from_the_list_converts_too(self):
        q = self._quote()
        r = self.c.post('/secure-portal/printing/pricequotation/',
                        {'action': 'convert_to_order', '_selected_action': [str(q.pk)], 'index': '0'},
                        HTTP_HOST=self.host, follow=True)
        q.refresh_from_db()
        self.assertEqual(q.status, 'converted', r.content.decode()[:500])

    def test_sent_quote_has_no_convert_button_and_is_refused(self):
        q = self._quote(status='sent')
        page = self.c.get(f'/secure-portal/printing/pricequotation/{q.pk}/change/', HTTP_HOST=self.host)
        self.assertNotContains(page, f'/secure-portal/printing/pricequotation/{q.pk}/convert/')
        self.c.post(f'/secure-portal/printing/pricequotation/{q.pk}/convert/', HTTP_HOST=self.host)
        q.refresh_from_db()
        self.assertEqual(q.status, 'sent')

    def test_quote_form_is_one_page_with_title_first(self):
        """بند ٩: الفورم كان بيفتح على تاب «بيانات العميل» والعنوان والبنود في تابات تانية."""
        q = self._quote(status='draft')
        page = self.c.get(f'/secure-portal/printing/pricequotation/{q.pk}/change/', HTTP_HOST=self.host)
        self.assertNotContains(page, 'id="jazzy-tabs"')
        html = page.content.decode()
        self.assertLess(html.index('name="title"'), html.index('name="customer_name"'))


@override_settings(ALLOWED_HOSTS=['*'])
class ProductionCardDetailsTests(ERPTenantTestCase):
    """بند ١٣: كارت الإنتاج عليه التسليم والمصمم والوقت."""

    def test_card_shows_due_designer_and_time(self):
        from printing.models import Designer, PrintCustomer, PrintJob, PrintOrder
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        boss = User.objects.create_superuser('card_boss', 'cb@x.com', 'x')
        c = Client()
        c.force_login(boss)
        des_user = User.objects.create_user('des1', 'd@x.com', 'x', first_name='سارة', last_name='المصممة')
        designer = Designer.objects.create(user=des_user)
        order = PrintOrder.objects.create(customer=PrintCustomer.objects.create(name='ع', phone='01000000099'),
                                          status='confirmed')
        PrintJob.objects.create(order=order, description='لوجو', quantity=1, unit_price=D('100'),
                                designer=designer, actual_time_hours=D('1.5'))
        r = c.get('/printing/production/', HTTP_HOST=self.domain.domain)
        self.assertContains(r, 'سارة المصممة')
        self.assertContains(r, '1.5')
        self.assertContains(r, 'مش متحدد')
