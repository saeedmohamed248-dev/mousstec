# -*- coding: utf-8 -*-
"""💸 شراء «مدفوعة للمورد بالفعل» كان بيسجّل مديونية وهمية على المورد.

🐛 قبل الإصلاح: ``sync_purchase`` كان بيعمل قيد
    مدين مخزون الخامات + مدين ض.ق.م مدخلات / دائن الموردين (2100)
مهما كانت طريقة الدفع. والفاتورة اللي ``payment_terms='paid_outside'``
بتتسجل مسددة بالكامل من غير أي حركة خزنة — فالنتيجة إن المستند يقول
«مدفوعة» وكشف المورد يقول «عليه فلوس».

القاعدة بعد الإصلاح:
* paid_outside ⇒ الدائن «رصيد افتتاحي / حقوق ملكية» (3005) لأن الفلوس
  خرجت من برّه النشاط، مش من الخزنة ومش على حساب المورد.
* أي طريقة دفع تانية ⇒ نفس القيد بالحرف زي قبل التعديل (الاختبار ده
  بيثبّت القيد المتوقع لكل طريقة، فأي تغيير غير مقصود بيفشل).
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings

from inventory.models import AccountingEntry, JournalEntry
from inventory.tests.base import ERPTenantTestCase
from printing import ledger
from printing.models import (
    MaterialPurchase, MaterialPurchaseLine, PrintBranch, PrintMaterial, PrintSupplier, PrintTreasury,
)

User = get_user_model()
D = Decimal


def _account(code_key):
    return ledger.PRINT_ACCOUNTS[code_key][0]


@override_settings(ALLOWED_HOSTS=['*'])
class PurchasePaidOutsideLedgerTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='ledger@test.local', password='x')
        self.branch = PrintBranch.objects.create(name='الفرع الرئيسي')
        self.supplier = PrintSupplier.objects.create(name='مورد الورق')
        self.treasury = PrintTreasury.objects.create(name='خزنة المحل', balance=D('100000'))
        self.paper = PrintMaterial.objects.create(name='ورق كوشيه', unit='رول', quantity=D('0'),
                                                  cost_per_unit=D('0'), branch=self.branch)

    def _purchase(self, qty='100', cost='10', tax='200', terms='paid_outside'):
        p = MaterialPurchase.objects.create(
            supplier=self.supplier, payment_terms=terms, tax_amount=D(tax),
            treasury=self.treasury if terms == 'cash' else None, created_by=self.user,
        )
        MaterialPurchaseLine.objects.create(purchase=p, material=self.paper,
                                            quantity=D(qty), unit_cost=D(cost))
        p.refresh_from_db()
        p.receive()
        p.refresh_from_db()
        return p

    def _journal(self, purchase):
        rows = (AccountingEntry.objects
                .filter(journal_entry__reference=ledger.ref_purchase(purchase.pk))
                .select_related('account')
                .order_by('pk'))
        return sorted((e.account.code, e.debit, e.credit) for e in rows)

    # ── الإصلاح نفسه ───────────────────────────────────────────────────
    def test_paid_outside_purchase_does_not_credit_payables(self):
        p = self._purchase(terms='paid_outside')
        self.assertEqual(p.status, 'received')
        self.assertEqual(p.compute_paid(), p.net_total, 'المفروض مسجلة مسددة')

        rows = self._journal(p)
        codes = [c for c, _, _ in rows]
        self.assertNotIn(_account('ap'), codes,
                         'الشراء المدفوع من برّه لسه بيدين حساب الموردين')
        self.assertIn(_account('opening_equity'), codes,
                      'المقابل المفروض يروح على الرصيد الافتتاحي (3005)')

        # القيد متوازن وبالمبلغ الصحيح
        debit = sum((d for _, d, _ in rows), D('0'))
        credit = sum((c for _, _, c in rows), D('0'))
        self.assertEqual(debit, credit)
        self.assertEqual(debit, p.inventory_value + p.tax_amount)

    def test_paid_outside_purchase_keeps_supplier_statement_clean(self):
        # العَرَض اللي العميل شافه: كشف المورد بيوري مديونية على فاتورة مدفوعة.
        # ده بييجي من account_summary (فواتير − مدفوعات) مش من القيد بس.
        p = self._purchase(terms='paid_outside')
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.account_summary()['balance'], D('0'),
                         'كشف المورد بيوري مديونية على فاتورة مدفوعة')
        self.assertEqual(p.compute_paid(), p.net_total)

    def test_credit_purchase_still_shows_the_debt_on_the_supplier_statement(self):
        p = self._purchase(terms='credit')
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.account_summary()['balance'], p.net_total,
                         'الشراء الآجل لازم يفضل مديونية على المورد')

    # ── اللي ممنوع يتغيّر ──────────────────────────────────────────────
    def test_cash_purchase_keeps_the_same_journal_as_before(self):
        p = self._purchase(terms='cash')
        expected = sorted([
            (_account('materials'), p.inventory_value, D('0')),
            (_account('vat_input'), p.tax_amount, D('0')),
            (_account('ap'), D('0'), p.net_total),
        ])
        self.assertEqual(self._journal(p), expected)

    def test_credit_purchase_keeps_the_same_journal_as_before(self):
        p = self._purchase(terms='credit')
        expected = sorted([
            (_account('materials'), p.inventory_value, D('0')),
            (_account('vat_input'), p.tax_amount, D('0')),
            (_account('ap'), D('0'), p.net_total),
        ])
        self.assertEqual(self._journal(p), expected)

    def test_received_purchase_without_tax_is_unaffected(self):
        p = self._purchase(terms='credit', tax='0')
        expected = sorted([
            (_account('materials'), p.inventory_value, D('0')),
            (_account('ap'), D('0'), p.net_total),
        ])
        self.assertEqual(self._journal(p), expected)
