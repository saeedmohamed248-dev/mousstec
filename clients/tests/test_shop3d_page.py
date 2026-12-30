"""
🧊 متجر منتجات الـ3D العام (/3d/):
* ملف المنتجات سليم: مفاتيح وأسماء مش متكررة، أنواع وفئات معروفة، وصور من المصدر المسموح بس.
* الصور بتتنزّل مرة واحدة، واللي من غير صورة مابيظهرش، وفشل النت مابيعطّلش الزرع.
* الفلاتر شغالة، ورمضان والـ3D مابيتخلطوش.
"""
from unittest import mock
from urllib.parse import urlparse

from django.core.cache import cache
from django.core.files.storage import InMemoryStorage
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings

from clients import ramadan3d, shop3d
from clients.models import CatalogItem, CatalogStore
from clients.tests.test_printing_customer_flow import _TenantDomainMixin


class Shop3dDataTests(SimpleTestCase):
    def test_products_file(self):
        products = ramadan3d.load_products(shop3d.PRODUCTS_FILE)
        self.assertGreater(len(products), 100)
        for field in ('key', 'ar', 'en'):
            self.assertEqual(len({p[field] for p in products}), len(products), field)
        for p in products:
            self.assertIn(p['kind'], shop3d.KIND_KEYS)
            self.assertTrue(p['for'] and set(p['for']) <= set(ramadan3d.AUDIENCE_KEYS))
            self.assertIn(urlparse(p['image']).hostname, shop3d.IMAGE_HOSTS)

    def test_only_allowed_image_hosts(self):
        with mock.patch('clients.shop3d.urllib.request.urlopen') as opened:
            for url in ('http://z.nooncdn.com/a.jpg', 'https://evil.example/a.jpg', 'https://127.0.0.1/a', 'file:///etc/passwd'):
                self.assertIsNone(shop3d.fetch_image(url))
        opened.assert_not_called()


@override_settings(ALLOWED_HOSTS=['*'], BASE_DOMAIN='mousstec.com')
class Shop3dPageTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.storage = InMemoryStorage()
        self.http = HttpClient(HTTP_ACCEPT_LANGUAGE='ar')

    def _seed(self, fetch=lambda url: b'webp'):
        return shop3d.seed(CatalogStore, CatalogItem, storage=self.storage, fetch=fetch)

    def test_seed_once_then_nothing(self):
        n = len(ramadan3d.load_products(shop3d.PRODUCTS_FILE))
        self.assertEqual(self._seed(), (n, n, 0))
        self.assertEqual(self._seed(), (0, 0, 0))

    def test_offline_seed_stops_trying_and_hides_items(self):
        new, shots, failed = self._seed(fetch=lambda url: None)
        self.assertEqual((shots, failed), (0, 10))
        self.assertGreater(new, 100)
        r = self.http.get('/3d/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['page'].object_list), 0)

    def test_filters(self):
        self._seed()
        for who in ramadan3d.AUDIENCE_KEYS:
            r = self.http.get('/3d/', {'for': who})
            self.assertTrue(r.context['page'].object_list, who)
            self.assertTrue(all(who in i.options['for'] for i in r.context['page'].object_list))
        r = self.http.get('/3d/', {'kind': 'toys'})
        self.assertTrue(r.context['page'].object_list)
        self.assertTrue(all(i.options['kind'] == 'toys' for i in r.context['page'].object_list))
        self.assertNotContains(r, 'rt-row')      # خيمة رمضان في صفحتها بس

    def test_missing_store_is_404_and_store_link_redirects(self):
        self.assertEqual(self.http.get('/3d/').status_code, 404)
        self._seed()
        self.assertRedirects(self.http.get(f'/marketplace/catalog/store/{shop3d.STORE_SLUG}/'), '/3d/')

    def test_item_page_opens(self):
        self._seed()
        item = CatalogItem.objects.filter(store__slug=shop3d.STORE_SLUG).first()
        self.assertContains(self.http.get(f'/marketplace/catalog/item/{item.item_code}/'), 'زي الصورة')
