"""
📣 صفحة الروبوتات جاهزة للإعلانات (مراجعة قبل الحملة):
* لينك الإعلان يحدد اللغة (?lang=ar / ?lang=en) وبتفضل محفوظة، وزرار اللغة مايرجّعهاش للّينك.
* إشعار طلب الروبوت لصاحب المنصة بيفتح الطلب في السوبر أدمن — مش مصيدة البوتات (/admin/ = 403).
* شريط الصور الصغيرة مايوسّعش صفحة الروبوت على الموبايل.
* سطر «الدفع بالكارت عن طريق Paymob» مايظهرش لطلب مفيهوش دفع.
"""
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client as HttpClient, TestCase, override_settings

from clients.tests.test_printing_customer_flow import _TenantDomainMixin
from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin
from robot_store.models import RobotOrder, RobotProduct, RobotStoreSettings


@override_settings(OWNER_NOTIFY_SYNC=True, CATALOG_NOTIFY_EMAIL='owner@mousstec.test',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RobotPageAdsReadyTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.c = HttpClient(HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9')   # موبايل لغته إنجليزي

    def test_ad_link_picks_the_language_and_it_sticks(self):
        self.assertContains(self.c.get('/robots/'), 'Pre-order Mouss')          # من غير ?lang ⇒ لغة الموبايل
        r = self.c.get('/robots/?lang=ar')
        self.assertContains(r, 'dir="rtl"')
        self.assertContains(r, 'احجز موس')
        self.assertEqual(r.cookies['django_language'].value, 'ar')
        self.assertContains(self.c.get('/robots/mouss/'), 'dir="rtl"')          # الصفحة اللي بعدها لسه عربي
        self.assertContains(self.c.get('/robots/try/?product=mouss'), 'dir="rtl"')
        # زرار «English» يرجع لنفس الصفحة من غير ?lang=ar (وإلا يقلبها عربي تاني)
        self.assertContains(r, 'name="next" value="/robots/"')
        r = self.c.get('/robots/mouss/?lang=ar&mode=quote')
        self.assertContains(r, 'name="next" value="/robots/mouss/?mode=quote"')
        en = self.c.get('/robots/mouss/?lang=en')
        self.assertContains(en, 'dir="ltr"')
        self.assertEqual(self.c.get('/robots/?lang=xx').status_code, 200)        # قيمة غلط ⇒ تتجاهل

    def test_owner_notification_opens_the_order_in_superadmin(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.c.post('/robots/mouss/order/', {'kind': 'preorder', 'full_name': 'سعيد محمد',
                                                 'phone': '01012345678', 'email': '', 'quantity': '1'})
        o = RobotOrder.objects.get()
        owner = [m for m in mail.outbox if 'owner@mousstec.test' in m.to]
        self.assertEqual(len(owner), 1)
        self.assertIn(f'/superadmin/robots/?tab=orders#order-{o.pk}', owner[0].body)
        self.assertNotIn('/admin/robot_store/', owner[0].body)

    def test_thumbnails_do_not_widen_the_page_on_mobile(self):
        self.assertContains(self.c.get('/robots/mouss/?lang=ar'), '.top-grid>*,.detail>*{min-width:0}')

    def test_paymob_line_only_when_something_is_paid(self):
        RobotStoreSettings.objects.update(online_payment=True, deposit_percent=0)
        RobotProduct.objects.filter(slug='mouss').update(deposit_egp=0, price_egp=0)
        self.assertNotContains(self.c.get('/robots/mouss/?lang=ar'), 'الدفع بالكارت عن طريق Paymob')
        self.assertNotContains(self.c.get('/robots/mouss-mini/?lang=ar'), 'الدفع بالكارت عن طريق Paymob')
        RobotProduct.objects.filter(slug='mouss').update(deposit_egp=500)
        self.assertContains(self.c.get('/robots/mouss/?lang=ar'), 'الدفع بالكارت عن طريق Paymob')


@override_settings(ALLOWED_HOSTS=['*'])
class OrderRowAnchorTests(_PublicDomainMixin, TestCase):
    def test_each_order_row_has_its_anchor(self):
        owner = get_user_model().objects.create_user('robots_owner2', password='x', is_superuser=True, is_staff=True)
        c = HttpClient()
        c.force_login(owner)
        o = RobotOrder.objects.create(product=RobotProduct.objects.get(slug='mouss'), kind='preorder',
                                      full_name='عميل', phone='01012345678')
        r = c.get('/superadmin/robots/?tab=orders')
        self.assertContains(r, f'<tr id="order-{o.pk}">')
