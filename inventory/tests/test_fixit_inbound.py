"""
📥 مرتجع/مخزون/سعر جايين من موقع FixIt — والمرتجع اللي بيتعمل هنا بيوصل للموقع.
القاعدة اللي بنثبتها: ولا خزنة بتتحرك من الموقع، ونفس المفتاح مابيتسجّلش مرتين.
"""
import json
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import RequestFactory, override_settings

from inventory.models import FinancialTransaction, Inventory, Product, PurchaseInvoice, SaleInvoice, Vendor
from inventory.services import fixit_sync
from inventory.services.invoice_service import InvoiceService
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch, make_inventory, make_product, make_treasury, make_vendor
from inventory.views.fixit_webhook import fixit_order_webhook


@override_settings(FIXIT_SYNC_SECRET='s3cret', FIXIT_BRANCH_ID=None, FIXIT_SYNC_URL=None)
class FixitInboundTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        # 🐛 [FIX]: manage.py بينسخ .env.example (FIXIT_BRANCH_ID=1) — من تاني اختبار مفيش فرع رقمه 1
        env = mock.patch.dict('os.environ', {'FIXIT_BRANCH_ID': ''})
        env.start()
        self.addCleanup(env.stop)
        self.branch = make_branch(name='مدينة نصر')
        self.product = make_product(part_number='INB-1', retail_price='1000.00')
        make_inventory(self.product, self.branch, quantity=5)

    def _post(self, body, status=200):
        req = RequestFactory().post('/inventory/webhooks/fixit/order/', data=json.dumps(body),
                                    content_type='application/json', HTTP_X_SYNC_SECRET='s3cret')
        res = fixit_order_webhook(req)
        self.assertEqual(res.status_code, status, res.content)
        return json.loads(res.content)

    def _order(self, number, event, **extra):
        return self._post({'number': number, 'event': event, 'total': 2000,
                           'customer': {'name': 'عميل الموقع', 'phone': '01012345678'},
                           'items': [{'sku': 'INB-1', 'name': 'تيل', 'qty': 2, 'price': 1000}], **extra})

    def _return(self, number, rid='r1', qty=1, amount=1000, method='cash', restock=True, sku='INB-1'):
        return self._order(number, 'returned', ret={
            'id': rid, 'method': method, 'amount': amount, 'restock': restock, 'reason': 'مش راكبة',
            'items': [{'sku': sku, 'name': 'تيل', 'qty': qty}]})

    def _stock(self, product=None):
        return Inventory.objects.get(product=product or self.product, branch=self.branch).quantity

    # ---------- ↩️ مرتجع من الموقع
    def test_unpaid_return_posts_once_without_any_treasury(self):
        inv = SaleInvoice.objects.get(pk=self._order('ORD-1', 'confirmed')['invoice_id'])
        self.assertEqual(self._stock(), 3)
        done = self._return('ORD-1')
        self.assertTrue(done['posted'], done)
        self.assertEqual(self._stock(), 4)
        inv.customer.refresh_from_db()
        self.assertEqual(inv.customer.balance, Decimal('1000.00'))
        self.assertFalse(FinancialTransaction.objects.exists())
        again = self._return('ORD-1')   # إعادة محاولة بنفس المفتاح
        self.assertEqual(again['return_id'], done['return_id'])
        self.assertEqual(self._stock(), 4)
        self.assertEqual(inv.return_invoices.count(), 1)
        self.assertTrue(self._return('ORD-1', rid='r2')['posted'])
        over = self._return('ORD-1', rid='r3')   # مفيش كمية فاضلة
        self.assertEqual(over['return_id'], 0)
        self.assertTrue(over['reason'])
        self.assertEqual(self._stock(), 5)

    def test_return_that_needs_cash_stays_draft(self):
        inv = SaleInvoice.objects.get(pk=self._order('ORD-2', 'confirmed')['invoice_id'])
        SaleInvoice.objects.filter(pk=inv.pk).update(
            paid_amount=Decimal('2000.00'), treasury=make_treasury(self.branch, balance='5000.00'))
        r = self._return('ORD-2')
        self.assertFalse(r['posted'])
        self.assertIn('خزنة', r['reason'])
        self.assertEqual(SaleInvoice.objects.get(pk=r['return_id']).status, 'quotation')
        self.assertEqual(self._stock(), 3)
        self.assertFalse(FinancialTransaction.objects.exists())

    def test_doubtful_returns_stay_drafts(self):
        for number, kw in (('ORD-3', {'method': 'credit'}), ('ORD-4', {'restock': False}), ('ORD-5', {'amount': 400})):
            Inventory.objects.filter(product=self.product).update(quantity=5)
            self._order(number, 'confirmed')
            r = self._return(number, **kw)
            self.assertFalse(r['posted'], number)
            self.assertTrue(r['return_id'] and r['reason'], number)
            self.assertEqual(self._stock(), 3)

    def test_nothing_to_return(self):
        self._order('ORD-6', 'new')
        for r in (self._return('ORD-6'), self._return('ORD-404')):
            self.assertEqual((r['return_id'], r['posted']), (0, False))
            self.assertTrue(r['reason'])
        self.assertFalse(SaleInvoice.objects.filter(is_return=True).exists())
        self.assertFalse(SaleInvoice.objects.filter(notes__contains='ORD-404').exists())

    # ---------- ↩️ مرتجع من هنا ← الموقع
    def test_local_return_is_sent_to_the_site(self):
        inv = SaleInvoice.objects.get(pk=self._order('ORD-7', 'confirmed')['invoice_id'])
        ret = InvoiceService.create_return_invoice(
            inv, return_items=[{'item_id': inv.items.first().pk, 'quantity': 1}], note='عيب صناعة')
        with override_settings(FIXIT_SYNC_URL='https://x/api/sync'), \
                mock.patch.object(fixit_sync, 'push_stock'), mock.patch.object(fixit_sync, 'push_return') as push:
            ret.status = 'posted'
            ret.save()
            self.assertEqual(push.call_count, 1)
            ret.save()   # حفظ تاني لنفس المرتجع مايتبعتش
            self.assertEqual(push.call_count, 1)
        ret.refresh_from_db()
        self.assertEqual(fixit_sync.return_payload(ret), {
            'action': 'return', 'order': 'ORD-7', 'ref': ret.pk, 'rid': '', 'items': [{'sku': 'INB-1', 'qty': 1}],
            'amount': 1000.0, 'refund': 0.0, 'reason': 'عيب صناعة'})

    def test_site_return_payload_carries_its_key(self):
        self._order('ORD-8', 'confirmed')
        ret = SaleInvoice.objects.get(pk=self._return('ORD-8', rid='rABC')['return_id'])
        payload = fixit_sync.return_payload(ret)
        self.assertEqual((payload['rid'], payload['reason']), ('rABC', 'مش راكبة'))

    # ---------- 📦 مخزون جديد
    def _stock_in(self, ref='s1', post=True, status=200, **item):
        return self._post({'event': 'stock_in', 'ref': ref, 'by': 'مصطفى', 'post': post, 'items': [
            {'sku': 'FX-NEW', 'name': 'طرمبة مياه F30', 'models': ['F30'], 'condition': 'new', 'category': 'تبريد',
             'qty': 4, 'cost': 2100, 'price': 3200, 'vendor': 'سيد التوكيل', **item}]}, status=status)

    def test_owner_stock_posts_on_vendor_credit_once(self):
        vendor = make_vendor(name='سيد التوكيل')
        r = self._stock_in()
        self.assertTrue(r['posted'], r)
        product = Product.objects.get(part_number='FX-NEW')
        self.assertEqual((product.retail_price, product.part_category), (Decimal('3200.00'), 'cooling'))
        self.assertEqual(self._stock(product), 4)
        vendor.refresh_from_db()
        self.assertEqual(vendor.balance, Decimal('8400.00'))
        self.assertFalse(FinancialTransaction.objects.exists())
        self.assertEqual(self._stock_in()['purchase_id'], r['purchase_id'])
        self.assertEqual(self._stock(product), 4)
        self.assertEqual(Vendor.objects.filter(name='سيد التوكيل').count(), 1)

    def test_staff_or_costless_stock_stays_draft(self):
        for ref, kw in (('s2', {'post': False}), ('s3', {'cost': 0})):
            r = self._stock_in(ref=ref, **kw)
            self.assertFalse(r['posted'])
            self.assertTrue(r['reason'])
            self.assertEqual(PurchaseInvoice.objects.get(pk=r['purchase_id']).status, 'draft')
        self.assertFalse(Inventory.objects.filter(product__part_number='FX-NEW', quantity__gt=0).exists())

    def test_stock_on_existing_part_and_bad_input(self):
        self.assertTrue(self._stock_in(sku='INB-1', existing=True, qty=2, cost=600, price=1100)['posted'])
        self.assertEqual(self._stock(), 7)
        self.product.refresh_from_db()
        self.assertEqual(self.product.retail_price, Decimal('1100.00'))
        self._stock_in(ref='s4', sku='GHOST', existing=True, status=400)
        self._stock_in(ref='s5', qty=0, status=400)
        self.assertFalse(Product.objects.filter(part_number__in=['GHOST', 'FX-NEW']).exists())

    # ---------- 💲 سعر
    def test_price_edit(self):
        self._post({'event': 'product', 'sku': 'INB-1', 'price': 1250})
        self.product.refresh_from_db()
        self.assertEqual(self.product.retail_price, Decimal('1250.00'))
        self._post({'event': 'product', 'sku': 'INB-1', 'price': 0}, status=400)
        self._post({'event': 'product', 'sku': 'NOPE', 'price': 5}, status=400)
