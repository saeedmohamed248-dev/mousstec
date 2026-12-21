"""🤍 طبقة الأبيض (أندر بيس) على مهمة الطباعة: بتزوّد تكلفة حبر الأبيض بس لما تكون شغالة،
والحبر بيتحسب من مساحة المهمة × استهلاك الماكينة — مش من رقم ثابت.

قاعدة المالك اللي الاختبارات دي بتحرسها: أي مهمة مش عليها «طبقة أبيض» — أو ماكينة مش
مسجّلة تكلفة أبيض — لازم تتسعّر وتتكلف زي ما كانت بالظبط قبل الميزة.
"""
from decimal import Decimal

from django.db import connection
from django.test import override_settings

from inventory.tests.base import ERPTenantTestCase
from printing.models import MachineProfile, PrintCustomer, PrintJob, PrintOrder

D = Decimal


@override_settings(ALLOWED_HOSTS=['*'])
class WhiteInkLayerTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        self.customer = PrintCustomer.objects.create(name='مطبعة الندى', phone='01011112222')
        # ماكينة مسجّلة أحبار CMYK + أبيض: 8 مل/م² عند التغطية الكاملة، والمل بـ 0.50 ج.م
        self.machine = MachineProfile.objects.create(
            name='Konica C3070', ink_black_cost_per_ml=D('2'),
            ink_white_cost_per_ml=D('0.50'), ink_white_ml_per_m2=D('8'))

    def _job(self, **kw):
        order = kw.pop('order', None) or PrintOrder.objects.create(customer=self.customer, status='confirmed')
        kw.setdefault('description', 'كروت بزنس')
        kw.setdefault('quantity', 1)
        kw.setdefault('unit_price', D('100'))
        kw.setdefault('machine', self.machine)
        return PrintJob.objects.create(order=order, **kw)

    # ── 1. من غير الطبقة: نفس الأرقام بالظبط ──────────────────────────────
    def test_white_off_changes_nothing(self):
        job = self._job(quantity=10, copies=2, unit_price=D('25'), ink_black_ml=D('10'),
                        custom_width_cm=D('30'), custom_height_cm=D('40'))
        self.assertFalse(job.needs_white_layer)
        self.assertEqual(job.ink_white_ml, D('0'))
        self.assertEqual(job.white_ink_cost, D('0'))
        self.assertEqual(job.ink_cost, D('20'))                     # الأسود بس: 10 × 2
        self.assertEqual(job.total_price, D('500'))                 # 25 × 10 × 2 — زي ما هو
        self.assertEqual(job.calculated_cost, job.machine_cost + D('20') + job.material_cost)

    def test_white_off_matches_a_machine_without_any_white_setting(self):
        plain = MachineProfile.objects.create(name='HP قديمة', ink_black_cost_per_ml=D('2'))
        with_white = self._job(quantity=5, unit_price=D('10'), ink_black_ml=D('3'), order=None)
        without = self._job(quantity=5, unit_price=D('10'), ink_black_ml=D('3'), machine=plain)
        self.assertEqual(with_white.ink_cost, without.ink_cost)
        self.assertEqual(with_white.total_price, without.total_price)
        self.assertEqual(with_white.order.total_cost, without.order.total_cost)

    # ── 2. الطبقة شغالة: الحبر بيتحسب من مساحة المهمة ────────────────────
    def test_white_on_adds_cost_from_job_dimensions(self):
        job = self._job(needs_white_layer=True, custom_width_cm=D('30'), custom_height_cm=D('40'),
                        quantity=10, copies=1, unit_price=D('25'), ink_black_ml=D('10'))
        # المساحة = 0.30 × 0.40 × 10 = 1.2 م² ⇒ 1.2 × 8 = 9.6 مل ⇒ 9.6 × 0.50 = 4.80 ج.م
        self.assertEqual(job.print_area_m2, D('1.2000'))
        self.assertEqual(job.ink_white_ml, D('9.60'))
        self.assertEqual(job.white_ink_cost, D('4.80'))
        self.assertEqual(job.ink_cost, D('24.80'))                  # 20 أسود + 4.80 أبيض
        self.assertEqual(job.order.total_cost, job.full_cost)

    def test_white_on_uses_paper_size_when_no_custom_dimensions(self):
        job = self._job(needs_white_layer=True, paper_size='a4', quantity=100, copies=1)
        # A4 = 0.0624 م² × 100 = 6.24 م² ⇒ × 8 = 49.92 مل ⇒ × 0.50 = 24.96 ج.م
        self.assertEqual(job.print_area_m2, D('6.2400'))
        self.assertEqual(job.ink_white_ml, D('49.92'))
        self.assertEqual(job.white_ink_cost, D('24.96'))

    def test_white_on_copies_multiply_the_area(self):
        one = self._job(needs_white_layer=True, paper_size='a4', quantity=10, copies=1)
        three = self._job(needs_white_layer=True, paper_size='a4', quantity=10, copies=3)
        # A4 = 0.0624 م² × 10 × 3 = 1.872 م² ⇒ × 8 = 14.976 ⇒ 14.98 مل
        self.assertEqual(one.ink_white_ml, D('4.99'))
        self.assertEqual(three.ink_white_ml, D('14.98'))

    # ── 3. الطبقة شغالة بس الماكينة مش مسجّلة أبيض ⇒ مفيش تغيير ──────────
    def test_white_on_without_machine_white_cost_changes_nothing(self):
        machine = MachineProfile.objects.create(name='Konica من غير أبيض', ink_black_cost_per_ml=D('2'),
                                                ink_white_ml_per_m2=D('8'))
        job = self._job(machine=machine, needs_white_layer=True, paper_size='a4', quantity=100,
                        ink_black_ml=D('10'))
        self.assertEqual(job.ink_white_ml, D('49.92'))              # الكمية اتحسبت
        self.assertEqual(job.white_ink_cost, D('0'))                # بس مفيش تكلفة مسجّلة
        self.assertEqual(job.ink_cost, D('20'))                     # نفس تكلفة الأسود لوحده
        self.assertEqual(job.total_price, D('10000'))               # 100 × 100 — زي ما هو

    def test_white_on_without_consumption_rate_changes_nothing(self):
        machine = MachineProfile.objects.create(name='Konica من غير استهلاك', ink_black_cost_per_ml=D('2'),
                                                ink_white_cost_per_ml=D('0.50'))
        job = self._job(machine=machine, needs_white_layer=True, paper_size='a4', quantity=100,
                        ink_black_ml=D('10'))
        self.assertEqual(job.ink_white_ml, D('0'))
        self.assertEqual(job.white_ink_cost, D('0'))
        self.assertEqual(job.ink_cost, D('20'))

    def test_white_on_without_a_known_size_changes_nothing(self):
        job = self._job(needs_white_layer=True, paper_size='roll_60', quantity=50)
        self.assertIsNone(job.print_area_m2)
        self.assertEqual(job.ink_white_ml, D('0'))
        self.assertEqual(job.white_ink_cost, D('0'))

    def test_white_on_without_a_machine_changes_nothing(self):
        job = self._job(machine=None, needs_white_layer=True, paper_size='a4', quantity=50)
        self.assertEqual(job.ink_white_ml, D('0'))
        self.assertEqual(job.ink_cost, D('0'))

    # ── 4. السعر: مابيتغيّرش غير لما المطبعة تكتب سعر بيع مل الأبيض ──────
    def test_price_is_unchanged_without_a_sell_rate(self):
        off = self._job(paper_size='a4', quantity=100, unit_price=D('3'))
        on = self._job(needs_white_layer=True, paper_size='a4', quantity=100, unit_price=D('3'))
        self.assertIsNone(self.machine.white_ink_sell_per_ml)
        self.assertEqual(on.white_ink_charge, D('0'))
        self.assertEqual(on.total_price, off.total_price)           # 300 في الحالتين
        self.assertGreater(on.calculated_cost, off.calculated_cost)  # والتكلفة أعلى
        self.assertLess(on.profit, off.profit)

    def test_sell_rate_moves_the_price_by_ml_times_rate(self):
        self.machine.white_ink_sell_per_ml = D('1.25')
        self.machine.save()
        job = self._job(needs_white_layer=True, paper_size='a4', quantity=10, unit_price=D('3'))
        # 0.0624 × 10 = 0.624 م² ⇒ × 8 = 4.99 مل ⇒ × 1.25 = 6.24 ج.م على السعر
        self.assertEqual(job.ink_white_ml, D('4.99'))
        self.assertEqual(job.white_ink_charge, D('6.24'))
        self.assertEqual(job.total_price, D('30') + D('6.24'))

    def test_sell_rate_with_the_toggle_off_changes_no_price(self):
        self.machine.white_ink_sell_per_ml = D('1.25')
        self.machine.save()
        job = self._job(paper_size='a4', quantity=10, unit_price=D('3'))
        self.assertEqual(job.white_ink_charge, D('0'))
        self.assertEqual(job.total_price, D('30'))

    def test_price_after_turning_the_toggle_off_goes_back(self):
        self.machine.white_ink_sell_per_ml = D('1.25')
        self.machine.save()
        job = self._job(needs_white_layer=True, paper_size='a4', quantity=10, unit_price=D('3'))
        self.assertEqual(job.total_price, D('36.24'))
        job.needs_white_layer = False
        job.save()
        job.refresh_from_db()
        self.assertEqual(job.white_ink_charge, D('0'))
        self.assertEqual(job.total_price, D('30'))

    # ── 5. الحبر اللي اتصرف من المخزن مايتحسبش مرتين ────────────────────
    def test_white_ink_drawn_from_stock_is_not_costed_twice(self):
        from printing.models import PrintJobMaterial, PrintMaterial
        job = self._job(needs_white_layer=True, paper_size='a4', quantity=10, ink_black_ml=D('10'))
        self.assertGreater(job.ink_cost, D('20'))
        white = PrintMaterial.objects.create(name='حبر أبيض', category='ink', unit='لتر',
                                             quantity=D('5'), cost_per_unit=D('300'))
        PrintJobMaterial.objects.create(job=job, material=white, quantity=D('0.1'))
        self.assertEqual(job.ink_cost, D('0'))

    # ── 6. الحفظ بيعيد حساب الأبيض لما المقاس أو الحبر يتغيّر ───────────
    def test_saving_recalculates_the_white_ink(self):
        job = self._job(needs_white_layer=True, paper_size='a4', quantity=10)
        first = job.ink_white_ml
        job.quantity = 20
        job.save()
        job.refresh_from_db()
        self.assertEqual(job.ink_white_ml, first * 2)
        job.needs_white_layer = False
        job.save()
        job.refresh_from_db()
        self.assertEqual(job.ink_white_ml, D('0'))
