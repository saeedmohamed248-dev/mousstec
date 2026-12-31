"""
🌙 متجر رمضان 3D (/ramadan/):
* الزرع: أكتر من ٥٠٠ منتج مختلف، كل واحد ليه صورة وفئة (شركات/أفراد/شخصي)، والإعادة مابتكرّرش ولا بتكتب فوق الأدمن.
* الصفحة: الفلاتر (لمين/النوع/بحث) بتقسم صح، والبانر أول حاجة في الرئيسية، والاتنين بيختفوا لما المتجر يتقفل.
* المنتج: «اطلب سعر» بيتسجّل زي أي منتج في الكتالوج.
"""
from django.core.cache import cache
from django.core.files.storage import InMemoryStorage
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings

from clients import catalog_options, ramadan3d
from clients.models import CatalogItem, CatalogQuoteRequest, CatalogStore
from clients.tests.test_printing_customer_flow import _TenantDomainMixin


class RamadanDataTests(SimpleTestCase):
    def test_products_file_is_complete(self):
        products = ramadan3d.load_products()
        self.assertGreater(len(products), 500)
        for field in ('key', 'ar', 'en'):
            values = [p[field] for p in products]
            self.assertEqual(len(values), len(set(values)), f'{field} متكرر')
        for p in products:
            self.assertIn(p['kind'], ramadan3d.KIND_KEYS)
            self.assertTrue(p['for'] and set(p['for']) <= set(ramadan3d.AUDIENCE_KEYS), p['key'])
            self.assertTrue(p['dar'] and p['den'], p['key'])
            self.assertTrue(set(p['colors']) <= set(catalog_options.COLORS), p['key'])
            self.assertLessEqual(max(len(p['ar']), len(p['en'])), 200)
            self.assertTrue((ramadan3d.PHOTOS_DIR / f"{p['key']}.webp").exists(), p['key'])
        self.assertEqual(ramadan3d.SIZE_CUSTOM[0], catalog_options.CUSTOM_SIZE)


@override_settings(ALLOWED_HOSTS=['*'], BASE_DOMAIN='mousstec.com')
class RamadanPageTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        cache.clear()
        ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
        self.store = CatalogStore.objects.get(slug=ramadan3d.STORE_SLUG)
        self.http = HttpClient(HTTP_ACCEPT_LANGUAGE='ar')

    def test_seed_is_idempotent_and_keeps_admin_edits(self):
        item = self.store.items.first()
        CatalogItem.objects.filter(pk=item.pk).update(title='اسم من الأدمن', is_active=False)
        self.assertEqual(ramadan3d.seed(CatalogStore, CatalogItem, photos=False), (0, 0))
        item.refresh_from_db()
        self.assertEqual((item.title, item.is_active), ('اسم من الأدمن', False))

    def test_photos_are_added_once(self):
        keep = list(self.store.items.values_list('pk', flat=True)[:2])
        self.store.items.exclude(pk__in=keep).update(image='catalog/ramadan/x.webp')
        storage = InMemoryStorage()
        self.assertEqual(ramadan3d.seed(CatalogStore, CatalogItem, storage=storage), (0, 2))
        self.assertEqual(ramadan3d.seed(CatalogStore, CatalogItem, storage=storage), (0, 0))

    def test_audience_filter(self):
        for who in ramadan3d.AUDIENCE_KEYS:
            r = self.http.get('/ramadan/', {'for': who})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.context['page'].object_list, who)
            for it in r.context['page'].object_list:
                self.assertIn(who, it.options['for'])

    def test_kind_and_search(self):
        r = self.http.get('/ramadan/', {'kind': 'name', 'q': 'مريم'})
        items = r.context['page'].object_list
        self.assertTrue(items)
        self.assertTrue(all(i.options['kind'] == 'name' and 'مريم' in i.title for i in items))
        r = self.http.get('/ramadan/', {'q': 'zzzz-مفيش'})
        self.assertContains(r, 'ابعتلنا الفكرة')
        # قيم غلط في اللينك بتتجاهل
        self.assertEqual(self.http.get('/ramadan/', {'for': 'x', 'kind': 'y', 'page': 'z'}).status_code, 200)

    def test_banner_is_first_on_home_and_hides_with_store(self):
        html = self.http.get('/').content.decode()
        self.assertIn('id="ramadan-banner"', html)
        self.assertLess(html.index('id="ramadan-banner"'), html.index('<main'))
        self.assertIn('/ramadan/', self.http.get('/sitemap-pages.xml').content.decode())
        CatalogStore.objects.filter(pk=self.store.pk).update(is_active=False)
        cache.clear()
        self.assertNotIn('id="ramadan-banner"', self.http.get('/').content.decode())
        self.assertEqual(self.http.get('/ramadan/').status_code, 404)

    def test_store_link_goes_to_ramadan_page(self):
        r = self.http.get(f'/marketplace/catalog/store/{ramadan3d.STORE_SLUG}/')
        self.assertRedirects(r, '/ramadan/')

    def test_quote_request(self):
        item = self.store.items.first()
        url = f'/marketplace/catalog/item/{item.item_code}/'
        self.assertContains(self.http.get(url), item.title)
        r = self.http.post(url, {'name': 'سارة', 'phone': '01012345678', 'quantity': '٥٠',
                                 'opt_size': item.options['sizes'][0][0], 'opt_shape': 'باسم أو لوجو من عندي',
                                 'opt_color': item.options['colors'][0]})
        self.assertEqual(r.status_code, 302)
        q = CatalogQuoteRequest.objects.get(item=item)
        self.assertEqual(q.options['shape'], 'باسم أو لوجو من عندي')
        self.assertEqual(q.options['size'], item.options['sizes'][0][0])

    def test_prices_by_quantity(self):
        """💰 الميداليات بالقطعة والكوستر بالطقم، والأنواع التانية من غير سعر."""
        def item(kind):
            return self.store.items.filter(options__kind=kind).first()
        key = item('keychain')
        self.assertEqual(key.options['prices']['tiers'][0], [1, 10, 90])
        self.assertEqual(key.options['prices']['tiers'][-1], [1000, None, 30])
        self.assertEqual(item('coaster').options['prices'],
                         {'unit': 'set4', 'tiers': [[1, 9, 249], [10, 49, 235], [50, 99, 225], [100, 499, 215],
                                                    [500, 999, 205], [1000, None, 195]]})
        self.assertEqual(set(ramadan3d.PRICES), set(ramadan3d.KIND_KEYS[:10]))      # كل أنواع رمضان الأساسية ليها سعر
        # الكارت في الصفحة
        r = self.http.get('/ramadan/', {'kind': 'coaster'})
        self.assertContains(r, '249 ج.م الطقم (٤ قطع)')
        # صفحة المنتج فيها جدول الشرايح
        r = self.http.get(f'/marketplace/catalog/item/{key.item_code}/')
        self.assertContains(r, 'سعر القطعة حسب الكمية')
        self.assertContains(r, '1000 وأكتر')
        self.assertContains(r, '<b>40 ج.م</b>', html=False)
        # 🛍️ اللي بيتباع مفرد: سعر واحد من غير جدول ولا كلام عن الكمية
        r = self.http.get(f'/marketplace/catalog/item/{item("cutter").item_code}/')
        self.assertContains(r, '35 ج.م للقطعة')
        self.assertNotContains(r, 'سعر القطعة حسب الكمية')
        self.assertNotContains(r, 'السعر بيقل لما')
        self.assertNotContains(self.http.get('/ramadan/', {'kind': 'cutter'}), 'والسعر بيقل مع الكمية')
        bare = item('magnet')
        bare.options['prices'] = {'unit': 'piece', 'tiers': []}
        bare.save(update_fields=['options'])
        self.assertNotContains(self.http.get(f'/marketplace/catalog/item/{bare.item_code}/'), 'سعر القطعة حسب الكمية')

    def test_old_seeded_prices_move_to_the_new_table(self):
        for kind, old_prices in ramadan3d._OLD_PRICES.items():
            for old in old_prices:
                it = self.store.items.filter(options__kind=kind).first()
                it.options['prices'] = old
                it.save(update_fields=['options'])
                ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
                it.refresh_from_db()
                self.assertEqual(it.options['prices'], ramadan3d._prices_for(kind), kind)

    def test_prices_added_to_old_items_but_admin_prices_kept(self):
        old = self.store.items.filter(options__kind='name').first()
        edited = self.store.items.filter(options__kind='coaster').first()
        old.options.pop('prices')
        old.save(update_fields=['options'])
        edited.options['prices'] = {'unit': 'set4', 'tiers': [[1, None, 500]]}
        edited.save(update_fields=['options'])
        self.assertEqual(ramadan3d.seed(CatalogStore, CatalogItem, photos=False), (0, 0))
        old.refresh_from_db()
        edited.refresh_from_db()
        self.assertEqual(old.options['prices']['tiers'][0], [1, 10, 155])
        self.assertEqual(edited.options['prices']['tiers'], [[1, None, 500]])

    def test_name_keychain_single_price_is_155(self):
        """✍️ ميدالية الاسم: ١–١٠ بـ ١٥٥ والباقي زي الميداليات — والسعر القديم (٩٠) بيتحدّث في النشر."""
        name = self.store.items.filter(options__kind='name').first()
        lantern = self.store.items.filter(options__kind='keychain').first()
        self.assertEqual(name.options['prices']['tiers'][0], [1, 10, 155])
        self.assertEqual(name.options['prices']['tiers'][1:], lantern.options['prices']['tiers'][1:])
        self.assertEqual(lantern.options['prices']['tiers'][0], [1, 10, 90])
        name.options['prices'] = {'unit': 'piece', 'tiers': [[1, 10, 90], [11, 50, 75], [51, 99, 60],
                                                             [100, 149, 50], [150, None, 40]]}
        name.save(update_fields=['options'])
        ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
        name.refresh_from_db()
        self.assertEqual(name.options['prices']['tiers'][0], [1, 10, 155])
        r = self.http.get('/ramadan/', {'kind': 'name'})
        self.assertContains(r, '155 ج.م للقطعة')
