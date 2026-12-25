"""📏 تسعير الرول بالمتر (DTF والسبليميشن) — printing/roll_pricing.py + حاسبة المتر.

شروط القبول (سبيك Instinct + تصحيح المالك ١٩ ديسمبر ٢٠٢٦):
* مطبعة جديدة تلاقي الحاسبة فاضية، والنظام يرفض يطلّع سعر من غير مدخلاتها هي (مفيش أي رقم من عندنا).
* التكلفة بند بند بمعادلته، وسعر المطبعة هو سعرها هي من غير أي إضافة.
* وضع Mouss Tec بس: سعر العميل = سعر المطبعة × 1.2 مقرّب لأقرب جنيه.
* سعر بيع أقل من التكلفة مايتحفظش من غير تأكيد صريح، وأقل سعر للمتر بيمنع أي سعر خاص تحته.
* من مقاسات التصميمات وعدد القطع: كام متر، وكام قطعة في المتر، وسعر القطعة — من غير آلة حاسبة.
* عرض السعر للعميل مافيهوش أي بند تكلفة.
(الأرقام هنا بيانات اختبار بس — مش قيم في النظام.)
"""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from inventory.tests.base import ERPTenantTestCase
from printing.models import PrintCustomer, RollCostProfile, RollPriceTier, RollQuote
from printing.roll_pricing import (
    Design, check_sell_price, check_tier_prices, compare_lines, margin_percent, meter_cost, nest,
    platform_customer_price, quote_job, whatsapp_quote,
)
from printing.roll_pricing import break_even

User = get_user_model()

FULL = dict(
    name='DTF 60', process='dtf', roll_width_cm=D('60'), side_margin_cm=D('1'), gap_cm=D('1'),
    film_roll_price=D('3000'), film_roll_length_m=D('100'),
    ink_cmyk_price_per_liter=D('2500'), ink_cmyk_ml_per_m=D('15'),
    ink_white_price_per_liter=D('2500'), ink_white_ml_per_m=D('20'), white_percent_default=D('100'),
    powder_price_per_kg=D('800'), powder_g_per_m=D('30'),
    film_waste_m_per_run=D('1'), run_length_m=D('20'), ink_purge_ml_per_day=D('10'), work_days_per_month=D('25'),
    reprint_percent=D('5'), waste_cm_per_run=D('0'),
    machine_price=D('600000'), machine_life_years=D('5'),
    head_price=D('60000'), head_life_m=D('3000'), monthly_meters=D('1000'),
    monthly_electricity=D('3000'), monthly_labor=D('20000'), monthly_rent=D('7000'),
    monthly_other=D('0'), monthly_cleaning=D('0'),
    press_cost_per_press=D('4'), press_price_per_press=D('10'),
    sell_price_per_m=D('300'),
)
# مباشرة: فيلم 30 + هالك فيلم (1÷20×30) 1.5 + حبر 37.5 + أبيض 50 + بودر 24 + تنظيف (10×25×2500÷1000÷1000) 0.625
#         = 143.625 + إعادة طباعة 5% = 150.80625
# ثابتة: إيجار 7 + كهربا 3 + عمالة 20 + ماكينة (600000÷60 شهر÷1000) 10 + هيد (60000÷3000) 20 = 60
COST = D('210.80625')
DIRECT = D('150.80625')

TSHIRT = [Design(D('10'), D('10'), 1, 'صدر'), Design(D('28'), D('35'), 1, 'ضهر')]


def _p(**kw):
    return RollCostProfile(**{**FULL, **kw})


class MeterCostTests(SimpleTestCase):
    def test_empty_profile_gives_no_price_and_lists_every_missing_field(self):
        p = RollCostProfile(name='جديد', process='dtf')
        c = meter_cost(p)
        self.assertFalse(c.complete)
        self.assertIsNone(c.per_meter)
        self.assertTrue(all(ln.value is None for ln in c.lines))   # مفيش ولا بند اتحسب بصفر
        self.assertIn('سعر رول الفيلم/الورق', c.missing)
        self.assertIn('إعادة الطباعة (%)', c.missing)
        q = quote_job(p, meters=D('5'))
        self.assertFalse(q.complete)
        self.assertIsNone(q.price_total)
        self.assertIn('سعر بيعك للمتر', q.blocking)
        self.assertEqual(whatsapp_quote(p, q), '')

    def test_line_by_line_cost(self):
        c = meter_cost(_p())
        values = {ln.key: ln.value for ln in c.lines}
        self.assertEqual(values['film'], D('30'))
        self.assertEqual(values['film_waste'], D('1.5'))
        self.assertEqual(values['ink'], D('37.5'))
        self.assertEqual(values['white'], D('50'))
        self.assertEqual(values['powder'], D('24'))
        self.assertEqual(values['purge'], D('0.625'))
        self.assertEqual(values['machine'], D('10'))
        self.assertEqual(values['head'], D('20'))
        self.assertEqual(values['labor'], D('20'))
        self.assertTrue(c.complete)
        self.assertEqual((c.direct, c.fixed, c.per_meter), (DIRECT, D('60'), COST))
        self.assertEqual(margin_percent(c.per_meter, D('300')), D('29.7'))

    def test_missing_field_is_skipped_with_a_warning_not_zero(self):
        # قرار المالك: الرقم الناقص مايمنعش الحساب — بيتحسب من الموجود، والسطر الناقص ظاهر
        c = meter_cost(_p(monthly_rent=None))
        self.assertFalse(c.complete)
        self.assertEqual(c.missing, ['الإيجار في الشهر'])
        self.assertEqual(c.missing_lines, ['الإيجار'])
        self.assertIsNone(next(ln for ln in c.lines if ln.key == 'rent').value)
        self.assertEqual(c.per_meter, COST - 7)

    def test_zero_is_a_real_value(self):
        self.assertTrue(meter_cost(_p(film_waste_m_per_run=D('0'), reprint_percent=D('0'))).complete)

    def test_sublimation_has_no_white_or_powder(self):
        c = meter_cost(_p(process='sublimation', ink_white_ml_per_m=None, powder_g_per_m=None,
                          ink_white_price_per_liter=None, powder_price_per_kg=None, white_percent_default=None))
        self.assertTrue(c.complete)
        self.assertNotIn('white', [ln.key for ln in c.lines])


class SellPriceGuardTests(SimpleTestCase):
    def test_below_cost_needs_explicit_confirmation(self):
        with self.assertRaises(ValidationError) as ctx:
            check_sell_price(_p(sell_price_per_m=D('200')))
        self.assertIn('210.81', str(ctx.exception))
        check_sell_price(_p(sell_price_per_m=D('200'), below_cost_confirmed=True))

    def test_floor_blocks_a_job_price_under_it(self):
        p = _p(floor_price_per_m=D('250'))
        with self.assertRaises(ValidationError):
            quote_job(p, meters=D('2'), price_per_m=D('240'))
        self.assertEqual(quote_job(p, meters=D('2'), price_per_m=D('260')).price_total, D('520.00'))

    def test_job_price_under_cost_is_flagged(self):
        q = quote_job(_p(), meters=D('2'), price_per_m=D('210'))
        self.assertTrue(q.below_cost)
        self.assertLess(q.profit_total, 0)


class NestingTests(SimpleTestCase):
    def test_fifty_tshirts_chest_and_back(self):
        # العرض الصافي 58: الضهر 2 في الصف (25 صف × 35) والصدر 5 في الصف (10 صف × 10)
        layout = nest(TSHIRT, pieces=50, width_cm=D('58'), gap_cm=D('1'))
        self.assertEqual(layout.rows, 35)
        self.assertEqual(layout.length_cm, D('1009'))        # 875 + 100 + 34 فراغ
        self.assertEqual(layout.meters, D('10.09'))

    def test_rotation_when_it_saves_length(self):
        # 40×20 بالطول ياخد 1 في الصف؛ ملفوف (20×40) ياخد 2 ⇒ أقصر
        layout = nest([Design(D('40'), D('20'), 1, 'A')], pieces=10, width_cm=D('58'), gap_cm=D('0'))
        label, w, h, rot, per_row, count = layout.placements[0]
        self.assertFalse(rot)
        self.assertEqual(per_row, 1)
        # 30×50: واقف = 10 صف × 50 = 500 سم، ملفوف (50×30) = 10 صف × 30 = 300 ⇒ بيتلف
        layout = nest([Design(D('30'), D('50'), 1, 'B')], pieces=10, width_cm=D('58'), gap_cm=D('0'))
        self.assertEqual(layout.length_cm, D('300'))
        self.assertTrue(layout.placements[0][3])

    def test_small_designs_fill_the_gap_after_big_rows(self):
        # صف الضهر بيفضل فيه 20 سم ⇒ اللوجوهات الصغيرة بتتحط فيه من غير صفوف جديدة
        layout = nest([Design(D('38'), D('30'), 1, 'big'), Design(D('8'), D('8'), 2, 'small')],
                      pieces=10, width_cm=D('58'), gap_cm=D('1'))
        self.assertEqual(layout.rows, 10)

    def test_design_wider_than_the_roll(self):
        with self.assertRaises(ValidationError):
            nest([Design(D('70'), D('70'), 1, 'X')], pieces=1, width_cm=D('58'), gap_cm=D('1'))

    def test_thousands_of_pieces_stay_fast(self):
        layout = nest(TSHIRT, pieces=50000, width_cm=D('58'), gap_cm=D('1'))
        self.assertGreater(layout.meters, D('9000'))


class JobQuoteTests(SimpleTestCase):
    def test_shop_price_is_its_own_price_no_markup(self):
        q = quote_job(_p(), designs=TSHIRT, pieces=50)
        self.assertEqual(q.meters, D('10.09'))
        self.assertEqual(q.price_total, D('3027.00'))           # 300 × 10.09 بالظبط
        self.assertEqual(q.price_per_piece, D('60.54'))
        self.assertEqual(q.cost_total, (COST * D('10.09')).quantize(D('0.01')))
        self.assertEqual(q.pieces_per_meter, D('5.0'))

    def test_presses_are_pieces_times_print_places(self):
        # 50 تيشيرت بصدر وضهر = 100 كبسة، مش 50
        q = quote_job(_p(), designs=TSHIRT, pieces=50, pressing=True)
        self.assertEqual((q.locations, q.presses), (2, 100))
        self.assertEqual(q.price_total, D('4027.00'))           # 3027 + 10 × 100
        self.assertEqual(q.cost_total, (COST * D('10.09') + 400).quantize(D('0.01')))

    def test_missing_press_price_does_not_block_the_quote(self):
        q = quote_job(_p(press_price_per_press=None), designs=TSHIRT, pieces=50, pressing=True)
        self.assertTrue(q.complete)
        self.assertTrue(q.press_excluded)
        self.assertEqual(q.price_total, D('3027.00'))
        self.assertIn('سعر الكبسة', q.missing)
        self.assertNotIn('شامل الكبس', whatsapp_quote(_p(press_price_per_press=None), q))

    def test_min_billable_length(self):
        q = quote_job(_p(min_billable_m=D('0.5')), meters=D('0.2'))
        self.assertTrue(q.min_applied)
        self.assertEqual(q.price_total, D('150.00'))

    def test_whatsapp_quote_has_no_cost(self):
        p = _p()
        q = quote_job(p, designs=TSHIRT, pieces=50, pressing=True)
        text = whatsapp_quote(p, q, customer_name='أحمد', lead_time='يومين')
        self.assertIn('4027.00', text)
        self.assertIn('شامل الكبس', text)
        self.assertIn('60', text)                     # عرض الرول
        for word in ('تكلفة', 'هيد', 'هدر', 'ربح', '221'):
            self.assertNotIn(word, text)


class PlatformModeTests(SimpleTestCase):
    def test_customer_price_is_shop_price_times_1_2_rounded(self):
        self.assertEqual(platform_customer_price(D('300')), D('360'))
        self.assertEqual(platform_customer_price(D('299.6')), D('360'))     # 359.52 ⇒ 360
        self.assertEqual(platform_customer_price(D('162.5')), D('195'))

    @override_settings(MOUSSTEC_CUSTOMER_MARKUP='1.25')
    def test_markup_is_configurable(self):
        self.assertEqual(platform_customer_price(D('100')), D('125'))


@override_settings(ALLOWED_HOSTS=['*'])
class MeterCalculatorPageTests(ERPTenantTestCase):
    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.host = self.domain.domain
        self.boss = User.objects.create_superuser('meter_boss', 'm@x.com', 'x')
        self.c = Client()
        self.c.force_login(self.boss)
        self.url = reverse('printing:meter_calculator')

    def test_new_shop_sees_an_empty_calculator(self):
        r = self.c.get(self.url, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'مفيش أي أرقام جاهزة من عندنا')
        self.assertContains(r, reverse('admin:printing_rollcostprofile_add'))

    def test_profile_without_inputs_refuses_to_price(self):
        p = RollCostProfile.objects.create(name='DTF جديد', process='dtf')
        r = self.c.post(self.url, {'profile': p.pk, 'mode': 'meters', 'meters': '5'}, HTTP_HOST=self.host)
        self.assertContains(r, 'مش هيطلع سعر غير بمدخلاتك')
        self.assertNotContains(r, 'mcWa')

    def test_fifty_tshirts_end_to_end(self):
        p = RollCostProfile.objects.create(**FULL)
        r = self.c.post(self.url, {'profile': p.pk, 'mode': 'pieces', 'pieces': '50', 'pressing': '1',
                                   'd0_label': 'صدر', 'd0_w': '10', 'd0_h': '10', 'd0_n': '1',
                                   'd1_label': 'ضهر', 'd1_w': '28', 'd1_h': '35', 'd1_n': '1',
                                   'customer': 'أحمد'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['q'].price_total, D('4027.00'))
        self.assertContains(r, 'mcWa')
        self.assertNotIn('تكلفة', r.context['wa_text'])

    def test_below_cost_job_needs_confirmation_before_the_quote(self):
        p = RollCostProfile.objects.create(**FULL)
        data = {'profile': p.pk, 'mode': 'meters', 'meters': '3', 'price_per_m': '200'}
        r = self.c.post(self.url, data, HTTP_HOST=self.host)
        self.assertContains(r, 'confirm_below')
        self.assertEqual(r.context['wa_text'], '')
        r = self.c.post(self.url, {**data, 'confirm_below': '1'}, HTTP_HOST=self.host)
        self.assertTrue(r.context['wa_text'])

    def test_bad_input_shows_a_clear_error(self):
        p = RollCostProfile.objects.create(**FULL)
        r = self.c.post(self.url, {'profile': p.pk, 'mode': 'pieces', 'pieces': '50', 'd0_w': 'abc', 'd0_h': '10'},
                        HTTP_HOST=self.host)
        self.assertContains(r, 'لازم يبقى رقم')

    def test_staff_without_permission_is_refused(self):
        clerk = User.objects.create_user('meter_clerk', 'c@x.com', 'x', is_staff=True)
        c = Client()
        c.force_login(clerk)
        self.assertEqual(c.get(self.url, HTTP_HOST=self.host).status_code, 403)

    def test_admin_refuses_a_sell_price_under_cost_without_confirmation(self):
        p = RollCostProfile.objects.create(**FULL)
        url = reverse('admin:printing_rollcostprofile_change', args=[p.pk])
        data = {k: ('' if v is None else str(v)) for k, v in FULL.items()}
        data.update({'sell_price_per_m': '200', 'is_active': 'on', 'tiers-TOTAL_FORMS': '0', 'tiers-INITIAL_FORMS': '0',
                     'tiers-MIN_NUM_FORMS': '0', 'tiers-MAX_NUM_FORMS': '1000'})
        r = self.c.post(url, data, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '210.81')
        p.refresh_from_db()
        self.assertEqual(p.sell_price_per_m, D('300'))
        data['below_cost_confirmed'] = 'on'
        r = self.c.post(url, data, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        self.assertIn(self.url, r['Location'])
        p.refresh_from_db()
        self.assertEqual(p.sell_price_per_m, D('200'))



# ═════════════════════════════════════════════════════════════════════
# المرحلة ٢: شرايح الكمية، سجل أسعار العميل، إعدادات الطباعة، مقارنة الخطوط
# ═════════════════════════════════════════════════════════════════════
TIERS = [(D('1'), D('300')), (D('20'), D('260')), (D('50'), D('240'))]


class TierTests(SimpleTestCase):
    def test_price_follows_the_meters(self):
        p = _p()
        self.assertEqual(quote_job(p, meters=D('5'), tiers=TIERS).price_per_m, D('300'))
        q = quote_job(p, meters=D('25'), tiers=TIERS)
        self.assertEqual((q.price_per_m, q.price_source, q.tier_min), (D('260'), 'tier', D('20')))
        self.assertEqual(quote_job(p, meters=D('80'), tiers=TIERS).price_total, D('19200.00'))

    def test_below_first_tier_uses_the_base_price(self):
        q = quote_job(_p(), meters=D('3'), tiers=[(D('10'), D('280'))])
        self.assertEqual((q.price_per_m, q.price_source), (D('300'), 'profile'))

    def test_tiers_alone_are_enough_without_a_base_price(self):
        q = quote_job(_p(sell_price_per_m=None), meters=D('3'), tiers=[(D('1'), D('290'))])
        self.assertTrue(q.complete)
        self.assertIn('سعر بيعك للمتر', quote_job(_p(sell_price_per_m=None), meters=D('3'), tiers=[]).blocking)

    def test_job_price_overrides_the_tier(self):
        q = quote_job(_p(), meters=D('25'), tiers=TIERS, price_per_m=D('280'))
        self.assertEqual((q.price_per_m, q.price_source), (D('280'), 'job'))

    def test_tier_guards(self):
        self.assertEqual(check_tier_prices(_p(), TIERS), [])
        self.assertTrue(check_tier_prices(_p(), [(D('100'), D('200'))]))           # تحت التكلفة 210.81
        self.assertEqual(check_tier_prices(_p(below_cost_confirmed=True), [(D('100'), D('200'))]), [])
        self.assertTrue(check_tier_prices(_p(floor_price_per_m=D('250')), TIERS))   # 240 تحت الحد


class CompareLinesTests(SimpleTestCase):
    def test_cheapest_complete_line_first_and_incomplete_lines_hidden(self):
        a = _p(name='DTF 60 — ماكينة 1')
        b = _p(name='DTF 60 — ماكينة 2', sell_price_per_m=D('280'))
        c = _p(name='DTF 30', roll_width_cm=D('30'))           # الضهر 28 يدخل على 28 صافي بالظبط
        empty = RollCostProfile(name='فاضي', process='dtf')
        rows = compare_lines([a, b, c, empty], designs=TSHIRT, pieces=50)
        self.assertEqual([p.name for p, _q in rows][0], 'DTF 60 — ماكينة 2')
        self.assertNotIn('فاضي', [p.name for p, _q in rows])
        narrow = _p(name='ضيق', roll_width_cm=D('20'))         # الضهر مايدخلش ⇒ مابيظهرش
        self.assertNotIn('ضيق', [p.name for p, _q in compare_lines([a, narrow], designs=TSHIRT, pieces=50)])


@override_settings(ALLOWED_HOSTS=['*'])
class Phase2PageTests(ERPTenantTestCase):
    def setUp(self):
        ERPTenantTestCase.setUp(self)
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        cache.clear()
        self.host = self.domain.domain
        self.boss = User.objects.create_superuser('meter_boss2', 'm2@x.com', 'x')
        self.c = Client()
        self.c.force_login(self.boss)
        self.url = reverse('printing:meter_calculator')
        self.p = RollCostProfile.objects.create(**FULL)
        for m, pr in TIERS:
            RollPriceTier.objects.create(profile=self.p, min_meters=m, price_per_m=pr)
        self.ahmed = PrintCustomer.objects.create(name='أحمد للملابس', phone='01011112222')
        self.job = {'profile': self.p.pk, 'mode': 'pieces', 'pieces': '50', 'pressing': '1', 'customer': 'أحمد للملابس',
                    'd0_label': 'صدر', 'd0_w': '10', 'd0_h': '10', 'd0_n': '1',
                    'd1_label': 'ضهر', 'd1_w': '28', 'd1_h': '35', 'd1_n': '1',
                    'film_type': 'Hot peel', 'white_percent': '80', 'press_temp_c': '160', 'press_seconds': '15',
                    'file_link': 'https://drive.example.com/f/1'}

    def test_save_quote_with_print_settings_then_reorder(self):
        r = self.c.post(self.url, {**self.job, 'save': '1'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        saved = RollQuote.objects.get()
        self.assertEqual(saved.customer, self.ahmed)
        self.assertEqual((saved.meters, saved.price_per_m), (D('10.09'), D('300')))
        self.assertEqual((saved.film_type, saved.white_percent, saved.press_temp_c), ('Hot peel', D('80'), 160))
        self.assertEqual(saved.designs[1]['w'], '28')
        r = self.c.get(f'{self.url}?from={saved.pk}', HTTP_HOST=self.host)
        self.assertContains(r, 'value="Hot peel"')
        self.assertContains(r, 'value="28"')
        self.assertContains(r, 'نفس شغل يوم')

    def test_tier_applies_and_shows(self):
        r = self.c.post(self.url, {'profile': self.p.pk, 'mode': 'meters', 'meters': '25'}, HTTP_HOST=self.host)
        self.assertEqual(r.context['q'].price_per_m, D('260'))
        self.assertContains(r, 'شريحة 20')

    def test_warns_when_price_is_lower_than_last_time(self):
        RollQuote.objects.create(profile=self.p, customer=self.ahmed, customer_name=self.ahmed.name, mode='meters',
                                 meters=D('5'), price_per_m=D('320'), price_total=D('1600'))
        r = self.c.post(self.url, {'profile': self.p.pk, 'mode': 'meters', 'meters': '5', 'customer': 'أحمد للملابس'},
                        HTTP_HOST=self.host)
        self.assertTrue(r.context['lower_than_last'])
        self.assertContains(r, 'أقل من آخر سعر اتباع بيه')
        self.assertContains(r, 'عروض أسعار العميل ده')

    def test_below_cost_quote_is_not_saved_without_confirmation(self):
        r = self.c.post(self.url, {'profile': self.p.pk, 'mode': 'meters', 'meters': '3', 'price_per_m': '200',
                                   'save': '1'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(RollQuote.objects.exists())
        r = self.c.post(self.url, {'profile': self.p.pk, 'mode': 'meters', 'meters': '3', 'price_per_m': '200',
                                   'save': '1', 'confirm_below': '1'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)

    def test_bad_file_link_is_refused(self):
        r = self.c.post(self.url, {**self.job, 'file_link': 'javascript:alert(1)', 'save': '1'}, HTTP_HOST=self.host)
        self.assertContains(r, 'رابط الملف لازم يبدأ')
        self.assertFalse(RollQuote.objects.exists())

    def test_other_lines_are_compared(self):
        RollCostProfile.objects.create(**{**FULL, 'name': 'DTF 60 — ماكينة 2', 'sell_price_per_m': D('280')})
        r = self.c.post(self.url, self.job, HTTP_HOST=self.host)
        names = [p.name for p, _q in r.context['alternatives']]
        self.assertEqual(names[0], 'DTF 60 — ماكينة 2')
        self.assertContains(r, 'نفس الشغلانة على باقي الخطوط')

    def test_admin_refuses_a_tier_under_cost(self):
        url = reverse('admin:printing_rollcostprofile_change', args=[self.p.pk])
        data = {k: ('' if v is None else str(v)) for k, v in FULL.items()}
        data.update({'is_active': 'on', 'tiers-TOTAL_FORMS': '1', 'tiers-INITIAL_FORMS': '0',
                     'tiers-MIN_NUM_FORMS': '0', 'tiers-MAX_NUM_FORMS': '1000',
                     'tiers-0-min_meters': '100', 'tiers-0-price_per_m': '150'})
        r = self.c.post(url, data, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'شريحة 100 متر')
        self.assertFalse(RollPriceTier.objects.filter(min_meters=D('100')).exists())


# ═════════════════════════════════════════════════════════════════════
# دفعة إصلاحات سعيد (١٩ ديسمبر): حساب بالناقص، الهالك ٣ سطور، إهلاك الماكينة، الهيد بالشهور، الأبيض للشغلانة
# ═════════════════════════════════════════════════════════════════════
class CostModelV2Tests(SimpleTestCase):
    def test_partial_inputs_still_give_a_price(self):
        # مطبعة كتبت الفيلم والإيجار وسعر بيعها بس ⇒ سعر بيطلع، والتكلفة ناقصة ظاهرة
        p = RollCostProfile(name='ناقص', process='dtf', roll_width_cm=D('60'), side_margin_cm=D('1'), gap_cm=D('1'),
                            film_roll_price=D('2000'), film_roll_length_m=D('95'), monthly_rent=D('4000'),
                            monthly_meters=D('100'), sell_price_per_m=D('250'))
        q = quote_job(p, designs=TSHIRT, pieces=50)
        self.assertTrue(q.complete)
        self.assertEqual(q.price_total, D('2522.50'))       # 250 × 10.09
        self.assertFalse(q.cost_complete)
        self.assertEqual(q.cost.per_meter.quantize(D('0.01')), D('61.05'))   # 21.05 + 40
        self.assertTrue(any(m.startswith('الحبر الملون') for m in q.cost.missing_lines))

    def test_machine_depreciation_by_years_or_meters(self):
        years = meter_cost(_p(machine_price=D('600000'), machine_life_years=D('5'), monthly_meters=D('50')))
        self.assertEqual(next(ln for ln in years.lines if ln.key == 'machine').value, D('200'))   # 10000 ÷ 50
        meters = meter_cost(_p(machine_life_m=D('30000')))
        self.assertEqual(next(ln for ln in meters.lines if ln.key == 'machine').value, D('20'))   # الأمتار أولى
        none = meter_cost(_p(machine_life_years=None))
        self.assertTrue(any(m.startswith('إهلاك الماكينة') for m in none.missing_lines))

    def test_head_life_in_months(self):
        c = meter_cost(_p(head_life_m=None, head_life_months=D('6')))
        self.assertEqual(next(ln for ln in c.lines if ln.key == 'head').value, D('10'))   # 60000 ÷ 6 ÷ 1000

    def test_film_waste_is_counted_once(self):
        # رول صافي (95 متر بعد الهالك) والمطبعة سايبة هالك الفيلم صفر ⇒ مفيش هالك تاني فوقه
        c = meter_cost(_p(film_roll_price=D('2000'), film_roll_length_m=D('95'), film_waste_m_per_run=D('0')))
        values = {ln.key: ln.value for ln in c.lines}
        self.assertEqual(values['film_waste'], D('0'))
        self.assertEqual(values['film'].quantize(D('0.01')), D('21.05'))

    def test_white_follows_the_job(self):
        dark = meter_cost(_p(), white_percent=D('90'))
        light = meter_cost(_p(), white_percent=D('50'))
        w = lambda c: next(ln for ln in c.lines if ln.key == 'white').value
        self.assertEqual((w(dark), w(light)), (D('45'), D('25')))
        self.assertIn('نسبة الأبيض المعتادة (%)', meter_cost(_p(white_percent_default=None)).missing)

    def test_reprint_is_on_direct_cost_only(self):
        c = meter_cost(_p())
        self.assertEqual(next(ln for ln in c.lines if ln.key == 'reprint').value, D('143.625') * D('0.05'))


# ═════════════════════════════════════════════════════════════════════
# الدفعة ٣ (P0-3): عرض المتر ⇒ عرض سعر رسمي ⇒ أوردر، بنفس الأرقام والمواصفات
# ═════════════════════════════════════════════════════════════════════
@override_settings(ALLOWED_HOSTS=["*"])
class QuoteToOrderTests(ERPTenantTestCase):
    setUp = Phase2PageTests.setUp

    def _save(self, **extra):
        r = self.c.post(self.url, {**self.job, 'save': '1', **extra}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        return RollQuote.objects.latest('pk')

    def test_saved_quote_keeps_presses_and_press_price(self):
        saved = self._save()
        self.assertEqual((saved.presses, saved.press_price_per_press, saved.below_cost), (100, D('10'), False))
        self.assertEqual(saved.price_total, D('4027'))

    def test_to_quote_carries_exact_numbers_and_specs(self):
        from printing.models import PriceQuotation
        saved = self._save()
        r = self.c.post(self.url, {'act': 'to_quote', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        pq = PriceQuotation.objects.get()
        self.assertIn(f'/{pq.pk}/', r['Location'])
        self.assertEqual(pq.customer, self.ahmed)
        self.assertEqual(pq.subtotal, saved.price_total)
        lines = list(pq.lines.order_by('sort_order').values_list('quantity', 'unit_price'))
        self.assertEqual(lines, [(D('10.09'), D('300')), (D('100'), D('10'))])
        for bit in ('Hot peel', '80%', '160°', 'https://drive.example.com/f/1', '28×35', 'الكبسات: 100'):
            self.assertIn(bit, pq.notes)
        # مرة واحدة بس: الضغطة التانية بترجع لنفس العرض
        self.c.post(self.url, {'act': 'to_quote', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(PriceQuotation.objects.count(), 1)

    def test_to_order_makes_a_confirmed_order_with_the_specs(self):
        from printing.models import PrintOrder
        saved = self._save()
        r = self.c.post(self.url, {'act': 'to_order', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        order = PrintOrder.objects.get()
        self.assertIn(f'/{order.pk}/', r['Location'])
        self.assertEqual(order.customer, self.ahmed)
        self.assertIn('Hot peel', order.notes)
        self.assertEqual(sum(j.total_price for j in order.jobs.all()), D('4027'))
        saved.refresh_from_db()
        self.assertEqual(saved.price_quotation.converted_order, order)
        # الضغطة التانية مابتعملش أوردر تاني
        self.c.post(self.url, {'act': 'to_order', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(PrintOrder.objects.count(), 1)

    def test_below_cost_needs_confirmation_at_order_too(self):
        from printing.models import PrintOrder
        r = self.c.post(self.url, {'profile': self.p.pk, 'mode': 'meters', 'meters': '3', 'price_per_m': '200',
                                   'customer': 'أحمد للملابس', 'save': '1', 'confirm_below': '1'},
                        HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        saved = RollQuote.objects.get()
        self.assertTrue(saved.below_cost)
        r = self.c.post(self.url, {'act': 'to_order', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'أقل من التكلفة')
        self.assertFalse(PrintOrder.objects.exists())
        r = self.c.post(self.url, {'act': 'to_order', 'quote_id': saved.pk, 'confirm_below': '1'},
                        HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(PrintOrder.objects.exists())

    def test_unregistered_customer_gets_registered_on_order(self):
        from printing.models import PrintOrder
        saved = self._save(customer='زبون جديد')
        self.assertIsNone(saved.customer)
        self.c.post(self.url, {'act': 'to_order', 'quote_id': saved.pk}, HTTP_HOST=self.host)
        self.assertEqual(PrintOrder.objects.get().customer.name, 'زبون جديد')

    def test_saved_banner_shows_the_buttons(self):
        saved = self._save()
        r = self.c.get(f'{self.url}?from={saved.pk}&saved=1', HTTP_HOST=self.host)
        self.assertContains(r, 'حوّل لعرض سعر')
        self.assertContains(r, 'حوّل لأوردر')


# ═════════════════════════════════════════════════════════════════════
# الدفعة ٤: نقطة التعادل (تقرير لوحده)
# ═════════════════════════════════════════════════════════════════════
class BreakEvenTests(SimpleTestCase):
    def test_full_profile(self):
        be = break_even(_p())
        # متغيّر: مباشرة 150.80625 − تنظيف 0.625 + هيد بالأمتار 20 = 170.18
        self.assertEqual(be.variable_per_m, D('170.18'))
        # ثابت: إيجار 7000 + كهربا 3000 + عمالة 20000 + تنظيف 625 + ماكينة (600000 ÷ 60) 10000
        self.assertEqual(be.fixed_monthly, D('40625'))
        self.assertEqual(be.contribution, D('129.82'))
        self.assertEqual(be.meters, D('313'))
        self.assertEqual(be.monthly_profit, D('89195'))
        self.assertTrue(be.complete)

    def test_machine_by_meters_is_variable(self):
        be = break_even(_p(machine_life_years=None, machine_life_m=D('60000')))
        self.assertEqual(be.variable_per_m, D('180.18'))
        self.assertEqual(be.fixed_monthly, D('30625'))

    def test_head_by_months_is_fixed(self):
        be = break_even(_p(head_life_m=None, head_life_months=D('12')))
        self.assertEqual(be.fixed_monthly, D('45625'))

    def test_missing_rent_still_computes_with_warning(self):
        be = break_even(_p(monthly_rent=None))
        self.assertEqual(be.fixed_monthly, D('33625'))
        self.assertIsNotNone(be.meters)
        self.assertFalse(be.complete)
        self.assertEqual(len(be.missing), 1)

    def test_no_price_means_no_answer(self):
        be = break_even(_p(sell_price_per_m=None))
        self.assertIsNone(be.meters)
        self.assertTrue(be.missing)

    def test_price_under_variable_is_impossible(self):
        be = break_even(_p(), D('150'))
        self.assertTrue(be.impossible)
        self.assertIsNone(be.meters)


@override_settings(ALLOWED_HOSTS=["*"])
class BreakEvenPageTests(ERPTenantTestCase):
    setUp = Phase2PageTests.setUp

    def test_page_shows_each_line(self):
        r = self.c.get(reverse('printing:break_even_report'), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'DTF 60')
        self.assertContains(r, '313 m')
        r = self.c.get(reverse('printing:break_even_report') + '?price=١٥٠', HTTP_HOST=self.host)
        self.assertContains(r, 'مابيغطيش حتى الخامات')

    def test_needs_permission(self):
        u = User.objects.create_user('be_nobody', 'n@x.com', 'x', is_staff=True)
        c = Client()
        c.force_login(u)
        r = c.get(reverse('printing:break_even_report'), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 403)


# أجر التصميم للشغلانة (رسالة Instinct ٤٦): تكلفة مرة واحدة على الشغلانة، مش على المتر ولا القطعة
class DesignFeeTests(SimpleTestCase):
    def test_fee_counts_once_per_job(self):
        p = _p(design_fee_per_job=D('30'))
        q1 = quote_job(p, meters=D('1'), design=True)
        q10 = quote_job(p, meters=D('10'), design=True)
        self.assertEqual(q1.cost_total, (COST * 1 + 30).quantize(D('0.01')))
        self.assertEqual(q10.cost_total, (COST * 10 + 30).quantize(D('0.01')))
        self.assertEqual(q10.price_total, D('3000'))   # السعر سعر المطبعة زي ما هو

    def test_no_design_no_fee(self):
        q = quote_job(_p(design_fee_per_job=D('30')), meters=D('10'))
        self.assertIsNone(q.design_fee)
        self.assertEqual(q.cost_total, (COST * 10).quantize(D('0.01')))

    def test_missing_fee_is_flagged_not_blocking(self):
        q = quote_job(_p(), meters=D('10'), design=True)
        self.assertTrue(q.complete)
        self.assertIn('أجر التصميم للشغلانة', q.missing)


# الدفعة ٥ (P2): عنوان قايمة الأسعار، وشعار Django في لوحة الإنتاج
@override_settings(ALLOWED_HOSTS=["*"])
class PolishTests(ERPTenantTestCase):
    setUp = Phase2PageTests.setUp

    def test_production_board_has_no_django_branding(self):
        r = self.c.get(reverse('printing:production_board'), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'جانغو')
        self.assertNotContains(r, 'Django site admin')
        self.assertContains(r, 'Mouss Tec')

    def test_price_list_title_is_not_the_django_placeholder(self):
        r = self.c.get(reverse('admin:printing_printpricerule_changelist'), HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'اختر سعر منتج لتغييره')
        self.assertContains(r, 'قايمة الأسعار')


# ملاحظات Instinct بعد الاختبار البصري (رسالة ٤٩)
class InstinctReviewTests(SimpleTestCase):
    def test_empty_press_price_does_not_fake_a_loss(self):
        q = quote_job(_p(press_price_per_press=None), designs=TSHIRT, pieces=50, pressing=True)
        self.assertTrue(q.press_excluded)
        no_press = quote_job(_p(press_price_per_press=None), designs=TSHIRT, pieces=50)
        self.assertEqual(q.cost_total, no_press.cost_total)   # تكلفة الكبس برا زي سعره

    def test_missing_line_names_the_exact_field(self):
        c = meter_cost(_p(run_length_m=None))
        self.assertIn('هالك الفيلم (ناقص: متوسط طول التشغيلة', ' '.join(c.missing_lines))


@override_settings(ALLOWED_HOSTS=["*"])
class InstinctReviewPageTests(ERPTenantTestCase):
    setUp = Phase2PageTests.setUp

    def test_profit_is_marked_provisional_when_cost_is_incomplete(self):
        RollCostProfile.objects.filter(pk=self.p.pk).update(monthly_labor=None)
        r = self.c.post(self.url, self.job, HTTP_HOST=self.host)
        self.assertContains(r, 'مبدئي: الحقيقي أقل')
        RollCostProfile.objects.filter(pk=self.p.pk).update(monthly_labor=D('20000'))
        r = self.c.post(self.url, self.job, HTTP_HOST=self.host)
        self.assertNotContains(r, 'مبدئي: الحقيقي أقل')

    def test_white_share_label_is_translated(self):
        from django.utils import translation
        self.c.cookies['django_language'] = 'en'
        with translation.override('ar'):   # الطلب بيفعّل الإنجليزي؛ مايسيبوش مفعّل لباقي الاختبارات
            r = self.c.post(self.url, self.job, HTTP_HOST=self.host, HTTP_ACCEPT_LANGUAGE='en')
        self.assertContains(r, 'White share in this job')
        self.assertContains(r, 'Save and turn into a quotation')
        self.assertContains(r, 'Save and turn into an order')

    def test_save_and_turn_into_order_in_one_step(self):
        from printing.models import PrintOrder
        r = self.c.post(self.url, {**self.job, 'save': 'order'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        order = PrintOrder.objects.get()
        self.assertIn(f'/{order.pk}/', r['Location'])
        self.assertEqual(RollQuote.objects.get().print_job.order, order)

    def test_save_and_turn_into_quotation_in_one_step(self):
        from printing.models import PriceQuotation
        r = self.c.post(self.url, {**self.job, 'save': 'quote'}, HTTP_HOST=self.host)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PriceQuotation.objects.get().subtotal, D('4027'))


# لينكات الحاسبة ونقطة التعادل من صفحة إعدادات الخط والقايمة (طلب Instinct)
@override_settings(ALLOWED_HOSTS=["*"])
class MeterNavTests(ERPTenantTestCase):
    setUp = Phase2PageTests.setUp

    def test_profile_pages_link_to_calculator_and_break_even(self):
        for url in (reverse('admin:printing_rollcostprofile_changelist'),
                    reverse('admin:printing_rollcostprofile_change', args=[self.p.pk])):
            r = self.c.get(url, HTTP_HOST=self.host)
            self.assertContains(r, reverse('printing:meter_calculator'))
            self.assertContains(r, reverse('printing:break_even_report'))

    def test_menu_has_the_links(self):
        from django.conf import settings
        urls = [link['url'] for link in settings.JAZZMIN_SETTINGS['custom_links']['printing']]
        self.assertIn('/printing/pricing/meter/', urls)
        self.assertIn('/printing/pricing/break-even/', urls)
