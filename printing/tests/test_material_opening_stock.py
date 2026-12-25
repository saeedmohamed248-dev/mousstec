# -*- coding: utf-8 -*-
"""📦 رصيد افتتاحي للخامات — من غير ما يتخلط بفروقات الجرد.

🐛 المشكلة: ``PrintMaterial`` مفيهوش أي طريقة تعلن بيها كمية أول المدة.
المخزون بيتكوّن بس من الشراء، فأي خامة كانت موجودة في المخزن قبل ما النظام
يبدأ تبقى غير مرئية — وتتصحّح بعد كده بـ«تسوية جرد»، اللي بتتقيد على
«فروقات الجرد» (مصروف) بدل ما تتقيد كرصيد افتتاحي (حقوق ملكية).

الحل: سبب جديد في تسوية المخزن — «رصيد افتتاحي» — بيعمل نفس حركة الكمية،
بس بيقيد القيمة على 3005 (رصيد افتتاحي) مش على فروقات الجرد.
مفيش عمود جديد ومفيش صف قديم اتغيّر معناه.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings

from inventory.models import AccountingEntry
from inventory.tests.base import ERPTenantTestCase
from printing import ledger
from printing.models import PrintBranch, PrintMaterial, PrintStockAdjustment

User = get_user_model()
D = Decimal


@override_settings(ALLOWED_HOSTS=['*'])
class MaterialOpeningStockTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='stock@test.local', password='x')
        self.branch = PrintBranch.objects.create(name='الفرع الرئيسي')
        self.material = PrintMaterial.objects.create(name='ورق أبيض', unit='رول', quantity=D('0'),
                                                     cost_per_unit=D('10'), branch=self.branch)

    def _entries(self, adj):
        return sorted(
            (e.account.code, e.debit, e.credit) for e in
            AccountingEntry.objects.filter(journal_entry__reference=ledger.ref_adjustment(adj.pk))
            .select_related('account')
        )

    def test_opening_adjustment_raises_stock_and_posts_to_opening_equity(self):
        adj = PrintStockAdjustment.objects.create(
            material=self.material, quantity_change=D('50'), reason='opening',
            notes='بضاعة أول المدة', created_by=self.user)
        adj.refresh_from_db()
        self.material.refresh_from_db()
        self.assertEqual(self.material.quantity, D('50'), 'الكمية الافتتاحية ماتضافتش للمخزون')
        self.assertEqual(adj.unit_cost, D('10'), 'التسوية ماخدتش تكلفة الخامة')
        ledger.sync_adjustment(adj)

        codes = [c for c, _, _ in self._entries(adj)]
        self.assertIn(ledger.PRINT_ACCOUNTS['opening_equity'][0], codes,
                      'الرصيد الافتتاحي ماتقيدش على حقوق الملكية')
        self.assertNotIn(ledger.PRINT_ACCOUNTS['variance'][0], codes,
                         'الرصيد الافتتاحي اتقيد كفرق جرد (مصروف)')

    def test_a_normal_count_adjustment_still_posts_to_variance(self):
        adj = PrintStockAdjustment.objects.create(
            material=self.material, quantity_change=D('3'), reason='count', created_by=self.user)
        ledger.sync_adjustment(adj)
        codes = [c for c, _, _ in self._entries(adj)]
        self.assertIn(ledger.PRINT_ACCOUNTS['variance'][0], codes)
        self.assertNotIn(ledger.PRINT_ACCOUNTS['opening_equity'][0], codes)

    def test_opening_reason_is_offered_with_an_arabic_label(self):
        labels = dict(PrintStockAdjustment.REASON_CHOICES)
        self.assertIn('opening', labels)
        self.assertIn('افتتاحي', str(labels['opening']))

    def test_existing_materials_keep_their_quantity_meaning(self):
        """إضافة السبب ماغيّرتش معنى عمود الكمية لأي خامة موجودة."""
        old = PrintMaterial.objects.create(name='خامة قديمة', unit='رول', quantity=D('12'),
                                           cost_per_unit=D('7'), branch=self.branch)
        old.refresh_from_db()
        self.assertEqual(old.quantity, D('12'))
        self.assertEqual(old.cost_per_unit, D('7'))
