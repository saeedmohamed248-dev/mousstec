"""
🎛️ صاحب المنصة بيتحكم في صفحة الروبوت كلها من السوبر أدمن (/superadmin/robots/):
* آراء العملاء (إضافة بصورة وتقييم، إخفاء، مسح) بتظهر في المتجر — ومن غير آراء القسم مابيظهرش.
* عناوين حسب الإعلان: /robots/?for=parts بيعرض عنوان القطاع، والمفتاح الغلط بيرجّع العنوان العادي.
* الفيديو والضمان والحاسبة بيظهروا بس لما يتفعّلوا، والحاسبة بتحسب تكلفة موس صح.
* زرار التجربة الأول، الإيميل الإجباري، وزرار الموبايل الثابت — كلهم من الإعدادات.
"""
import shutil
import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client as HttpClient, TestCase, override_settings

from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin
from robot_store.models import RobotAudience, RobotOrder, RobotProduct, RobotStoreSettings, RobotTestimonial
from robot_store.tests.test_robot_store_admin import _png
from robot_store.views import _calc_cost

_MEDIA = tempfile.mkdtemp(prefix='mt_robots_ctl_')
User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'], MEDIA_ROOT=_MEDIA)
class RobotAdminControlsTests(_PublicDomainMixin, TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()
        owner = User.objects.create_user('robots_ctl', password='x', is_superuser=True, is_staff=True)
        self.c = HttpClient()
        self.c.force_login(owner)
        self.web = HttpClient()

    def _set(self, **kw):
        RobotStoreSettings.load()
        RobotStoreSettings.objects.filter(pk=1).update(**kw)

    def test_new_tabs_open(self):
        for tab in ('reviews', 'audiences', 'settings', 'design'):
            self.assertEqual(self.c.get(f'/superadmin/robots/?tab={tab}').status_code, 200, tab)
        html = self.c.get('/superadmin/robots/?tab=settings').content.decode()
        for name in ('hero_trial_first', 'require_email', 'show_mobile_bar', 'video_url', 'trust_points',
                     'calc_salary', 'show_reviews'):
            self.assertIn(f'name="{name}"', html, name)
        design = self.c.get('/superadmin/robots/?tab=design').content.decode()
        for key in ('video', 'reviews', 'calc', 'trust'):
            self.assertIn(key, design)

    def test_reviews_from_admin_reach_the_store(self):
        self.assertNotContains(self.web.get('/robots/'), 'id="reviews"')     # مفيش آراء ⇒ مفيش قسم
        r = self.c.post('/superadmin/robots/reviews/', {
            'rnew-name': 'أحمد سمير', 'rnew-shop': 'سمير أوتو', 'rnew-city': 'مدينة نصر',
            'rnew-quote': 'موس بيرد على الزباين وأنا في المخزن', 'rnew-rating': '5', 'rnew-sort_order': '1',
            'rnew-is_active': 'on', 'rnew-photo': _png()})
        self.assertEqual(r.status_code, 302)
        rev = RobotTestimonial.objects.get()
        self.assertTrue(rev.photo)
        html = self.web.get('/robots/').content.decode()
        self.assertIn('id="reviews"', html)
        self.assertIn('موس بيرد على الزباين وأنا في المخزن', html)
        self.assertIn('★★★★★', html)
        # تقييم غلط ولينك مش يوتيوب بيترفضوا
        self.c.post('/superadmin/robots/reviews/', {'rnew-name': 'س', 'rnew-quote': 'x', 'rnew-rating': '9',
                                                    'rnew-sort_order': '0'})
        self.c.post('/superadmin/robots/reviews/', {'rnew-name': 'س', 'rnew-quote': 'x', 'rnew-rating': '4',
                                                    'rnew-sort_order': '0', 'rnew-video_url': 'https://x.com/v'})
        self.assertEqual(RobotTestimonial.objects.count(), 1)
        # القسم بيتقفل من الإعدادات
        self._set(show_reviews=False)
        self.assertNotContains(self.web.get('/robots/'), 'id="reviews"')
        self._set(show_reviews=True)
        self.c.post('/superadmin/robots/reviews/', {'pk': rev.pk, 'delete': '1'})
        self.assertFalse(RobotTestimonial.objects.exists())

    def test_ad_link_shows_the_sector_headline(self):
        self.c.post('/superadmin/robots/audiences/', {
            'unew-key': 'Parts', 'unew-label': 'قطع غيار', 'unew-hero_title': 'موس بيرد على زباين محل قطع الغيار',
            'unew-hero_lede': 'بالسعر من المخزون', 'unew-is_active': 'on'})
        a = RobotAudience.objects.get()
        self.assertEqual(a.key, 'parts')
        self.assertContains(self.c.get('/superadmin/robots/?tab=audiences'), '/robots/?for=parts')
        self.assertContains(self.web.get('/robots/?for=parts'), 'موس بيرد على زباين محل قطع الغيار')
        normal = RobotStoreSettings.load().hero_title
        self.assertContains(self.web.get('/robots/?for=nothing'), normal)
        RobotAudience.objects.update(is_active=False)
        self.assertNotContains(self.web.get('/robots/?for=parts'), 'موس بيرد على زباين محل قطع الغيار')

    def test_video_trust_calc_follow_settings(self):
        html = self.web.get('/robots/').content.decode()
        for sec in ('id="video"', 'id="trust"', 'id="calc"'):
            self.assertNotIn(sec, html)                                     # مقفولين في الأول
        r = self.c.get('/superadmin/robots/?tab=settings')
        data = {k: v for k, v in r.context['settings_form'].initial.items()
                if v not in (None, '') and not isinstance(v, bool) and k not in ('id', 'og_image')}
        data.update({'show_video': 'on', 'video_url': 'https://youtube.com/shorts/abcdefghijk',
                     'show_trust': 'on', 'trust_points': 'ضمان سنة: على الروبوت\nتركيب: في محلك',
                     'show_calc': 'on', 'calc_robot_monthly': '1500', 'calc_salary': '8000',
                     'show_reviews': 'on', 'online_payment': 'on', 'demo_enabled': 'on'})
        self.assertEqual(self.c.post('/superadmin/robots/settings/', data).status_code, 302)
        html = self.web.get('/robots/').content.decode()
        self.assertIn('youtube-nocookie.com/embed/abcdefghijk', html)
        self.assertIn('ضمان سنة', html)
        self.assertIn('data-cost="1500"', html)
        self.assertIn('value="8000"', html)
        # لينك مش يوتيوب بيترفض
        data['video_url'] = 'https://example.com/video'
        self.c.post('/superadmin/robots/settings/', data)
        self.assertEqual(RobotStoreSettings.load().video_url, 'https://youtube.com/shorts/abcdefghijk')

    def test_calc_cost_from_robot_when_not_set(self):
        s = RobotStoreSettings.load()
        s.calc_robot_monthly, s.calc_months = None, 24
        p = RobotProduct(price_egp=Decimal('48000'), monthly_egp=Decimal('500'))
        self.assertEqual(_calc_cost(s, p), 2500)                            # 500 + 48000 ÷ 24
        s.calc_robot_monthly = Decimal('1200')
        self.assertEqual(_calc_cost(s, p), 1200)
        s.calc_robot_monthly = None
        self.assertEqual(_calc_cost(s, None), 0)

    def test_trial_button_email_and_mobile_bar_switches(self):
        RobotProduct.objects.filter(slug='mouss').update(has_builder=True, is_featured=True)
        self._set(demo_enabled=True, hero_trial_first=True, hero_trial_cta='جرّبه بصوتك')
        self.assertContains(self.web.get('/robots/'), 'جرّبه بصوتك')
        self._set(hero_trial_first=False)
        self.assertNotContains(self.web.get('/robots/'), 'جرّبه بصوتك')

        self.assertContains(self.web.get('/robots/mouss/'), 'class="mbar"')
        self._set(show_mobile_bar=False)
        self.assertNotContains(self.web.get('/robots/mouss/'), 'class="mbar"')

        form = {'full_name': 'سعيد محمد', 'phone': '01012345678', 'city': 'القاهرة', 'quantity': '1',
                'kind': 'quote', 'company': 'محل X', 'email': ''}
        self._set(require_email=True)
        r = self.web.post('/robots/mouss/order/', form)
        self.assertContains(r, 'اكتب إيميلك', status_code=400)
        self.assertFalse(RobotOrder.objects.exists())
        self._set(require_email=False)
        self.assertEqual(self.web.post('/robots/mouss/order/', form).status_code, 302)
        self.assertEqual(RobotOrder.objects.count(), 1)
