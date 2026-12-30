"""🏭 بيانات الماكينة والمكان في حاسبة المتر — طلب Instinct (٢٥ ديسمبر ٢٠٢٦، بعد بسكي برنت)
بتصحيحات سعيد في نفس اليوم:

* رقمين منفصلين: «حد الخسارة» = التكلفة المباشرة للمتر، و«نصيب المتر من الثابت».
* الثابت بيتقسم على الطاقة الطبيعية للماكينة، مش على شغل الشهر (عشان الشهر الواقف مايعملش دوامة أسعار).
  من غير طاقة طبيعية بنرجع لأمتار الشهر الفعلية مع تنبيه.
* الفرق «طاقة غير مستغلة»: في نقطة التعادل وتقرير الأرباح، ومش على سعر العميل.
* عمر الماكينة الافتراضي 3 سنين (ظاهر في الخانة ويتعدل)، والهيد بالشهور أولى من الأمتار.
* الهالك مرة واحدة لكل أمر تشغيل، مش لكل تصميم.
* «مصاريف المكان الشهرية»: إيجار + كهربا + عمالة + نت وتكييف + تنظيف.
* بنسأل عن الرولات: أمتار الشهر = الرولات × طول الرول.
* كاشف الهالك الحقيقي: «ركّبت رول جديد» ⇒ اللي اتفوتر من الرول قصاد طوله.
* البند الناقص «مش محسوب» ومعاه السبب، والبند اللي رقمه أكبر من سعر البيع لوحده بيطلع تنبيه بمعادلته.
(الأرقام بيانات اختبار بس — مش قيم في النظام.)
"""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.db import connection
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from inventory.tests.base import ERPTenantTestCase
from printing.models import RollConsumption, RollCostProfile, RollQuote
from printing.roll_pricing import break_even, meter_cost, quote_job, suspicious_lines, workshop_summary
from printing.roll_stock import mark_new_roll
from printing.tests.test_roll_pricing import FULL, TSHIRT, _p

User = get_user_model()

# خامات بسيطة: فيلم 20 + ملون 10 + أبيض 10 + بودر 4.5 = 44.5 للمتر
MATERIALS = dict(
    name='DTF 60', process='dtf', roll_width_cm=D('60'), side_margin_cm=D('1'), gap_cm=D('1'),
    film_roll_price=D('2000'), film_roll_length_m=D('100'),
    ink_cmyk_price_per_liter=D('1000'), ink_cmyk_ml_per_m=D('10'),
    ink_white_price_per_liter=D('1000'), ink_white_ml_per_m=D('10'), white_percent_default=D('100'),
    powder_price_per_kg=D('450'), powder_g_per_m=D('10'), sell_price_per_m=D('220'),
)
# معيار Instinct الأول: 600,000 / 5 سنين / 150 متر / إيجار وكهربا 4,300
BISKY = dict(MATERIALS, machine_price=D('600000'), machine_life_years=D('5'), monthly_meters=D('150'),
             monthly_rent=D('3000'), monthly_electricity=D('1300'))


class _ArabicTestCase(SimpleTestCase):
    """🐛 [FIX]: اختبار قبلنا في نفس الـ shard ممكن يسيب اللغة إنجليزي ⇒ النصوص هنا كانت بتطلع مترجمة وتقع."""

    def setUp(self):
        super().setUp()
        lang = translation.override('ar')
        lang.__enter__()
        self.addCleanup(lang.__exit__, None, None, None)


def _line(cost, key):
    return next(ln for ln in cost.lines if ln.key == key)


class CapacityBasisTests(_ArabicTestCase):
    def test_instinct_numbers_when_only_actual_meters_are_known(self):
        p = RollCostProfile(**BISKY)
        c = meter_cost(p)
        ws = workshop_summary(p, c)
        self.assertEqual(c.basis, 'actual')
        self.assertEqual(ws['machine'].display, D('66.67'))          # 600000 ÷ (5 × 12 × 150)
        self.assertEqual(ws['place'].display, D('28.67'))            # 4300 ÷ 150
        self.assertEqual(ws['place'].formula, '4,300 ÷ 150 متر في الشهر')
        self.assertTrue(D('132') <= c.per_meter <= D('151'), c.per_meter)   # 44.5 + 66.67 + 28.67
        self.assertEqual(c.direct, D('44.5'))                        # حد الخسارة

    def test_fixed_share_uses_normal_capacity_and_ignores_a_slow_month(self):
        busy = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500'), 'machine_life_years': D('3')})
        slow = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500'), 'machine_life_years': D('3'),
                                  'monthly_meters': D('50')})
        for p in (busy, slow):
            c = meter_cost(p)
            self.assertEqual(c.basis, 'capacity')
            self.assertEqual(_line(c, 'machine').display, D('33.33'))   # 600000 ÷ 36 شهر ÷ 500
            self.assertEqual(workshop_summary(p, c)['place'].display, D('8.60'))   # 4300 ÷ 500
        self.assertEqual(meter_cost(busy).per_meter, meter_cost(slow).per_meter)

    def test_rolls_per_month_become_actual_meters(self):
        p = RollCostProfile(**{**BISKY, 'monthly_meters': None, 'rolls_per_month': D('2')})
        c = meter_cost(p)
        self.assertEqual(c.basis_meters, D('200'))                   # 2 رول × 100 متر
        self.assertEqual(workshop_summary(p, c)['place'].display, D('21.50'))

    def test_nothing_to_spread_over_says_so(self):
        p = RollCostProfile(**{**BISKY, 'monthly_meters': None})
        c = meter_cost(p)
        ws = workshop_summary(p, c)
        self.assertIsNone(ws['machine'].value)
        self.assertIn('الطاقة الطبيعية للماكينة', ws['machine'].reason)
        self.assertFalse(c.complete)
        self.assertEqual(c.per_meter, D('44.5'))                     # الخامات بس، مش صفر صامت للباقي

    def test_place_costs_include_labor_internet_and_cleaning(self):
        p = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500'), 'monthly_labor': D('6000'),
                               'monthly_other': D('700'), 'monthly_cleaning': D('1000')})
        pl = workshop_summary(p, meter_cost(p))['place']
        self.assertEqual(pl.value, D('24'))                          # (3000+1300+6000+700+1000) ÷ 500
        self.assertEqual(pl.missing, [])
        partial = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500')})
        self.assertIn('النت والتكييف وغيره في الشهر', workshop_summary(partial, meter_cost(partial))['place'].missing)

    def test_head_by_months_wins_over_meters(self):
        p = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500'), 'head_price': D('15000'),
                               'head_life_months': D('5'), 'head_life_m': D('3000')})
        self.assertEqual(_line(meter_cost(p), 'head').value, D('6'))   # 15000 ÷ 5 ÷ 500 (مش ÷ 3000)


class RunWasteTests(_ArabicTestCase):
    def test_waste_is_once_per_job_not_per_design(self):
        base = quote_job(_p(waste_cm_per_run=D('0')), designs=TSHIRT, pieces=50)
        q = quote_job(_p(waste_cm_per_run=D('20')), designs=TSHIRT, pieces=50)
        self.assertEqual(q.base_meters, base.meters)
        self.assertEqual(q.run_waste_cm, D('20'))                    # مرة واحدة، مع إن فيه تصميمين × ٥٠ قطعة
        self.assertEqual(q.meters, base.meters + D('0.20'))
        self.assertEqual(q.run_waste_percent, (D('20') / base.layout.length_cm * 100).quantize(D('0.1')))
        self.assertEqual(q.price_total, (q.meters * D('300')).quantize(D('0.01')))
        self.assertTrue(q.cost_complete)

    def test_meters_job_gets_the_waste_too(self):
        q = quote_job(_p(waste_cm_per_run=D('15')), meters=D('5'))
        self.assertEqual(q.meters, D('5.15'))
        self.assertEqual(q.run_waste_percent, D('3.0'))

    def test_unset_waste_is_flagged_not_zero(self):
        q = quote_job(_p(waste_cm_per_run=None), designs=TSHIRT, pieces=50)
        self.assertTrue(q.run_waste_missing)
        self.assertIn('الهالك لكل أمر تشغيل (سم)', q.missing)
        self.assertFalse(q.cost_complete)
        self.assertTrue(q.complete)                                  # السعر بيطلع برضه (قرار المالك)
        self.assertEqual(q.meters, q.base_meters)


class LossFloorTests(_ArabicTestCase):
    def test_two_levels_under_cost(self):
        # FULL: المباشرة 150.81 والكاملة 210.81
        between = quote_job(_p(), meters=D('3'), price_per_m=D('180'))
        self.assertTrue(between.below_cost)
        self.assertFalse(between.below_direct)
        under = quote_job(_p(), meters=D('3'), price_per_m=D('140'))
        self.assertTrue(under.below_cost)
        self.assertTrue(under.below_direct)


class IdleCapacityTests(_ArabicTestCase):
    def test_idle_capacity_meter(self):
        p = RollCostProfile(**{**BISKY, 'capacity_meters_month': D('500'), 'monthly_meters': D('100')})
        be = break_even(p)
        self.assertEqual(be.fixed_monthly, D('14300.00'))            # 4300 + 600000 ÷ 60 شهر
        self.assertEqual(be.utilization, D('20'))
        self.assertEqual(be.actual_source, 'estimate')
        self.assertEqual(be.idle_monthly, D('11440.00'))             # 80% من الثابت
        self.assertEqual(be.cost_actual, D('187.50'))                # 44.5 + 14300 ÷ 100
        self.assertEqual(be.cost_half, D('101.70'))                  # 44.5 + 14300 ÷ 250
        self.assertEqual(be.cost_full, D('73.10'))                   # 44.5 + 14300 ÷ 500

    def test_no_capacity_no_meter(self):
        be = break_even(RollCostProfile(**BISKY))
        self.assertIsNone(be.capacity)
        self.assertIsNone(be.idle_monthly)


class SuspiciousLineTests(_ArabicTestCase):
    def test_a_line_bigger_than_the_sell_price_is_flagged(self):
        p = _p(head_life_m=D('1'))                                   # عمر الهيد «1» بدل 3000 متر
        bad = suspicious_lines(p, meter_cost(p))
        self.assertEqual([ln.key for ln in bad], ['head'])
        self.assertIn('60,000 ÷ 1', bad[0].formula)

    def test_normal_profile_has_nothing_suspicious(self):
        p = _p()
        self.assertEqual(suspicious_lines(p, meter_cost(p)), [])
        self.assertEqual(suspicious_lines(_p(sell_price_per_m=None), meter_cost(p)), [])


@override_settings(ALLOWED_HOSTS=['*'])
class WorkshopPageTests(ERPTenantTestCase):
    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.host = self.domain.domain
        self.boss = User.objects.create_superuser('ws_boss', 'w@x.com', 'x')
        self.c = Client()
        self.c.force_login(self.boss)
        self.url = reverse('printing:meter_calculator')

    def _post(self, p, **data):
        return self.c.post(self.url, {'profile': p.pk, 'act': 'workshop', **data}, HTTP_HOST=self.host)

    def test_empty_card_shows_not_counted_and_the_3_year_default(self):
        p = RollCostProfile.objects.create(name='بسكي', process='dtf', machine_price=D('600000'))
        r = self.c.get(self.url, {'profile': p.pk}, HTTP_HOST=self.host)
        self.assertContains(r, 'بيانات الماكينة والورشة')
        self.assertContains(r, 'مش محسوب — ناقص:')
        self.assertContains(r, 'name="machine_life_years" value="3"')   # افتراضي ظاهر ويتعدل
        p.refresh_from_db()
        self.assertIsNone(p.machine_life_years)                      # مش متحفظ لحد ما المطبعة تحفظ

    def test_shop_saves_once_and_the_cost_follows(self):
        p = RollCostProfile.objects.create(**MATERIALS)
        r = self._post(p, machine_price='٦٠٠٠٠٠', machine_life_years='3', head_price='15000', head_life_months='5',
                       capacity_meters_month='500', rolls_per_month='1.5', monthly_rent='3000',
                       monthly_electricity='1,300', monthly_labor='', monthly_other='700', monthly_cleaning='',
                       waste_cm_per_run='20')
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual((p.machine_price, p.machine_life_years, p.capacity_meters_month),
                         (D('600000'), D('3'), D('500')))
        self.assertEqual(p.monthly_meters, D('150'))                 # 1.5 رول × 100 متر
        self.assertIsNone(p.monthly_labor)                           # فاضي يفضل فاضي، مش صفر
        r = self.c.get(r['Location'], HTTP_HOST=self.host)
        self.assertContains(r, 'اتحفظت')
        self.assertContains(r, 'حد الخسارة')
        self.assertContains(r, 'عداد الطاقة الفاضية')
        self.assertEqual(r.context['workshop']['machine'].display, D('33.33'))
        self.assertEqual(r.context['be'].utilization, D('30'))       # 150 من 500
        r = self.c.post(self.url, {'profile': p.pk, 'mode': 'pieces', 'pieces': '20',
                                   'd0_w': '28', 'd0_h': '35', 'd0_n': '1'}, HTTP_HOST=self.host)
        self.assertEqual(r.context['q'].run_waste_cm, D('20'))
        self.assertContains(r, 'هالك أمر التشغيل')

    def test_slow_month_warning_without_capacity(self):
        p = RollCostProfile.objects.create(**BISKY)
        r = self.c.get(self.url, {'profile': p.pk}, HTTP_HOST=self.host)
        self.assertContains(r, 'اكتب الطاقة الطبيعية للماكينة')

    def test_zero_and_bad_numbers_are_refused(self):
        p = RollCostProfile.objects.create(name='بسكي', process='dtf')
        r = self._post(p, machine_price='600000', capacity_meters_month='0')
        self.assertContains(r, 'لازم يبقى أكبر من صفر')
        r = self._post(p, machine_price='abc')
        self.assertContains(r, 'لازم يبقى رقم')
        r = self._post(p, machine_price='9' * 20)
        self.assertContains(r, 'رقم كبير قوي')
        p.refresh_from_db()
        self.assertIsNone(p.machine_price)

    def test_staff_who_can_only_view_cannot_save(self):
        p = RollCostProfile.objects.create(name='بسكي', process='dtf')
        staff = User.objects.create_user('ws_staff', 's@x.com', 'x', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_rollcostprofile'))
        c = Client()
        c.force_login(staff)
        r = c.get(self.url, {'profile': p.pk}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'name="act" value="workshop"')
        for act in ('workshop', 'new_roll'):
            r = c.post(self.url, {'profile': p.pk, 'act': act, 'machine_price': '1'}, HTTP_HOST=self.host)
            self.assertEqual(r.status_code, 403)
        p.refresh_from_db()
        self.assertIsNone(p.machine_price)
        self.assertIsNone(p.roll_started_at)

    def test_suspicious_line_warning_on_the_page(self):
        p = RollCostProfile.objects.create(**{**FULL, 'head_life_m': D('1')})
        r = self.c.get(self.url, {'profile': p.pk}, HTTP_HOST=self.host)
        self.assertContains(r, 'غالباً فيه خانة مكتوبة غلط')

    def _printed(self, p, meters):
        q = RollQuote.objects.create(profile=p, meters=meters, price_per_m=D('220'), price_total=meters * 220)
        return RollConsumption.objects.create(quote=q, profile=p, meters_run=meters)

    def test_real_waste_detector(self):
        p = RollCostProfile.objects.create(**{**MATERIALS, 'film_waste_m_per_run': D('1'), 'run_length_m': D('20')})
        self.assertIsNone(mark_new_roll(p))                          # أول ضغطة بتبدأ العد بس
        self._printed(p, D('40'))
        self._printed(p, D('45'))
        r = self.c.post(self.url, {'profile': p.pk, 'act': 'new_roll'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.last_roll_billed_m, D('85.00'))
        self.assertEqual(p.last_roll_waste_percent, D('15.0'))       # (100 − 85) ÷ 100
        r = self.c.get(self.url, {'profile': p.pk}, HTTP_HOST=self.host)
        self.assertContains(r, 'الهالك الحقيقي 15.0%')
        self.assertContains(r, 'الهالك المكتوب في إعداداتك 5.0%')
        # شغل الرول الجديد بس بيتحسب في الضغطة اللي بعدها
        self._printed(p, D('90'))
        self.assertEqual(mark_new_roll(p), (D('90.00'), D('10.0')))

    def test_profit_report_shows_idle_capacity(self):
        p = RollCostProfile.objects.create(**{**BISKY, 'capacity_meters_month': D('500')})
        self._printed(p, D('100'))
        r = self.c.get(reverse('printing:profit_loss_report'), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'طاقة غير مستغلة')
        row = r.context['idle_rows'][0]
        self.assertEqual(row['utilization'], D('20'))
        self.assertEqual(row['idle_cost'], D('11440.00'))
