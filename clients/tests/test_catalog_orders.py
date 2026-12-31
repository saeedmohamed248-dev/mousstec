"""
🛒 السلة والطلب والدفع لمنتجات رمضان 3D اللي عليها سعر:
* الشريحة بتتحسب على مجموع الكمية لنفس جدول الأسعار، والسعر من الداتابيز مش من الفورم.
* المنتج اللي من غير سعر مايتحطش في السلة، وميدالية الاسم لازم يتكتب لها الاسم.
* الطلب بيتسجّل «مستني الدفع» وصفحته فيها رقم فودافون كاش وعنوان إنستاباي من إعدادات الموقع.
* سكرين التحويل بيخلّي الطلب «مستني مراجعة التحويل» بس — عمره ما بيقلبه «الفلوس وصلت» لوحده.
* «الفلوس وصلت» من السوبر أدمن بس، ومن الحالات المسموحة بس، وبيتسجّل مين أكّد وإمتى.
"""
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings

from clients import catalog_cart, ramadan3d
from clients.models import CatalogItem, CatalogOrder, CatalogStore
from clients.tests.test_printing_customer_flow import _TenantDomainMixin

KEY_TIERS = [[1, 10, 90], [11, 50, 75], [51, 99, 60], [100, 149, 50], [150, None, 40]]
_SAVE = 'django.core.files.storage.FileSystemStorage.save'


def _fake(pk, kind='keychain', prices=None):
    return SimpleNamespace(pk=pk, item_code=f'code-{pk}', title=f'منتج {pk}', options={
        'kind': kind, 'prices': prices if prices is not None else {'unit': 'piece', 'tiers': KEY_TIERS}})


class CartPricingTests(SimpleTestCase):
    def test_tier_price(self):
        tiers = [tuple(t) for t in KEY_TIERS]
        for qty, price in ((1, 90), (10, 90), (11, 75), (99, 60), (100, 50), (149, 50), (150, 40), (2000, 40)):
            self.assertEqual(catalog_cart.tier_price(tiers, qty), price, qty)

    def test_quantity_pooled_across_designs_with_same_table(self):
        coaster = {'unit': 'set4', 'tiers': [[1, 10, 445], [11, 25, 400], [26, None, 360]]}
        lines, total = catalog_cart.price_lines([
            (_fake(1), 6, '', ''), (_fake(2, 'name'), 6, 'مريم', ''), (_fake(3, 'coaster', coaster), 2, '', ''),
        ])
        self.assertEqual([line['price'] for line in lines], [75, 75, 445])   # ٦ + ٦ = ١٢ ⇒ شريحة ١١–٥٠
        self.assertEqual(total, 12 * 75 + 2 * 445)

    def test_bad_or_missing_prices_are_not_sellable(self):
        self.assertIsNone(catalog_cart.item_prices(_fake(1, prices={})))
        self.assertIsNone(catalog_cart.item_prices(_fake(1, prices={'tiers': [[1, None, 0]]})))
        self.assertIsNone(catalog_cart.item_prices(_fake(1, prices={'tiers': [['1', None, 90]]})))
        lines, total = catalog_cart.price_lines([(_fake(1, prices={}), 3, '', '')])
        self.assertEqual((lines, total), ([], 0))


@override_settings(ALLOWED_HOSTS=['*'], BASE_DOMAIN='mousstec.com', CATALOG_NOTIFY_SYNC=True,
                   CATALOG_NOTIFY_EMAIL='owner@mousstec.test', CATALOG_NOTIFY_WHATSAPP='',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   INSTAPAY_HANDLE='shop@instapay', PRINT_MARKET_VODAFONE_CASH_NUMBER='01000000000')
class CatalogOrderFlowTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        cache.clear()
        ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
        store = CatalogStore.objects.get(slug=ramadan3d.STORE_SLUG)
        self.keychain = store.items.filter(options__kind='keychain').first()
        self.name_item = store.items.filter(options__kind='name').first()
        self.coaster = store.items.filter(options__kind='coaster').first()
        self.magnet = store.items.filter(options__kind='magnet').first()
        self.magnet.options['prices'] = {'unit': 'piece', 'tiers': []}      # منتج شال المالك سعره ⇒ «اطلب سعر» بس
        self.magnet.save(update_fields=['options'])
        self.http = HttpClient(HTTP_ACCEPT_LANGUAGE='ar')

    def _add(self, item, qty, text=''):
        return self.http.post(f'/ramadan/cart/add/{item.item_code}/', {'qty': qty, 'text': text})

    def _checkout(self, **extra):
        data = {'action': 'checkout', 'name': 'سارة أحمد', 'phone': '01012345678', 'governorate': 'الجيزة',
                'address': '١٢ شارع التحرير، الدقي', 'payment_method': 'vodafone_cash', **extra}
        with self.captureOnCommitCallbacks(execute=True):
            return self.http.post('/ramadan/cart/', data)

    def test_product_page_has_buy_box_only_for_priced_items(self):
        self.assertContains(self.http.get(f'/marketplace/catalog/item/{self.keychain.item_code}/'), 'أضف للسلة')
        self.assertNotContains(self.http.get(f'/marketplace/catalog/item/{self.magnet.item_code}/'), 'أضف للسلة')

    def test_unpriced_item_and_missing_name_rejected(self):
        self._add(self.magnet, 5)
        self._add(self.name_item, 5)        # من غير اسم
        self.assertEqual(self.http.get('/ramadan/cart/').context['lines'], [])
        self.assertEqual(self._add(self.name_item, 5, 'مريم').status_code, 302)
        self.assertEqual(len(self.http.get('/ramadan/cart/').context['lines']), 1)

    def test_full_order_and_payment_check(self):
        self._add(self.keychain, 6)
        self._add(self.name_item, '٦', 'مريم')
        self._add(self.coaster, 2)
        cart = self.http.get('/ramadan/cart/')
        # ✍️ ميدالية الاسم ليها جدول لوحدها (١–١٠ بـ ١٥٥) ⇒ ماتتجمعش مع ميداليات الفوانيس
        self.assertEqual(cart.context['total'], 6 * 90 + 6 * 155 + 2 * 395)
        # بيانات ناقصة ⇒ مفيش طلب
        self.assertEqual(self._checkout(address='').status_code, 200)
        self.assertFalse(CatalogOrder.objects.exists())
        r = self._checkout()
        order = CatalogOrder.objects.get()
        self.assertRedirects(r, f'/ramadan/order/{order.order_code}/', fetch_redirect_response=False)
        self.assertEqual((order.status, int(order.total), order.payment_method),
                         ('awaiting_payment', 6 * 90 + 6 * 155 + 2 * 395, 'vodafone_cash'))
        self.assertEqual([(line['qty'], line['price'], line['text']) for line in order.lines],
                         [(6, 90, ''), (6, 155, 'مريم'), (2, 395, '')])
        self.assertEqual(self.http.get('/ramadan/cart/').context['lines'], [])   # السلة اتفضّت
        self.assertIn(order.ref, mail.outbox[0].subject)
        page = self.http.get(f'/ramadan/order/{order.order_code}/')
        self.assertContains(page, 'shop@instapay')
        self.assertContains(page, '01000000000')
        self.assertContains(page, 'name="receipt"')
        # من غير سكرين ⇒ مفيش تغيير
        self.http.post(f'/ramadan/order/{order.order_code}/', {'sender_phone': '01099999999'})
        order.refresh_from_db()
        self.assertEqual(order.status, 'awaiting_payment')
        shot = SimpleUploadedFile('transfer.png', b'\x89PNG fake', content_type='image/png')
        with mock.patch(_SAVE, side_effect=lambda n, c, **k: n), self.captureOnCommitCallbacks(execute=True):
            self.http.post(f'/ramadan/order/{order.order_code}/', {
                'sender_phone': '01099999999', 'txn_reference': 'TX123', 'payment_method': 'vodafone_cash',
                'receipt': shot})
        order.refresh_from_db()
        self.assertEqual(order.status, 'payment_check')                        # ⚠️ مش paid
        self.assertIsNone(order.paid_confirmed_at)
        self.assertTrue(order.receipt.name.endswith('transfer.png'))
        self.assertIn('اتأكد إن الفلوس وصلت', mail.outbox[-1].body)

    def test_price_comes_from_database(self):
        self._add(self.keychain, 3)
        session = self.http.session
        session[catalog_cart.SESSION_KEY][0]['price'] = 1
        session.save()
        self._checkout()
        self.assertEqual(int(CatalogOrder.objects.get().total), 3 * 90)

    def test_admin_confirms_payment(self):
        self._add(self.coaster, 1)
        self._checkout()
        order = CatalogOrder.objects.get()
        url = f'/superadmin/catalog/orders/{order.pk}/update/'
        staff = User.objects.create(username='staff@test.com', is_staff=True)
        c = HttpClient()
        c.force_login(staff)
        self.assertNotEqual(c.post(url, {'status': 'paid'}).status_code, 302)
        owner = User.objects.create(username='owner@test.com', is_staff=True, is_superuser=True)
        c.force_login(owner)
        self.assertContains(c.get('/superadmin/catalog/orders/'), order.ref)
        c.post(url, {'status': 'shipped'})                      # مش مسموح من «مستني الدفع»
        order.refresh_from_db()
        self.assertEqual(order.status, 'awaiting_payment')
        c.post(url, {'status': 'paid'})
        order.refresh_from_db()
        self.assertEqual((order.status, order.paid_confirmed_by), ('paid', owner))
        self.assertIsNotNone(order.paid_confirmed_at)
        # بعد التأكيد العميل مايقدرش يغيّر السكرين
        shot = SimpleUploadedFile('x.png', b'\x89PNG', content_type='image/png')
        self.assertEqual(self.http.post(f'/ramadan/order/{order.order_code}/', {
            'sender_phone': '01099999999', 'receipt': shot}).status_code, 404)
        c.post(url, {'is_test': '1'})
        order.refresh_from_db()
        self.assertTrue(order.is_test)
