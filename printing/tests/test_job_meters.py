"""📏 بند ١٢ عند Instinct: خانات المتر واللفة والعدد على مهام الأوردر بدل النص الحر."""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings

from inventory.tests.base import ERPTenantTestCase

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class JobMetersTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')

    def _order(self):
        from printing.models import PrintCustomer, PrintOrder
        cust = PrintCustomer.objects.create(name='مطبعة النور', phone='01033334444')
        return PrintOrder.objects.create(customer=cust, status='confirmed')

    def test_meter_job_prices_by_meters_and_keeps_piece_count(self):
        from printing.models import PrintJob
        job = PrintJob.objects.create(order=self._order(), description='طباعة DTF', quantity=50,
                                      meters=D('14.98'), roll_width_cm=D('60'), unit_price=D('250'))
        self.assertEqual(job.total_price, D('3745.00'))          # 14.98 × 250 مش 50 × 250
        self.assertEqual(job.print_area_m2, D('8.9880'))         # 0.60 × 14.98
        roll = PrintJob.objects.create(order=job.order, description='رول', paper_size='roll_30',
                                       meters=D('2'), unit_price=D('100'))
        self.assertEqual(roll.print_area_m2, D('0.6000'))        # العرض من «رول 30 سم»
        plain = PrintJob.objects.create(order=job.order, description='كروت', quantity=500, unit_price=D('1.5'))
        self.assertEqual(plain.total_price, D('750.00'))         # الشغل العادي زي ما هو

    def test_fractional_quote_line_becomes_meters_not_free_text(self):
        from printing.models import PriceQuotation, QuotationLine
        from printing.views.finance import convert_quotation
        quote = PriceQuotation.objects.create(title='تيشيرتات', customer_name='عميل', customer_phone='01044445555',
                                              status='accepted')
        QuotationLine.objects.create(quotation=quote, description='طباعة DTF على القماش',
                                     quantity=D('14.98'), unit_price=D('250'))
        order = convert_quotation(quote)
        job = order.jobs.get()
        self.assertEqual((job.description, job.meters, job.quantity, job.unit_price, job.total_price),
                         ('طباعة DTF على القماش', D('14.98'), 1, D('250.00'), D('3745.00')))
        self.assertEqual(order.total_amount, D('3745.00'))
        boss = User.objects.create_superuser('mtr_boss', 'mt@x.com', 'x')
        c = Client()
        c.force_login(boss)
        page = c.get(f'/printing/order/{order.pk}/invoice/', HTTP_HOST=self.domain.domain)
        self.assertContains(page, '14.98')
        admin_page = c.get(f'/secure-portal/printing/printorder/{order.pk}/change/', HTTP_HOST=self.domain.domain)
        self.assertContains(admin_page, 'name="jobs-0-meters"')
        self.assertContains(admin_page, 'name="jobs-0-roll_width_cm"')

    def test_meter_calculator_quote_fills_meters_and_roll_width(self):
        from printing.models import MachineProfile, PrintCustomer, RollCostProfile, RollQuote
        from printing.roll_pricing import to_price_quotation
        from printing.views.finance import convert_quotation
        machine = MachineProfile.objects.create(name='DTF 60')
        profile = RollCostProfile.objects.create(name='DTF', roll_width_cm=D('60'), machine=machine)
        cust = PrintCustomer.objects.create(name='أحمد', phone='01000000009')
        rq = RollQuote.objects.create(profile=profile, customer=cust, mode='pieces', pieces=50,
                                      meters=D('15'), price_per_m=D('250'), price_total=D('3750'))
        order = convert_quotation(to_price_quotation(rq, accepted=True))
        job = order.jobs.order_by('pk').first()
        self.assertEqual((job.meters, job.quantity, job.roll_width_cm, job.total_price),
                         (D('15.00'), 50, D('60.00'), D('3750.00')))


@override_settings(ALLOWED_HOSTS=['*'])
class MetersShowAsTypedTests(ERPTenantTestCase):
    """بند ١٠ عند Instinct: 14.98 ظهرت في خانة سطر المهمة 14.979999542236328.
    الأمتار بقت Decimal في خانتها، فالخانة والفاتورة وسطر العرض لازم يعرضوها 14.98 بالحرف."""

    def test_converted_quote_shows_14_98_everywhere(self):
        from printing.models import PriceQuotation, QuotationLine
        from printing.views.finance import convert_quotation
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        quote = PriceQuotation.objects.create(title='DTF', customer_name='عميل', customer_phone='01077778888',
                                              status='accepted')
        QuotationLine.objects.create(quotation=quote, description='طباعة DTF على القماش',
                                     quantity=D('14.98'), unit_price=D('250'))
        boss = User.objects.create_superuser('mtr10_boss', 'm10@x.com', 'x')
        c = Client()
        c.force_login(boss)
        q_page = c.get(f'/secure-portal/printing/pricequotation/{quote.pk}/change/', HTTP_HOST=self.domain.domain)
        self.assertContains(q_page, 'name="lines-0-quantity" value="14.98"')
        order = convert_quotation(quote)
        page = c.get(f'/secure-portal/printing/printorder/{order.pk}/change/', HTTP_HOST=self.domain.domain)
        self.assertContains(page, 'name="jobs-0-meters" value="14.98"')
        self.assertContains(page, 'name="jobs-0-quantity" value="1"')
        for body in (page, c.get(f'/printing/order/{order.pk}/invoice/', HTTP_HOST=self.domain.domain)):
            self.assertNotContains(body, '14.979999')
