"""🧪 وحدة تكلفة الحبر: المطبعة بتكتب السعر بالمل أو باللتر، والحساب بيرجع للمل.

الحارس هنا: أي ماكينة على «مل» (وكل الماكينات القديمة، لأن الوحدة الافتراضية مل) لازم
تطلع نفس تكلفة الحبر بالظبط زي قبل الوحدة — مفيش رقم قديم بيتغير معناه.
"""
from decimal import Decimal

from django.db import connection
from django.test import override_settings

from inventory.tests.base import ERPTenantTestCase
from printing.models import MachineProfile, PrintCustomer, PrintJob, PrintOrder

D = Decimal


@override_settings(ALLOWED_HOSTS=['*'])
class InkCostUnitTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        connection.set_tenant(self.tenant)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(industry='printing')
        self.customer = PrintCustomer.objects.create(name='مطبعة الوحدة', phone='01099998888')

    def _job(self, machine, **kw):
        order = PrintOrder.objects.create(customer=self.customer, status='confirmed')
        kw.setdefault('description', 'كروت بزنس')
        kw.setdefault('quantity', 1)
        kw.setdefault('unit_price', D('100'))
        return PrintJob.objects.create(order=order, machine=machine, **kw)

    # ── 1. الافتراضي «مل»: نفس الأرقام بالظبط ────────────────────────────
    def test_default_unit_is_ml(self):
        machine = MachineProfile.objects.create(name='Konica', ink_black_cost_per_ml=D('2'))
        self.assertEqual(machine.ink_black_unit, 'ml')
        self.assertEqual(machine.ink_white_unit, 'ml')
        self.assertEqual(machine.ink_price_per_ml('ink_black_cost_per_ml'), D('2'))

    def test_millilitre_prices_cost_exactly_as_before(self):
        machine = MachineProfile.objects.create(name='Konica', ink_black_cost_per_ml=D('2'))
        job = self._job(machine, ink_black_ml=D('10'))
        self.assertEqual(job.ink_cost, D('20'))                     # 10 مل × 2 — زي قبل الوحدة

    def test_old_rows_without_a_unit_keep_their_meaning(self):
        # صف قديم: الوحدة مابتتكتبش وقت الإنشاء ⇒ «مل» بالافتراضي
        machine = MachineProfile.objects.create(name='قديمة', ink_cyan_cost_per_ml=D('1.5'),
                                                ink_magenta_cost_per_ml=D('1.5'),
                                                ink_yellow_cost_per_ml=D('1.5'),
                                                ink_black_cost_per_ml=D('2'))
        job = self._job(machine, ink_cyan_ml=D('4'), ink_black_ml=D('5'))
        self.assertEqual(job.ink_cost, D('6') + D('10'))

    # ── 2. «لتر»: الرقم بيتخزن زي ما هو وبيتحوّل وقت الحساب ─────────────
    def test_litre_price_is_divided_by_a_thousand(self):
        machine = MachineProfile.objects.create(name='Konica لتر', ink_black_cost_per_ml=D('1150'),
                                                ink_black_unit='l')
        self.assertEqual(machine.ink_price_per_ml('ink_black_cost_per_ml'), D('1.15'))
        job = self._job(machine, ink_black_ml=D('10'))
        self.assertEqual(job.ink_cost, D('11.50'))                  # 10 مل × 1.15

    def test_litre_and_equivalent_millilitre_prices_give_the_same_cost(self):
        per_ml = MachineProfile.objects.create(name='بالمل', ink_black_cost_per_ml=D('2'))
        per_litre = MachineProfile.objects.create(name='باللتر', ink_black_cost_per_ml=D('2000'),
                                                  ink_black_unit='l')
        self.assertEqual(self._job(per_ml, ink_black_ml=D('7')).ink_cost,
                         self._job(per_litre, ink_black_ml=D('7')).ink_cost)

    def test_the_stored_number_is_the_one_the_shop_typed(self):
        machine = MachineProfile.objects.create(name='مخزّن باللتر', ink_cyan_cost_per_ml=D('1150'),
                                                ink_cyan_unit='l')
        machine.refresh_from_db()
        self.assertEqual(machine.ink_cyan_cost_per_ml, D('1150'))   # زي ما اتكتب، مش 1.15
        self.assertEqual(machine.ink_cyan_unit, 'l')

    # ── 3. الأبيض: التكلفة بالوحدة، وسعر البيع دايمًا بالمل ─────────────
    def test_white_cost_in_litres(self):
        machine = MachineProfile.objects.create(name='Konica أبيض لتر', ink_white_cost_per_ml=D('1150'),
                                                ink_white_unit='l', ink_white_ml_per_m2=D('8'))
        job = self._job(machine, needs_white_layer=True, paper_size='a4', quantity=10)
        self.assertEqual(job.ink_white_ml, D('4.99'))
        self.assertEqual(job.white_ink_cost, D('5.74'))             # 4.99 مل × 1.15

    def test_white_sell_price_is_per_millilitre(self):
        machine = MachineProfile.objects.create(name='Konica أبيض', ink_white_cost_per_ml=D('1150'),
                                                ink_white_unit='l', ink_white_ml_per_m2=D('8'),
                                                white_ink_sell_per_ml=D('1.25'))
        job = self._job(machine, needs_white_layer=True, paper_size='a4', quantity=10, unit_price=D('3'))
        self.assertEqual(job.white_ink_charge, D('6.24'))           # 4.99 × 1.25
        self.assertEqual(job.total_price, D('36.24'))
