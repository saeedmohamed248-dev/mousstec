"""📦 المرحلة ٣ من تسعير المتر: الخصم من المخزون، عداد الماكينة، وتنبيهات الهيد والصيانة."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from inventory.tests.base import ERPTenantTestCase
from printing.models import (
    PrintCustomer, PrintJobMaterial, PrintMaterial, RollConsumption, RollCostProfile, RollQuote,
)
from printing.roll_pricing import to_print_order
from printing.roll_stock import machine_alerts, mark_head_changed, mark_maintenance, planned_usage
from printing.tests.test_roll_pricing import FULL

User = get_user_model()


def _quote(profile, **kw):
    return RollQuote(profile=profile, mode='meters', meters=D('10'), price_per_m=D('300'),
                     price_total=D('3000'), **kw)


class PlannedUsageTests(SimpleTestCase):
    def test_full_line(self):
        p = RollCostProfile(**FULL)
        run, usage = planned_usage(_quote(p, white_percent=D('80')))
        # فيلم 10 + هالك (10 ÷ 20 × 1) = 10.5 · ملون 15 × 10 · أبيض 20 × 10 × 80% · بودر 30 × 10
        self.assertEqual(run, D('10.50'))
        self.assertEqual(usage, {'film_m': D('10.50'), 'ink_cmyk_ml': D('150.00'), 'ink_white_ml': D('160.00'),
                                 'powder_g': D('300.00')})

    def test_white_uses_line_default_and_missing_rates_are_skipped(self):
        p = RollCostProfile(**{**FULL, 'powder_g_per_m': None, 'film_waste_m_per_run': None})
        run, usage = planned_usage(_quote(p))
        self.assertEqual(run, D('10.00'))
        self.assertEqual(usage['ink_white_ml'], D('200.00'))
        self.assertNotIn('powder_g', usage)


class MachineAlertTests(SimpleTestCase):
    def test_head_by_meters(self):
        p = RollCostProfile(**FULL)  # الهيد 3000 متر
        p.meters_printed = D('2600')
        self.assertEqual(machine_alerts(p), [])
        p.meters_printed = D('2750')
        self.assertEqual(machine_alerts(p)[0][0], 'warn')
        p.meters_printed = D('3100')
        self.assertEqual(machine_alerts(p)[0][0], 'bad')
        p.head_changed_at_m = D('3100')
        self.assertEqual(machine_alerts(p), [])

    def test_head_by_months(self):
        p = RollCostProfile(**{**FULL, 'head_life_m': None, 'head_life_months': D('6')},
                            head_changed_on=date(2026, 6, 1))
        self.assertEqual(machine_alerts(p, today=date(2026, 9, 1)), [])
        self.assertEqual(machine_alerts(p, today=date(2026, 12, 19))[0][0], 'bad')

    def test_maintenance(self):
        p = RollCostProfile(**FULL, maintenance_every_m=D('500'))
        p.meters_printed = D('499')
        self.assertEqual(machine_alerts(p), [])
        p.meters_printed = D('520')
        self.assertIn('الصيانة', machine_alerts(p)[0][1])


@override_settings(ALLOWED_HOSTS=['*'])
class ConsumptionTests(ERPTenantTestCase):
    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.film = PrintMaterial.objects.create(name='فيلم DTF 60', category='other', unit='متر',
                                                 quantity=D('100'), cost_per_unit=D('21'))
        self.cmyk = PrintMaterial.objects.create(name='حبر ملون', category='ink', unit='مل',
                                                 quantity=D('1000'), cost_per_unit=D('1.25'))
        self.white = PrintMaterial.objects.create(name='حبر أبيض', category='ink', unit='مل',
                                                  quantity=D('50'), cost_per_unit=D('1.25'))
        self.p = RollCostProfile.objects.create(**FULL, film_material=self.film, ink_cmyk_material=self.cmyk,
                                                ink_white_material=self.white)
        self.cust = PrintCustomer.objects.create(name='أحمد', phone='01000000001')
        self.q = RollQuote.objects.create(profile=self.p, customer=self.cust, mode='meters', meters=D('10'),
                                          price_per_m=D('300'), price_total=D('3000'), white_percent=D('80'))
        self.order = to_print_order(self.q)
        self.q.refresh_from_db()
        self.job = self.q.print_job

    def _printed(self):
        self.job.proof_waived = True
        self.job.stage = 'finishing'
        self.job.save()

    def test_order_links_the_meters_job(self):
        self.assertIsNotNone(self.job)
        self.assertEqual(self.job.order, self.order)
        self.assertFalse(RollConsumption.objects.exists())   # لسه ماتطبعش

    def test_printing_deducts_once_and_counts_meters(self):
        self._printed()
        cons = RollConsumption.objects.get()
        self.assertEqual((cons.film_m, cons.ink_cmyk_ml, cons.ink_white_ml), (D('10.50'), D('150.00'), D('160.00')))
        for m in (self.film, self.cmyk, self.white):
            m.refresh_from_db()
        self.assertEqual(self.film.quantity, D('89.50'))
        self.assertEqual(self.cmyk.quantity, D('850.00'))
        # الأبيض مش كفاية (50 مل والمطلوب 160): مابيوقفش الشغل، وبيتسجّل
        self.assertEqual(self.white.quantity, D('50.00'))
        self.assertIn('الحبر الأبيض', cons.warnings)
        self.assertIn('البودر', cons.warnings)   # مش مربوط بصنف
        self.p.refresh_from_db()
        self.assertEqual(self.p.meters_printed, D('10.50'))
        self.assertEqual(PrintJobMaterial.objects.filter(job=self.job).count(), 2)
        # المهمة تكمل لآخرها: مفيش خصم تاني
        self.job.stage = 'done'
        self.job.save()
        self.assertEqual(RollConsumption.objects.count(), 1)
        self.film.refresh_from_db()
        self.assertEqual(self.film.quantity, D('89.50'))

    def test_head_and_maintenance_marks(self):
        self._printed()
        self.p.refresh_from_db()
        mark_head_changed(self.p, on=date(2026, 12, 19))
        mark_maintenance(self.p)
        self.p.refresh_from_db()
        self.assertEqual((self.p.head_changed_at_m, self.p.last_maintenance_m), (D('10.50'), D('10.50')))

    def test_calculator_shows_machine_alerts(self):
        RollCostProfile.objects.filter(pk=self.p.pk).update(meters_printed=D('2900'))
        u = User.objects.create_superuser('stock_boss', 's@x.com', 'x')
        c = Client()
        c.force_login(u)
        r = c.get(reverse('printing:meter_calculator'), HTTP_HOST=self.domain.domain)
        self.assertContains(r, 'جهّز هيد جديد')


@override_settings(ALLOWED_HOSTS=['*'])
class DoubleDeductionGuardTests(ConsumptionTests):
    """سؤال Instinct: المهمة تتخصم مرتين لو اتسجّلت بالإيد كمان؟ لأ، من الناحيتين."""

    def test_manual_line_before_printing_is_not_deducted_again(self):
        PrintJobMaterial.objects.create(job=self.job, material=self.film, quantity=D('12'))
        self._printed()
        self.film.refresh_from_db()
        self.assertEqual(self.film.quantity, D('88.00'))        # 100 − 12 بالإيد، مفيش 10.5 تانيين
        cons = RollConsumption.objects.get()
        self.assertIn('بالإيد', cons.warnings)
        self.assertEqual(PrintJobMaterial.objects.filter(job=self.job, material=self.film).count(), 1)

    def test_admin_refuses_adding_an_auto_deducted_material_again(self):
        from printing.admin.production import PrintJobMaterialForm
        self._printed()
        form = PrintJobMaterialForm(data={'material': self.film.pk, 'quantity': '5'},
                                    instance=PrintJobMaterial(job=self.job))
        self.assertFalse(form.is_valid())
        self.assertIn('اتخصم تلقائي', str(form.errors))
        other = PrintMaterial.objects.create(name='شريط', unit='متر', quantity=D('10'))
        ok = PrintJobMaterialForm(data={'material': other.pk, 'quantity': '1'},
                                  instance=PrintJobMaterial(job=self.job))
        self.assertTrue(ok.is_valid())

    # الاختبارات الموروثة من ConsumptionTests مش محتاجة تتعاد هنا
    test_order_links_the_meters_job = None
    test_printing_deducts_once_and_counts_meters = None
    test_head_and_maintenance_marks = None
    test_calculator_shows_machine_alerts = None


@override_settings(ALLOWED_HOSTS=['*'])
class QuotationPathDeductionTests(ERPTenantTestCase):
    """بج Instinct على 569: الشغلانة اتحوّلت عرض سعر ← أوردر من صفحة العروض، ودخلت «طباعة»،
    والفيلم فضل زي ما هو ومفيش ولا رسالة."""

    def setUp(self):
        from printing.models import MachineProfile
        from printing.roll_pricing import to_price_quotation
        from printing.views.finance import convert_quotation
        ERPTenantTestCase.setUp(self)
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.film = PrintMaterial.objects.create(name='فيلم DTF 60', category='other', unit='متر',
                                                 quantity=D('95'), cost_per_unit=D('21'))
        self.machine = MachineProfile.objects.create(name='ماكينة DTF 60')
        self.p = RollCostProfile.objects.create(**FULL, film_material=self.film, machine=self.machine)
        self.cust = PrintCustomer.objects.create(name='أحمد', phone='01000000002')
        self.q = RollQuote.objects.create(profile=self.p, customer=self.cust, mode='meters', meters=D('10'),
                                          price_per_m=D('300'), price_total=D('3000'))
        quotation = to_price_quotation(self.q, accepted=True)
        self.order = convert_quotation(quotation)   # نفس زرار «حوّل لأوردر» في صفحة العرض
        self.job = self.order.jobs.order_by('pk').first()
        self.job.refresh_from_db()

    def _to(self, stage):
        self.job.proof_waived = True
        self.job.stage = stage
        self.job.save()

    def test_conversion_from_quotation_page_links_job_and_machine(self):
        self.q.refresh_from_db()
        self.assertEqual(self.q.print_job_id, self.job.pk)
        self.assertEqual(self.job.machine_id, self.machine.pk)

    def test_entering_printing_deducts_film(self):
        from printing.roll_stock import stock_report
        self._to('printing')
        self.film.refresh_from_db()
        self.assertEqual(self.film.quantity, D('84.50'))     # 95 − (10 + هالك 0.5)
        self.assertEqual(RollConsumption.objects.count(), 1)
        level, text = stock_report(self.job)
        self.assertEqual(level, 'warning')                   # الحبر والبودر مش مربوطين
        self.assertIn('الفيلم 10.5', text)
        self.assertIn('الحبر الملون', text)
        self._to('finishing')
        self.film.refresh_from_db()
        self.assertEqual(self.film.quantity, D('84.50'))     # مرة واحدة بس

    def test_old_unlinked_order_is_picked_up_on_next_save(self):
        RollQuote.objects.filter(pk=self.q.pk).update(print_job=None)   # أوردرات اتعملت قبل التصليح
        self._to('printing')
        self.film.refresh_from_db()
        self.assertEqual(self.film.quantity, D('84.50'))

    def test_unlinked_film_is_said_on_the_job_and_the_calculator(self):
        RollCostProfile.objects.filter(pk=self.p.pk).update(film_material=None)
        u = User.objects.create_superuser('film_boss', 'f@x.com', 'x')
        c = Client()
        c.force_login(u)
        r = c.get(reverse('admin:printing_printjob_change', args=[self.job.pk]), HTTP_HOST=self.domain.domain)
        self.assertContains(r, 'المخزون مش هيتخصم')
        r = c.get(reverse('printing:meter_calculator'), HTTP_HOST=self.domain.domain)
        self.assertContains(r, 'مش مربوط بصنف في المخزن')
        # والنقل لـ«طباعة» من لوحة الإنتاج بيقول اللي ماتخصمش
        self.job.proof_waived = True
        self.job.stage = 'proof'
        self.job.save()
        r = c.post(reverse('printing:production_job_advance', args=[self.job.pk]), HTTP_HOST=self.domain.domain,
                   follow=True)
        self.assertContains(r, 'ماتخصمش')


@override_settings(ALLOWED_HOSTS=['*'])
class InstinctSmallFixesTests(ERPTenantTestCase):
    """آخر ملاحظات Instinct: رصيد الصنف الافتتاحي، اسم العميل قبل الأوردر، وخانة الخامة المستخبية."""

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.u = User.objects.create_superuser('small_boss', 'sb@x.com', 'x')
        self.c = Client()
        self.c.force_login(self.u)
        self.h = {'HTTP_HOST': self.domain.domain}

    def test_new_material_keeps_opening_quantity_and_unit(self):
        url = reverse('admin:printing_printmaterial_add')
        r = self.c.get(url, **self.h)
        self.assertContains(r, 'رصيد أول المدة')
        self.assertContains(r, 'list="mtUnits"')
        r = self.c.post(url, {'name': 'فيلم DTF', 'category': 'other', 'unit': 'متر', 'quantity': '95',
                              'min_stock': '5', 'cost_per_unit': '21'}, follow=True, **self.h)
        m = PrintMaterial.objects.get(name='فيلم DTF')
        self.assertEqual((m.unit, m.quantity), ('متر', D('95.00')))
        self.assertContains(r, 'برصيد افتتاحي 95 متر')

    def test_order_from_calculator_asks_for_the_customer_name_first(self):
        p = RollCostProfile.objects.create(**FULL)
        r = self.c.post(reverse('printing:meter_calculator'),
                        {'profile': p.pk, 'mode': 'meters', 'meters': '10', 'save': 'order'}, **self.h)
        self.assertContains(r, 'اكتب اسم العميل فوق الأول')
        self.assertFalse(RollQuote.objects.exists())          # ماتحفظش ولا اتعمل أوردر نصه
        # عرض متحفظ من غير اسم: الاسم بيتكتب جنب «حوّل لأوردر»
        q = RollQuote.objects.create(profile=p, mode='meters', meters=D('10'), price_per_m=D('300'),
                                     price_total=D('3000'))
        r = self.c.post(reverse('printing:meter_calculator'), {'act': 'to_order', 'quote_id': q.pk}, **self.h)
        self.assertContains(r, 'اكتب اسم العميل جنب')
        r = self.c.post(reverse('printing:meter_calculator'),
                        {'act': 'to_order', 'quote_id': q.pk, 'customer': 'منى'}, **self.h)
        self.assertEqual(r.status_code, 302)
        q.refresh_from_db()
        self.assertEqual(q.customer_name or q.customer.name, 'منى')
        self.assertIsNotNone(q.print_job_id)

    def test_materials_used_picker_is_a_plain_select(self):
        from printing.admin.production import PrintJobMaterialForm
        html = str(PrintJobMaterialForm()['material'])
        self.assertIn('data-autocomplete-light-function="select2"', html)   # Jazzmin مابيلبسهاش select2
