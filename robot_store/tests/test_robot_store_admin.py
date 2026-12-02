"""
🛠️ إدارة متجر الروبوتات من السوبر أدمن (/superadmin/robots/):
* لصاحب المنصة بس (اللي مش داخل بيروح لتسجيل الدخول، والموظف العادي 403).
* زرار المتجر ظاهر في لوحة السوبر أدمن.
* إضافة روبوت بمميزاته وصوره، تعديل نصوص الصفحة، المميزات والأسئلة، وحالة الطلب + رسالة واتساب جاهزة.
"""
import shutil
import tempfile
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client as HttpClient, TestCase, override_settings

from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin
from robot_store.models import RobotCapability, RobotFAQ, RobotOrder, RobotProduct, RobotStoreSettings

_MEDIA = tempfile.mkdtemp(prefix='mt_robots_')
User = get_user_model()


def _png():
    from PIL import Image
    b = BytesIO()
    Image.new('RGB', (8, 8), (255, 184, 0)).save(b, 'PNG')
    return SimpleUploadedFile('r.png', b.getvalue(), content_type='image/png')


@override_settings(ALLOWED_HOSTS=['*'], MEDIA_ROOT=_MEDIA)
class RobotStoreAdminTests(_PublicDomainMixin, TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_MEDIA, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user('robots_owner', password='x', is_superuser=True, is_staff=True)
        self.c = HttpClient()
        self.c.force_login(self.owner)

    def test_owner_only(self):
        anon = HttpClient()
        self.assertIn('/secure-portal/login/', anon.get('/superadmin/robots/')['Location'])
        staff = User.objects.create_user('robots_staff', password='x', is_staff=True)
        sc = HttpClient()
        sc.force_login(staff)
        self.assertEqual(sc.get('/superadmin/robots/').status_code, 403)
        self.assertEqual(sc.post('/superadmin/robots/settings/', {}).status_code, 403)

    def test_dashboard_tabs_and_button(self):
        for tab in ('orders', 'products', 'caps', 'faq', 'settings'):
            self.assertEqual(self.c.get(f'/superadmin/robots/?tab={tab}').status_code, 200, tab)
        self.assertContains(self.c.get('/superadmin/robots/?tab=products'), 'موس المراسل')
        self.assertContains(self.c.get('/superadmin/'), '/superadmin/robots/')

    def test_add_product_with_caps_and_images(self):
        caps = list(RobotCapability.objects.order_by('pk')[:2])
        r = self.c.post('/superadmin/robots/products/new/', {
            'name': 'موس الكاشير', 'name_en': 'Mouss Cashier', 'slug': 'mouss-cashier',
            'tagline': 'بيحصّل ويقفل الوردية', 'description': 'روبوت للكاشير',
            'form_factor': 'robot', 'accent': '#3B82F6', 'status': 'available', 'billing': 'once',
            'price_egp': '30000', 'capabilities': [c.pk for c in caps], 'is_active': 'on', 'sort_order': '9',
            'hero_image': _png(), 'new_images': [_png(), _png()],
        })
        p = RobotProduct.objects.get(slug='mouss-cashier')
        self.assertRedirects(r, f'/superadmin/robots/products/{p.pk}/', fetch_redirect_response=False)
        self.assertEqual(set(p.capabilities.all()), set(caps))
        self.assertTrue(p.hero_image)
        self.assertEqual(p.images.count(), 2)
        page = HttpClient().get('/robots/mouss-cashier/').content.decode()
        self.assertIn('value="buy"', page)
        self.assertIn('30,000', page)
        # مسح صورة من المعرض
        im = p.images.first()
        data = {k: v for k, v in self.c.get(f'/superadmin/robots/products/{p.pk}/').context['form'].initial.items()
                if v not in (None, '') and k not in ('hero_image', 'capabilities')}
        data.update({'capabilities': [c.pk for c in caps], 'del_images': [im.pk], 'is_active': 'on'})
        self.c.post(f'/superadmin/robots/products/{p.pk}/', data)
        self.assertEqual(p.images.count(), 1)

    def test_product_actions(self):
        live = RobotProduct.objects.get(slug='mouss-live')
        self.c.post(f'/superadmin/robots/products/{live.pk}/action/', {'action': 'feature'})
        self.assertEqual(list(RobotProduct.objects.filter(is_featured=True).values_list('slug', flat=True)), ['mouss-live'])
        self.c.post(f'/superadmin/robots/products/{live.pk}/action/', {'action': 'up'})
        order = list(RobotProduct.objects.order_by('sort_order').values_list('slug', flat=True))
        self.assertLess(order.index('mouss-live'), order.index('mouss-stock'))
        RobotOrder.objects.create(product=live, kind='preorder', full_name='x', phone='0101', email='a@b.co')
        self.c.post(f'/superadmin/robots/products/{live.pk}/action/', {'action': 'delete'})
        live.refresh_from_db()
        self.assertFalse(live.is_active)      # عليه طلبات ⇒ اتخفى بس
        seller = RobotProduct.objects.get(slug='mouss-seller')
        self.c.post(f'/superadmin/robots/products/{seller.pk}/action/', {'action': 'delete'})
        self.assertFalse(RobotProduct.objects.filter(slug='mouss-seller').exists())

    def test_settings_caps_faq(self):
        form = self.c.get('/superadmin/robots/?tab=settings').context['settings_form']
        data = {k: v for k, v in form.initial.items() if v not in (None, '') and not isinstance(v, bool)
                and k not in ('id', 'og_image')}
        data.update({'hero_title': 'روبوتات لكل محل', 'show_faq': 'on', 'online_payment': 'on'})
        r = self.c.post('/superadmin/robots/settings/', data)
        self.assertEqual(r.status_code, 302)
        s = RobotStoreSettings.load()
        self.assertEqual(s.hero_title, 'روبوتات لكل محل')
        self.assertFalse(s.show_compare)       # مش متعلّم ⇒ اتقفل
        self.assertContains(HttpClient().get('/robots/'), 'روبوتات لكل محل')

        self.c.post('/superadmin/robots/caps/', {'cnew-name': 'بيحسب الخصم', 'cnew-icon': 'fas fa-percent',
                                                  'cnew-sort_order': '50'})
        cap = RobotCapability.objects.get(name='بيحسب الخصم')
        self.c.post('/superadmin/robots/caps/', {'pk': cap.pk, 'delete': '1'})
        self.assertFalse(RobotCapability.objects.filter(pk=cap.pk).exists())

        self.c.post('/superadmin/robots/faq/', {'fnew-question': 'فيه ضمان؟', 'fnew-answer': 'سنة.',
                                                 'fnew-sort_order': '9', 'fnew-is_active': 'on'})
        self.assertTrue(RobotFAQ.objects.filter(question='فيه ضمان؟').exists())

    def test_order_status_and_whatsapp(self):
        p = RobotProduct.objects.get(slug='mouss')
        o = RobotOrder.objects.create(product=p, kind='quote', full_name='منى علي', phone='01012345678',
                                      email='m@x.co', company='سلسلة', quantity=5)
        html = self.c.get('/superadmin/robots/').content.decode()
        self.assertIn('https://wa.me/201012345678?text=', html)
        self.c.post(f'/superadmin/robots/orders/{o.pk}/', {f'o{o.pk}-status': 'contacted',
                                                           f'o{o.pk}-admin_note': 'كلمتها الساعة 5'})
        o.refresh_from_db()
        self.assertEqual((o.status, o.admin_note), ('contacted', 'كلمتها الساعة 5'))
        self.assertContains(self.c.get('/superadmin/robots/?status=contacted'), 'منى علي')
        self.assertNotContains(self.c.get('/superadmin/robots/?status=paid'), 'منى علي')


@override_settings(ALLOWED_HOSTS=['*'], MEDIA_ROOT=_MEDIA)
class RobotStoreDesignTests(_PublicDomainMixin, TestCase):
    """🎨 تبويب الديزاين: الألوان والخط والكروت وترتيب الأقسام بتوصل للصفحة، والألوان غير المقروءة بتترفض."""

    def setUp(self):
        super().setUp()
        owner = User.objects.create_user('robots_designer', password='x', is_superuser=True, is_staff=True)
        self.c = HttpClient()
        self.c.force_login(owner)

    def _post(self, **kw):
        data = {'primary_color': '#14532D', 'brand_color': '#A3E635', 'bg_color': '#F0F5EE',
                'font': 'Cairo', 'corners': 'sharp', 'section_order': 'faq,business,lineup,compare,howto'}
        data.update(kw)
        return self.c.post('/superadmin/robots/design/', data)

    def test_design_reaches_the_store(self):
        self.assertContains(self.c.get('/superadmin/robots/?tab=design'), 'id="dzform"')
        r = self._post()
        self.assertEqual(r.status_code, 302)
        html = HttpClient().get('/robots/').content.decode()
        self.assertIn('--ink:#14532D', html)
        self.assertIn('--signal:#A3E635', html)
        self.assertIn('--plate:#F0F5EE', html)
        self.assertIn("--font:'Cairo'", html)
        self.assertIn('--r-btn:2px', html)
        self.assertIn('family=Cairo', html)
        # الترتيب: الأسئلة ثم الشركات ثم الروبوتات
        self.assertLess(html.index('id="faq"'), html.index('id="business"'))
        self.assertLess(html.index('id="business"'), html.index('id="lineup"'))
        # رجّع الأصلي
        self.c.post('/superadmin/robots/design/', {'reset': '1'})
        s = RobotStoreSettings.load()
        self.assertEqual((s.primary_color, s.font, s.corners), ('#1E2A57', 'Readex Pro', 'round'))
        self.assertEqual(s.sections, ['lineup', 'video', 'reviews', 'calc', 'trust', 'compare', 'howto', 'business',
                                      'faq'])

    def test_unreadable_colours_are_refused(self):
        for kw, msg in (({'primary_color': '#FFE08A'}, 'فاتح'),            # أساسي فاتح
                        ({'bg_color': '#1F2937'}, 'الخلفية لازم تبقى فاتحة'),
                        ({'brand_color': '#1A4D2E'}, 'قريب من اللون الأساسي'),
                        ({'primary_color': 'green'}, '#1E2A57')):
            r = self._post(**kw)
            self.assertEqual(r.status_code, 400, kw)
            self.assertContains(r, msg, status_code=400)
        self.assertEqual(RobotStoreSettings.load().primary_color, '#1E2A57')

    def test_presets_and_partial_order(self):
        from robot_store.admin_views import _design_ctx
        from robot_store.forms import DesignForm
        s = RobotStoreSettings.load()
        for name, ink, brand, bg in _design_ctx(s)['presets']:
            f = DesignForm({'primary_color': ink, 'brand_color': brand, 'bg_color': bg, 'font': 'Tajawal',
                            'corners': 'soft', 'section_order': 'compare'}, instance=s)
            self.assertTrue(f.is_valid(), (name, f.errors))
            self.assertEqual(f.cleaned_data['section_order'],
                             'compare,lineup,video,reviews,calc,trust,howto,business,faq')

    def test_css_values_cannot_break_out(self):
        s = RobotStoreSettings.load()
        RobotStoreSettings.objects.filter(pk=s.pk).update(primary_color='#1;}</s', font="x'}</style><b>")
        r = HttpClient().get('/robots/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertNotIn('</s;', html)
        self.assertNotIn("x'}", html)
        self.assertIn('--ink:#1E2A57', html)           # رجع للأصلي
        self.assertIn("--font:'Readex Pro'", html)
