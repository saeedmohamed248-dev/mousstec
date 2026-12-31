"""
🎛️ منتجات الـ3D الجديدة بصورتين + التحكم فيها من السوبر أدمن (/superadmin/store3d/):
* المنتج اللي ليه صورتين بيظهر في /3d بصورته العادية وفي /ramadan بصورته الرمضانية، ولما رمضان يتقفل بيفضل في /3d.
* إعادة الزرع مابتكرّرش ولا بتكتب فوق تعديلات الأدمن.
* الصفحة لصاحب المنصة بس، وكل حاجة بتتعدّل: منتج واحد، بالجملة، إضافة، صور، المتجر نفسه، والتصدير.
"""
import io
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.storage import InMemoryStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from clients import catalog_options, ramadan3d, shop3d, store3d
from clients.models import CatalogItem, CatalogStore
from clients.tests.test_printing_customer_flow import _TenantDomainMixin

URL = '/superadmin/store3d/'


def _png(name='x.png'):
    from PIL import Image
    out = io.BytesIO()
    Image.new('RGB', (40, 50), 'red').save(out, 'PNG')
    return SimpleUploadedFile(name, out.getvalue(), content_type='image/png')


class Store3dDataTests(SimpleTestCase):
    def test_products_file(self):
        products = store3d.load_products()
        self.assertGreater(len(products), 1000)
        for field in ('key', 'ar', 'en'):
            self.assertEqual(len({p[field] for p in products}), len(products), field)
        for p in products:
            slug = shop3d.STORE_SLUG if p['two'] else ramadan3d.STORE_SLUG
            self.assertIn(p['kind'], dict(store3d.kinds(slug)), p['key'])
            self.assertIn(p['kind'], ramadan3d.KIND_KEYS, p['key'])      # كلهم بيظهروا في صفحة رمضان
            self.assertTrue(p['for'] and set(p['for']) <= set(ramadan3d.AUDIENCE_KEYS))
            self.assertTrue(set(p['colors']) <= set(catalog_options.COLORS), p['key'])
            for tag in ('r', 'n') if p['two'] else ('r',):
                self.assertTrue((store3d.PHOTOS_DIR / f"{p['key']}-{tag}.webp").exists(), p['key'])

    def test_every_product_has_a_price(self):
        used = {p['key'].rsplit('-', 1)[0] for p in store3d.load_products()}
        self.assertEqual(used, set(store3d.PRICES))
        for family, prices in store3d.PRICES.items():
            if isinstance(prices, list):      # للشركات: ٦ شرايح نازلة
                self.assertEqual(len(prices), 6, family)
                self.assertEqual(prices, sorted(prices, reverse=True), family)
                prices = prices[-1]
            self.assertGreater(prices, 0, family)


@override_settings(ALLOWED_HOSTS=['*'], BASE_DOMAIN='mousstec.com')
class Store3dTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.storage = InMemoryStorage()
        for path in ('clients.store3d.storage_url', ):
            p = mock.patch(path, lambda name: f'/media/{name}' if name else '')
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch('clients.views.store3d_admin.default_storage', self.storage)
        p.start()
        self.addCleanup(p.stop)
        self.ramadan = CatalogStore.objects.create(slug=ramadan3d.STORE_SLUG, **ramadan3d.STORE)
        self.shop = CatalogStore.objects.create(slug=shop3d.STORE_SLUG, **shop3d.STORE)
        # أول الدفعات كفاية هنا (الملف كله بيتفحص في Store3dDataTests) — ٢٦٠٠ صورة في كل اختبار بتبطّأ السويت
        first = store3d.load_products()[:store3d.FIRST]
        p = mock.patch('clients.store3d.load_products', lambda: first)
        p.start()
        self.addCleanup(p.stop)
        store3d.seed(CatalogStore, CatalogItem, storage=self.storage)
        self.item = self.shop.items.get(options__key='cart-01')
        self.web = HttpClient(HTTP_ACCEPT_LANGUAGE='ar')
        self.c = HttpClient(HTTP_ACCEPT_LANGUAGE='ar')
        self.c.force_login(User.objects.create_user('store3d_owner', password='x', is_superuser=True, is_staff=True))

    def _shown(self, url):
        out = {}
        for n in (1, 2, 3):
            r = self.web.get(url, {'page': n})
            self.assertEqual(r.status_code, 200)
            out.update({i.options['key']: i.photo for i in r.context['page'].object_list})
        return out

    def test_each_page_shows_its_own_photo(self):
        normal, ramadan = self._shown('/3d/'), self._shown('/ramadan/')
        self.assertIn('cart-01-n', normal['cart-01'])
        self.assertIn('cart-01-r', ramadan['cart-01'])
        self.assertIn('lantern-01', ramadan)
        self.assertNotIn('lantern-01', normal)
        CatalogStore.objects.filter(pk=self.ramadan.pk).update(is_active=False)
        self.assertEqual(self.web.get('/ramadan/').status_code, 404)
        self.assertIn('cart-01', self._shown('/3d/'))

    def test_ramadan_is_first_in_the_printing_market(self):
        url = '/marketplace/catalog/printing/'
        r = self.web.get(url)
        html = r.content.decode()
        self.assertLess(html.index('id="ramadan"'), html.index('class="chips"'))
        strip = r.context['ramadan']
        self.assertEqual(len({i.options['kind'] for i in strip['items'][:5]}), 5)       # متنوع مش نوع واحد
        self.assertTrue(all('-r' in i.photo for i in strip['items']))
        self.assertNotContains(self.web.get(url, {'q': 'كارت'}), 'id="ramadan"')
        self.assertNotContains(self.web.get('/marketplace/catalog/automotive/'), 'id="ramadan"')
        CatalogStore.objects.filter(pk=self.ramadan.pk).update(is_active=False)
        self.assertNotContains(self.web.get(url), 'id="ramadan"')

    def test_item_page_has_both_photos(self):
        html = self.web.get(f'/marketplace/catalog/item/{self.item.item_code}/').content.decode()
        self.assertIn('cart-01-n', html)
        self.assertIn('cart-01-r', html)

    def test_customer_is_told_the_photo_is_a_render_until_a_real_one_is_uploaded(self):
        url, note = f'/marketplace/catalog/item/{self.item.item_code}/', 'الصور تصميم بالكمبيوتر'
        self.assertContains(self.web.get(url), note)
        self._post(self.item.pk, photo=_png())
        self.assertNotContains(self.web.get(url), note)

    def test_seed_again_changes_nothing(self):
        CatalogItem.objects.filter(pk=self.item.pk).update(title='من الأدمن', is_active=False)
        self.assertEqual(store3d.seed(CatalogStore, CatalogItem, storage=self.storage), (0, 0))
        self.item.refresh_from_db()
        self.assertEqual((self.item.title, self.item.is_active), ('من الأدمن', False))

    def test_new_design_revision_refreshes_our_photos_only(self):
        products = [dict(p, rev=p.get('rev', 1) + 1) if p['key'] in ('cart-01', 'cup-01') else p
                    for p in store3d.load_products()]
        old, old2 = self.item.image.name, self.item.options['image2']
        cup = self.shop.items.get(options__key='cup-01')
        self._post(cup.pk, photo=_png(), photo2=_png())      # الأدمن رفع صوره الحقيقية
        cup.refresh_from_db()
        mine = (cup.image.name, cup.options['image2'])
        CatalogItem.objects.filter(pk=self.item.pk).update(title='من الأدمن')
        with mock.patch('clients.store3d.load_products', lambda: products):
            self.assertEqual(store3d.seed(CatalogStore, CatalogItem, storage=self.storage), (0, 2))
            self.assertEqual(store3d.seed(CatalogStore, CatalogItem, storage=self.storage), (0, 0))
        self.item.refresh_from_db()
        cup.refresh_from_db()
        self.assertNotEqual((self.item.image.name, self.item.options['image2']), (old, old2))
        self.assertEqual(self.item.title, 'من الأدمن')
        self.assertEqual((cup.image.name, cup.options['image2']), mine)

    def test_price_shows_but_paying_waits_for_the_owner(self):
        """💰 المنتج اللي لسه ماتجرّبش: السعر ظاهر من غير سلة ولا دفع، لحد ما المالك يفتح الشراء."""
        page = f'/marketplace/catalog/item/{self.item.item_code}/'
        r = self.web.get(page)
        self.assertEqual([x['price'] for x in r.context['prices']['rows']], [store3d.PRICES['cart']])
        self.assertFalse(r.context['can_buy'])
        add = f'/marketplace/catalog/item/{self.item.item_code}/#buy'
        self.assertRedirects(self.web.post(reverse('catalog_cart_add', args=[self.item.item_code]), {'qty': 1}), add,
                             fetch_redirect_response=False)
        self.assertEqual(self.web.get('/ramadan/cart/').context['lines'], [])
        # تعديل السعر لوحده مابيفتحش الشراء
        self.c.post(URL + 'bulk/', {'ids': [self.item.pk], 'action': 'tiers', 'value': '1+ = 99'})
        self._post(self.item.pk)
        self.assertFalse(self.web.get(page).context['can_buy'])
        self.c.post(URL + 'bulk/', {'ids': [self.item.pk], 'action': 'sell_on'})
        self.assertTrue(self.web.get(page).context['can_buy'])
        store3d.seed(CatalogStore, CatalogItem, storage=self.storage)      # النشر مابيقفلوش تاني
        self.assertTrue(self.web.get(page).context['can_buy'])
        self.c.post(URL + 'bulk/', {'ids': [self.item.pk], 'action': 'sell_off'})
        self.assertFalse(self.web.get(page).context['can_buy'])

    def test_prices_reach_products_seeded_before_them_and_stay_removed(self):
        self.item.options.pop('prices')
        self.item.save(update_fields=['options'])
        store3d.seed(CatalogStore, CatalogItem, storage=self.storage)
        self.item.refresh_from_db()
        self.assertEqual(self.item.options['prices'], store3d.prices_for('cart-01'))
        # أول سعر اتزرع بيتحدّث، وفتح الشراء بيفضل
        self.item.options['prices'] = ramadan3d.by_qty(store3d._FIRST_PRICES['cart'])
        self.item.save(update_fields=['options'])
        store3d.seed(CatalogStore, CatalogItem, storage=self.storage)
        self.item.refresh_from_db()
        self.assertEqual(self.item.options['prices'], ramadan3d.one_price(store3d.PRICES['cart']))
        # سعر الأدمن بيفضل، واللي شاله مابيرجعش
        for value, tiers in (('1+ = 77', [[1, None, 77]]), ('', [])):
            self.c.post(URL + 'bulk/', {'ids': [self.item.pk], 'action': 'tiers', 'value': value})
            store3d.seed(CatalogStore, CatalogItem, storage=self.storage)
            self.item.refresh_from_db()
            self.assertEqual(self.item.options['prices']['tiers'], tiers)

    def test_owner_only(self):
        self.assertEqual(self.web.get(URL).status_code, 302)
        other = HttpClient()
        other.force_login(User.objects.create_user('store3d_other', password='x', is_staff=True))
        for path in ('', 'new/', 'export.csv', f'{self.item.pk}/'):
            self.assertEqual(other.get(URL + path).status_code, 403, path)
        for path in ('bulk/', f'{self.item.pk}/delete/', f'store/{self.shop.pk}/'):
            self.assertEqual(other.post(URL + path).status_code, 403, path)

    def test_list_filters_and_export(self):
        r = self.c.get(URL, {'kind': 'cups', 'photo': 'two', 'show': 'on', 'store': shop3d.STORE_SLUG, 'for': 'gifts'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['page'].object_list)
        self.assertTrue(all(i.options['kind'] == 'cups' for i in r.context['page'].object_list))
        one = self.c.get(URL, {'photo': 'one'}).context['page'].object_list
        self.assertIn('lantern-01', [i.options['key'] for i in one])
        self.assertFalse([i for i in one if 'image2' in i.options])
        CatalogItem.objects.filter(pk=self.item.pk).update(title='=1+1')
        body = self.c.get(URL + 'export.csv').content.decode()
        self.assertIn('cart-01', body)
        self.assertIn("'=1+1", body)      # مابتتنفّذش كمعادلة في Excel

    def _post(self, pk=None, **kw):
        data = {'store': self.shop.pk, 'title': 'اسم جديد', 'title_en': 'New', 'description': 'وصف', 'price_from': '75.50',
                'sort': '3', 'is_active': 'on', 'kind': 'stand', 'audience': ['gifts'], 'colors': ['red', 'gold'],
                'sizes': '١٠ سم | 10 cm\nكبير', 'unit': 'piece', 'tiers': '١-10 = 90\n11+ = 75'}
        data.update(kw)
        return self.c.post(f'{URL}{pk}/' if pk else f'{URL}new/', data)

    def test_edit_everything(self):
        before = self.item.image.name
        self.assertEqual(self._post(self.item.pk).status_code, 302)
        it = CatalogItem.objects.get(pk=self.item.pk)
        self.assertEqual((it.title, str(it.price_from), it.image.name), ('اسم جديد', '75.50', before))
        self.assertEqual((it.options['kind'], it.options['for'], it.options['colors'], it.options['key']),
                         ('stand', ['gifts'], ['red', 'gold'], 'cart-01'))
        self.assertEqual(it.options['sizes'], [['١٠ سم', '10 cm'], ['كبير', 'كبير']])
        self.assertIn('image2', it.options)
        self._post(self.item.pk, drop_photo2='on')
        self.assertNotIn('image2', CatalogItem.objects.get(pk=self.item.pk).options)
        self._post(self.item.pk, photo2=_png())
        self.assertIn('image2', CatalogItem.objects.get(pk=self.item.pk).options)

    def test_tier_prices_reach_the_customer_and_stay_removed(self):
        self._post(self.item.pk)
        page = f'/marketplace/catalog/item/{self.item.item_code}/'
        self.assertEqual([r['price'] for r in self.web.get(page).context['prices']['rows']], [90, 75])
        # سعر رمضان اللي اتشال من هنا مابيرجعش مع النشر اللي بعده
        ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
        key = self.ramadan.items.filter(options__kind='keychain').first()
        self.assertTrue(key.options['prices']['tiers'])
        self.c.post(URL + 'bulk/', {'ids': [key.pk], 'action': 'tiers', 'value': ''})
        ramadan3d.seed(CatalogStore, CatalogItem, photos=False)
        key.refresh_from_db()
        self.assertEqual(key.options['prices']['tiers'], [])
        self.c.post(URL + 'bulk/', {'ids': [key.pk], 'action': 'tiers', 'value': '1-5 = 80, 6+ = 70'})
        self.c.post(URL + 'bulk/', {'ids': [key.pk], 'action': 'tiers', 'value': '1-5 = 80, 9+ = 70'})     # فجوة ⇒ مرفوض
        key.refresh_from_db()
        self.assertEqual(key.options['prices']['tiers'], [[1, 5, 80], [6, None, 70]])

    def test_bad_input_is_refused(self):
        for bad in ('abc', '5-10 = 90', '1-10 = 90\n5+ = 80', '1+ = 90\n2-3 = 80', '10-1 = 90', '1+ = 0'):
            self.assertEqual(self._post(self.item.pk, tiers=bad).status_code, 200, bad)
        self.assertEqual(self._post(self.item.pk, price_from='-1').status_code, 200)
        self.assertEqual(self._post(self.item.pk, audience=[]).status_code, 200)
        self.assertEqual(self._post(self.item.pk, photo=SimpleUploadedFile('a.png', b'<html>')).status_code, 200)
        self.assertEqual(self._post().status_code, 200)       # منتج جديد من غير صورة
        self.item.refresh_from_db()
        self.assertNotEqual(self.item.title, 'اسم جديد')

    def test_add_then_delete_and_project_items_are_only_hidden(self):
        self.assertEqual(self._post(photo=_png(), photo2=_png('y.png')).status_code, 302)
        new = CatalogItem.objects.get(title='اسم جديد')
        self.assertTrue(new.options['key'].startswith('admin-'))
        self.assertTrue(new.image.name.endswith('.webp'))
        self.c.post(f'{URL}{new.pk}/delete/')
        self.assertFalse(CatalogItem.objects.filter(pk=new.pk).exists())
        self.c.post(f'{URL}{self.item.pk}/delete/')
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_active)

    def test_bulk(self):
        def bulk(**kw):
            return self.c.post(URL + 'bulk/', {'ids': [self.item.pk], **kw})
        bulk(action='hide')
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_active)
        self.assertGreater(self.shop.items.filter(is_active=True).count(), 5)
        bulk(action='price', value='120')
        bulk(action='price', value='abc')
        bulk(action='price', value='NaN')
        bulk(action='kind', value='toys')
        bulk(action='for_del', value='gifts')
        self.item.refresh_from_db()
        self.assertEqual(self.item.price_from, 120)
        self.assertEqual(self.item.options['kind'], 'toys')
        self.assertNotIn('gifts', self.item.options['for'])
        # كل نتيجة الفلتر، والرجوع مايطلعش بره الصفحة
        r = self.c.post(URL + 'bulk/', {'scope': 'all', 'kind': 'cups', 'action': 'hide', 'back': 'https://evil.example/'})
        self.assertRedirects(r, URL)
        self.assertFalse(CatalogItem.objects.filter(options__kind='cups', is_active=True).exists())
        self.assertTrue(CatalogItem.objects.filter(options__kind='table', is_active=True).exists())

    def test_store_switch_and_text(self):
        p = f's{self.ramadan.pk}'
        self.c.post(f'{URL}store/{self.ramadan.pk}/', {f'{p}-is_active': 'on', f'{p}-description': 'كلام جديد للصفحة'})
        self.assertContains(self.web.get('/ramadan/'), 'كلام جديد للصفحة')
        self.c.post(f'{URL}store/{self.ramadan.pk}/', {f'{p}-description': 'x'})
        self.assertEqual(self.web.get('/ramadan/').status_code, 404)
