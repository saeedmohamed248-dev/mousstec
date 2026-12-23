"""
✅ تأكيد طلب الموقع = الفاتورة تتعتمد لوحدها هنا (مخزون + آجل على العميل) مرة واحدة،
ومن غير ما أي خزنة تتحرك. وأي شك (مخزون/قطعة/إجمالي) = تفضل مسودة بالسبب.
"""
import json
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import RequestFactory, override_settings

from inventory.models import Branch, FinancialTransaction, Inventory, SaleInvoice
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch, make_inventory, make_product
from inventory.views.fixit_webhook import fixit_order_webhook


@override_settings(FIXIT_SYNC_SECRET='s3cret', FIXIT_BRANCH_ID=None, FIXIT_SYNC_URL=None)
class FixitConfirmedOrderTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        # 🐛 [FIX]: manage.py بينسخ .env.example (FIXIT_BRANCH_ID=1) — من تاني اختبار مفيش فرع رقمه 1
        env = mock.patch.dict('os.environ', {'FIXIT_BRANCH_ID': ''})
        env.start()
        self.addCleanup(env.stop)
        self.branch = make_branch(name='مدينة نصر')
        self.product = make_product(part_number='CNF-1', retail_price='1000.00')
        make_inventory(self.product, self.branch, quantity=5)

    def _send(self, number, event=None, qty=2, total=2000, sku='CNF-1', **extra):
        body = {'number': number, 'customer': {'name': 'عميل الموقع', 'phone': '01012345678'},
                'items': [{'sku': sku, 'name': 'تيل', 'qty': qty, 'price': 1000}], 'total': total, **extra}
        if event:
            body['event'] = event
        req = RequestFactory().post('/inventory/webhooks/fixit/order/', data=json.dumps(body),
                                    content_type='application/json', HTTP_X_SYNC_SECRET='s3cret')
        res = fixit_order_webhook(req)
        self.assertEqual(res.status_code, 200, res.content)
        return json.loads(res.content)

    def _stock(self, branch=None):
        return Inventory.objects.get(product=self.product, branch=branch or self.branch).quantity

    def test_confirm_posts_once_on_credit_without_touching_any_treasury(self):
        first = self._send('ORD-1')
        self.assertEqual(self._stock(), 5)
        done = self._send('ORD-1', 'confirmed')
        self.assertTrue(done['posted'], done)
        self.assertEqual(done['invoice_id'], first['invoice_id'])
        inv = SaleInvoice.objects.get(pk=done['invoice_id'])
        self.assertEqual(inv.status, 'posted')
        self.assertEqual(inv.paid_amount, Decimal('0.00'))
        self.assertEqual(self._stock(), 3)
        inv.customer.refresh_from_db()
        self.assertEqual(inv.customer.balance, Decimal('2000.00'))
        self.assertFalse(FinancialTransaction.objects.filter(sale_invoice=inv).exists())
        # الموقع بعتها تاني (إعادة محاولة) ⇒ ولا حركة زيادة
        self.assertTrue(self._send('ORD-1', 'confirmed')['posted'])
        self.assertEqual(self._stock(), 3)
        inv.customer.refresh_from_db()
        self.assertEqual(inv.customer.balance, Decimal('2000.00'))
        self.assertEqual(SaleInvoice.objects.filter(notes__contains='[FixIt ORD-1]').count(), 1)

    def test_confirm_without_draft_creates_and_posts(self):
        self.assertTrue(self._send('ORD-2', 'confirmed')['posted'])
        self.assertEqual(self._stock(), 3)

    def test_site_discount_shipping_and_card_fee(self):
        # 2000 − خصم 300 + شحن 80 + رسوم 45 ⇒ الفاتورة 1700
        r = self._send('ORD-3', 'confirmed', total=1825, shipping=80, cardFee=45)
        self.assertTrue(r['posted'], r)
        inv = SaleInvoice.objects.get(pk=r['invoice_id'])
        self.assertEqual(inv.total_amount, Decimal('1700.00'))
        self.assertEqual(inv.discount, Decimal('300.00'))
        self.assertIn('شحن 80', inv.notes)

    def test_doubtful_orders_stay_drafts(self):
        for number, kw in (('ORD-4', {'qty': 9, 'total': 9000}),       # المخزون مش مكفّي
                           ('ORD-5', {'sku': 'NOPE'}),                  # قطعة مش متسجلة
                           ('ORD-6', {'total': 2600}),                  # الإجمالي أكبر من القطع
                           ('ORD-7', {'total': 0})):
            r = self._send(number, 'confirmed', **kw)
            self.assertFalse(r['posted'], number)
            self.assertTrue(r['reason'], number)
            self.assertEqual(SaleInvoice.objects.get(pk=r['invoice_id']).status, 'quotation')
        self.assertEqual(self._stock(), 5)

    def test_uses_egyptian_branch_that_has_the_stock(self):
        uae = make_branch(name='فرع الإمارات')
        # bulk_create: من غير إشارة حد الباقة (شركة الاختبار باقتها فرعين) — الاختبار عن اختيار الفرع بس
        other = Branch.objects.bulk_create([Branch(name='العاشر')])[0]
        make_inventory(self.product, uae, quantity=50)
        self.assertFalse(self._send('ORD-8', 'confirmed', qty=8, total=8000)['posted'])
        make_inventory(self.product, other, quantity=10)
        r = self._send('ORD-8', 'confirmed', qty=8, total=8000)
        self.assertTrue(r['posted'], r)
        self.assertEqual(self._stock(other), 2)
        self.assertEqual(self._stock(uae), 50)

    def test_cancel_marks_draft_and_flags_posted(self):
        r = self._send('ORD-9')
        self.assertFalse(self._send('ORD-9', 'cancelled')['needs_return'])
        self.assertIn('اتلغى من الموقع', SaleInvoice.objects.get(pk=r['invoice_id']).notes)
        self._send('ORD-10', 'confirmed')
        self.assertTrue(self._send('ORD-10', 'cancelled')['needs_return'])
        self.assertEqual(self._stock(), 3)   # المرتجع قرار المحاسب
        self.assertIsNone(self._send('ORD-404', 'cancelled')['invoice_id'])

    def test_bots_ping_uses_sync_secret_only_when_configured(self):
        from inventory.tasks import ping_fixit_bots
        with mock.patch('requests.post') as post, mock.patch.dict('os.environ', {'FIXIT_SYNC_URL': ''}):
            self.assertEqual(ping_fixit_bots(), 'disabled')
            post.assert_not_called()
        with override_settings(FIXIT_SYNC_URL='https://www.fixitauto.parts/api/sync'), \
                mock.patch('requests.post') as post:
            post.return_value.status_code = 200
            self.assertEqual(ping_fixit_bots(), 200)
            self.assertEqual(post.call_args.args[0], 'https://www.fixitauto.parts/api/whatsapp')
            self.assertEqual(post.call_args.kwargs['headers'], {'X-Sync-Secret': 's3cret'})
