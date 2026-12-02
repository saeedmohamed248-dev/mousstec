"""
🛠️ «ابني موس بتاعك» + 🧪 «جرّب موس»:
* الحسبة: سعر الروبوت + الديزاين، الاشتراك = الأساسي + الإضافات، والعربون نسبة من السوبر أدمن.
* الطلب بيتسجّل بالديزاين والإضافات والحسبة، والعربون بيروح لـ Paymob.
* التجربة: كود على الإيميل، مرة لكل إيميل في اليوم، والأسئلة والوقت محدودين، وبالإضافات اللي اختارها بس.
* المخ نفسه في المحل التجريبي بيرد بصفة زبون من بياناته.
* السوبر أدمن: أسعار الإضافات، الديزاينات، واشتراكات المحلات (والروبوت بيقراها على طول).
"""
import time
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from clients.tests.test_printing_customer_flow import _TenantDomainMixin
from robot_store.models import (RobotAddon, RobotDesign, RobotEntitlement, RobotOrder, RobotProduct,
                                RobotStoreSettings, RobotTrial)
from robot_store.services import quote


@override_settings(OWNER_NOTIFY_SYNC=True, CATALOG_NOTIFY_EMAIL='owner@mousstec.test',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class BuilderTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.c = HttpClient()
        self.p = RobotProduct.objects.get(slug='mouss')
        self.p.price_egp, self.p.monthly_egp = Decimal('60000'), Decimal('1500')
        self.p.save()
        RobotAddon.objects.filter(key='workshop').update(monthly_egp=Decimal('500'))
        RobotAddon.objects.filter(key='live').update(monthly_egp=Decimal('300'))
        self.gold = RobotDesign.objects.create(name='موس الذهبي', price_egp=Decimal('4000'), sort_order=2)

    def test_quote(self):
        s = RobotStoreSettings.load()
        q = quote(self.p, 'preorder', 2, self.gold, ['workshop', 'live'], settings=s)
        self.assertEqual(q['hardware'], Decimal('64000'))
        self.assertEqual(q['monthly'], Decimal('2300'))
        self.assertEqual(q['pay_now'], Decimal('6400'))              # 5% × 64,000 × 2
        s.deposit_percent = 20
        self.assertEqual(quote(self.p, 'preorder', 1, None, [], settings=s)['pay_now'], Decimal('12000'))
        self.assertEqual(quote(self.p, 'quote', 5, self.gold, [], settings=s)['pay_now'], Decimal('0'))

    def test_builder_on_the_product_page(self):
        html = self.c.get(f'/robots/mouss/?design={self.gold.pk}&addons=workshop').content.decode()
        for s in ('id="build"', 'الورشة', 'لايف فيسبوك', 'الونس', 'موس الذهبي', '+4,000', 'جرّب موس دلوقتي',
                  'name="design" value="%d"' % self.gold.pk, 'name="addons" value="workshop"'):
            self.assertIn(s, html)
        self.assertIn('data-price="60000', html)

    def test_order_saves_the_build_and_pays_the_deposit(self):
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/d') as pay:
            r = self.c.post('/robots/mouss/order/', {
                'kind': 'preorder', 'full_name': 'سعيد محمد', 'phone': '01012345678', 'email': 'b@example.com',
                'quantity': '1', 'design': str(self.gold.pk), 'addons': 'workshop,live,nope'})
        self.assertEqual(r['Location'], 'https://pay.test/d')
        o = RobotOrder.objects.get()
        self.assertEqual((o.design, o.addons, o.hardware_egp, o.monthly_egp, o.amount_egp),
                         (self.gold, 'workshop,live', Decimal('64000'), Decimal('2300'), Decimal('3200')))
        self.assertEqual(pay.call_args.kwargs['amount_egp'], Decimal('3200'))

    def test_thanks_page_shows_build_and_delivery(self):
        o = RobotOrder.objects.create(product=self.p, kind='preorder', full_name='x', phone='0101', email='a@b.co',
                                      design=self.gold, addons='workshop', monthly_egp=Decimal('2000'))
        html = self.c.get(f'/robots/order/{o.code}/').content.decode()
        for s in ('موس الذهبي', 'الورشة', '2,000', 'هيوصلك خلال'):
            self.assertIn(s, html)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class TrialTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.c = HttpClient()
        p = mock.patch('robot_store.demo._demo_ready', return_value=True)
        p.start()
        self.addCleanup(p.stop)

    INFO = {'full_name': 'أحمد علي', 'phone': '٠١٠ ١٢٣٤ ٥٦٧٨', 'shop': 'محل النور', 'company': '',
            'field': 'قطع غيار سيارات', 'city': 'القاهرة', 'address': '10 شارع التحرير'}

    def _start(self, email='t@example.com', addons='workshop'):
        self.assertTrue(self.c.post('/robots/try/code/', {'email': email, **self.INFO}).json()['ok'])
        code = mail.outbox[-1].body.split(': ')[1][:6]
        return self.c.post('/robots/try/start/', {'email': email, 'code': code, 'addons': addons,
                                                  'product': 'mouss'})

    def test_trial_flow_and_limits(self):
        self.assertContains(self.c.get('/robots/try/?product=mouss&addons=workshop'), 'جرّب موس دلوقتي')
        self.assertEqual(self.c.post('/robots/try/ask/', {'text': 'عندك فلتر؟'}).status_code, 403)   # من غير تجربة
        bad = self.c.post('/robots/try/start/', {'email': 't@example.com', 'code': '000000'})
        self.assertEqual(bad.status_code, 400)
        r = self._start()
        self.assertEqual(r.json()['questions'], 10)
        with mock.patch('robot_store.demo._brain', return_value='أيوه، فلتر زيت موجود.') as brain:
            j = self.c.post('/robots/try/ask/', {'text': 'عندك فلتر زيت؟'}).json()
        self.assertEqual((j['reply'], j['questions']), ('أيوه، فلتر زيت موجود.', 9))
        self.assertEqual(brain.call_args.args[2], ['workshop'])        # بالإضافات اللي اختارها بس
        t = RobotTrial.objects.get()
        self.assertEqual((t.email, t.questions), ('t@example.com', 1))
        # الأسئلة خلصت
        RobotTrial.objects.filter(pk=t.pk).update(questions=10)
        self.assertTrue(self.c.post('/robots/try/ask/', {'text': 'تاني'}).json().get('done'))
        # الوقت خلص
        RobotTrial.objects.filter(pk=t.pk).update(questions=0, started_at=timezone.now() - timedelta(minutes=10))
        self.assertTrue(self.c.post('/robots/try/ask/', {'text': 'تاني'}).json().get('done'))
        # مرة لكل إيميل في اليوم
        other = HttpClient()
        self.c = other
        self.assertEqual(self._start().status_code, 429)

    def test_wrong_codes_burn_the_code(self):
        """🔒 الكود ٦ أرقام ومكانش ليه حد محاولات."""
        self.assertTrue(self.c.post('/robots/try/code/', {'email': 'g@example.com', **self.INFO}).json()['ok'])
        code = mail.outbox[-1].body.split(': ')[1][:6]
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            self.assertEqual(self.c.post('/robots/try/start/', {'email': 'g@example.com', 'code': wrong}).status_code, 400)
        r = self.c.post('/robots/try/start/', {'email': 'g@example.com', 'code': code, 'product': 'mouss'})
        self.assertEqual(r.status_code, 400)                    # حتى الكود الصح اتحرق
        self.assertFalse(RobotTrial.objects.exists())

    def test_the_visitors_details_come_first_and_are_kept(self):
        r = self.c.post('/robots/try/code/', {'email': 'n@example.com', **self.INFO, 'phone': '123'})
        self.assertEqual((r.status_code, r.json()['error']), (400, 'اكتب رقم موبايل صحيح.'))
        r = self.c.post('/robots/try/code/', {'email': 'n@example.com', **self.INFO, 'address': ''})
        self.assertEqual(r.json()['error'], 'اكتب عنوان المحل.')
        self.assertFalse(mail.outbox)
        self._start(email='n@example.com')
        t = RobotTrial.objects.get()
        self.assertEqual((t.full_name, t.phone, t.shop, t.field, t.city, t.address, t.tester),
                         ('أحمد علي', '01012345678', 'محل النور', 'قطع غيار سيارات', 'القاهرة', '10 شارع التحرير', False))

    def test_the_owners_email_tries_without_a_code_again_and_again(self):
        """🧪 إيميل التجربة الداخلية: من غير كود ولا بيانات ولا حد في اليوم، وساعة كاملة."""
        for _ in range(4):
            j = self.c.post('/robots/try/code/', {'email': 'SaeedMohamed248@gmail.com '}).json()
            self.assertTrue(j['started'])
            self.assertEqual((j['seconds'], j['questions']), (3600, 500))
        self.assertFalse(mail.outbox)
        self.assertEqual(RobotTrial.objects.filter(tester=True).count(), 4)
        self._start(email='v@example.com')                            # مابتاكلش من حد الجهاز للناس
        self.assertEqual(RobotTrial.objects.filter(tester=False).count(), 1)

    def test_demo_off(self):
        with mock.patch('robot_store.demo._demo_ready', return_value=False):
            self.assertEqual(self.c.post('/robots/try/code/', {'email': 'x@example.com'}).status_code, 503)
            self.assertContains(self.c.get('/robots/try/'), 'مش متاحة')


@override_settings(ALLOWED_HOSTS=['*'])
class PlansAdminTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        owner = get_user_model().objects.create_user('plans_owner', password='x', is_superuser=True, is_staff=True)
        self.c = HttpClient()
        self.c.force_login(owner)

    def test_tabs_render(self):
        for tab in ('plans', 'subs', 'trials'):
            self.assertEqual(self.c.get(f'/superadmin/robots/?tab={tab}').status_code, 200, tab)

    def test_addon_price_design_and_subscription(self):
        a = RobotAddon.objects.get(key='live')
        self.c.post('/superadmin/robots/addons/', {'pk': a.pk, f'a{a.pk}-name': 'لايف', f'a{a.pk}-icon': 'fab fa-facebook',
                                                   f'a{a.pk}-monthly_egp': '350', f'a{a.pk}-sort_order': '2',
                                                   f'a{a.pk}-is_active': 'on'})
        a.refresh_from_db()
        self.assertEqual((a.name, a.monthly_egp), ('لايف', Decimal('350')))
        self.c.post('/superadmin/robots/addons/', {'pk': a.pk, 'delete': '1'})
        self.assertTrue(RobotAddon.objects.filter(pk=a.pk).exists())      # الإضافات مابتتمسحش
        self.c.post('/superadmin/robots/designs/', {'dnew-name': 'موس الفضي', 'dnew-price_egp': '2500',
                                                    'dnew-accent': '#3B82F6', 'dnew-sort_order': '3',
                                                    'dnew-is_active': 'on'})
        self.assertTrue(RobotDesign.objects.filter(name='موس الفضي', price_egp=Decimal('2500')).exists())
        from clients.models import Client
        from robot import entitlements
        tenant = Client(schema_name='robotshop', name='محل موس')
        tenant.auto_create_schema = False                              # صف بس — من غير schema
        tenant.save()
        entitlements.skills_for(tenant.schema_name)                   # في الكاش: كله مفتوح
        self.c.post('/superadmin/robots/subs/', {'enew-tenant': tenant.pk, 'enew-workshop': 'on'})
        e = RobotEntitlement.objects.get(tenant=tenant)
        self.assertEqual((e.workshop, e.live, e.companion), (True, False, False))
        self.assertEqual(entitlements.skills_for(tenant.schema_name),   # اتطبق على طول (الكاش اتمسح)
                         {'workshop': True, 'live': False, 'companion': False})
        self.assertContains(self.c.get('/superadmin/robots/?tab=subs'), tenant.schema_name)


class DemoRepliesFitTheWebTests(SimpleTestCase):
    """🐛 من تجربة الموقع: الزائر اتسأل عن «الرقم السري بتاع صفحة الكاشير» (وفضل يتسأل)، واتقاله
    «البوردة دي مبتشغّلش صوت»."""

    def test_a_pin_question_becomes_what_the_demo_can_do(self):
        from robot_store import demo
        with mock.patch('robot.wizard._end') as end:
            said = demo._for_the_web('تمام. قولي الرقم السري بتاعك الأول (بتاع صفحة الكاشير)؟', 'dev')
        end.assert_called_once_with('dev')
        self.assertEqual(said, demo.DEMO_STAFF_ONLY)

    def test_no_speakers_is_said_for_a_visitor(self):
        from robot import assistant
        from robot_store import demo
        self.assertEqual(demo._for_the_web(assistant.NO_SPEAKERS, 'dev'), demo.DEMO_NO_SOUND)
        self.assertEqual(demo._for_the_web('عندي فلتر زيت بـ 450', 'dev'), 'عندي فلتر زيت بـ 450')
