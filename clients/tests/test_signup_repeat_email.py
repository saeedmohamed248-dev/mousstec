# -*- coding: utf-8 -*-
"""🔁 التسجيل التاني بنفس الإيميل: محل واحد بس، ورد واحد في الحالتين.

🐛 السلوك القديم: أي خطأ فيه «already exists» أو «unique constraint» كان بيتفسّر
كأنه تعارض في اسم المحل ⇒ صوفكس عشوائي + إعادة محاولة ١٠ مرات. يعني اللي
بيسجّل تاني بنفس الإيميل كان بيتبني له محل تاني بدل ما يتقاله إن عنده حساب.
(٣ إيميلات عندها محلين في الداتا الحقيقية، وده اللي المسح كشفه.)

القواعد اللي الاختبارات دي بتقفلها:
1. تسجيل جديد ⇒ محل واحد.
2. تسجيل تاني بنفس الإيميل ⇒ مفيش محل تاني، ومفيش لمس للمحل القديم.
3. الرد على التسجيلين واحد بالحرف ⇒ الفورم مايبقاش أداة يعرف بيها حد مين عنده حساب.
4. إيميل واحد بس، على العنوان اللي اتكتب، وفيه رابط دخول المحل الموجود.
5. المحلات المكررة القديمة (اللي في الداتا) مابتتلمسش: مفيش دمج ومفيش مسح.
"""
import os
import re
from unittest import mock

from django.core import mail
from django.db import connection
from django.test import Client as HttpClient, override_settings

from clients.models import Client, Domain, TenantSubscription
from inventory.tests.base import ERPTenantTestCase

FORM = {
    'company_name': 'محل التكرار',
    'industry': 'automotive',
    'business_type': 'service_center',
    'full_name': 'سعيد محمد',
    'email': 'repeat@example.com',
    'phone': '01000000000',
    'password': 'Str0ng#Pass2026',
    'website_url_honeypot': '',
    'subdomain': 'repeat-shop',
}


def _html(response):
    """نص الرد بعد شيل توكن الـ CSRF (بيختلف لكل جلسة، ومش جزء من الرد)."""
    body = response.content.decode('utf-8', 'replace')
    return re.sub(r'name="csrfmiddlewaretoken" value="[^"]*"', '', body)


@override_settings(ALLOWED_HOSTS=['*'],
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RepeatSignupTests(ERPTenantTestCase):
    EMAILS = ('repeat@example.com', 'collide@example.com', 'dup@example.com')

    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {'BASE_DOMAIN': 'test.com'})
        self.env.start()
        self.c = HttpClient()
        connection.set_schema_to_public()
        mail.outbox.clear()
        # الكاش في الاختبارات على نفس Redis الإنتاج وبمفتاح مبدوء باسم السكيمة،
        # فعدّاد ٥ تسجيلات/ساعة لنفس الجهاز بيتجمّع بين الاختبارات ويقفل التسجيل.
        # الحد نفسه مش موضوع الاختبار ده — بنقفله.
        self._throttle = mock.patch('clients.views.auth_views._throttle',
                                    return_value=(False, 0))
        self._throttle.start()

    def tearDown(self):
        connection.set_schema_to_public()
        for t in Client.all_objects.filter(email__in=self.EMAILS):
            TenantSubscription.objects.filter(tenant=t).delete()
            Domain.objects.filter(tenant=t).delete()
            try:
                t.delete(force_drop=True)
            except Exception:          # صفوف اختبار من غير schema (auto_create_schema=False)
                Client.all_objects.filter(pk=t.pk).delete()
        self._throttle.stop()
        self.env.stop()
        connection.set_tenant(self.tenant)
        super().tearDown()

    # ── helpers ────────────────────────────────────────────────────────
    def _post(self, **over):
        from django.core.cache import cache
        cache.delete('signup_ip:127.0.0.1')      # حد ٥ تسجيلات/ساعة لنفس الجهاز
        payload = dict(FORM)
        payload.update(over)
        return self.c.post('/connect/signup/', payload, HTTP_HOST=self.domain.domain)

    def _first_signup(self, **over):
        """تسجيل أول — بنقفل إيميل التفعيل عشان الخلفية ما تزاحمش صندوق البريد."""
        with mock.patch('clients.services.email_verification.send_verification_email',
                        return_value=True):
            resp = self._post(**over)
        connection.set_schema_to_public()
        return resp

    def _live_clients(self, email='repeat@example.com'):
        connection.set_schema_to_public()
        return Client.all_objects.filter(email=email, is_deleted=False)

    # ── 1. المسار الطبيعي ──────────────────────────────────────────────
    def test_first_signup_creates_one_workspace(self):
        resp = self._first_signup()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._live_clients().count(), 1)
        self.assertTrue(Domain.objects.filter(domain='repeat-shop.test.com').exists())
        # ✅ قرار سعيد (٢٥ ديسمبر): المحل الجديد بياخد صفحة «تم التأسيس» ويدخل على طول —
        #    مش الصفحة المحايدة (دي للإيميل اللي عنده محل بس).
        body = _html(resp)
        self.assertNotIn('بعتنالك لينك على إيميلك', body)
        self.assertIn('repeat-shop.test.com', body)

    # ── 2 + 3. التسجيل التاني: مفيش محل تاني، والرد زي الأول ───────────
    def test_repeat_signup_creates_no_second_workspace(self):
        self._first_signup()
        self._post()
        self.assertEqual(self._live_clients().count(), 1,
                         'التسجيل التاني عمل محل تاني بدل ما يوقف')
        # ولا حتى سكيمة بصوفكس (repeat_shop_ab12)
        self.assertFalse(
            self._live_clients().filter(schema_name__startswith='repeat_shop_').exists(),
            'اتعملت سكيمة بصوفكس للتسجيل المكرر')

    def test_repeat_signup_shows_the_neutral_page_without_the_existing_shop(self):
        self._first_signup()
        body = _html(self._post())
        self.assertIn('بعتنالك لينك على إيميلك', body)
        # ولا رابط المحل الموجود ولا توكن دخول ليه على الشاشة
        self.assertNotIn('repeat-shop.test.com', body)
        self.assertNotIn('auto-login', body)

    def test_repeat_response_same_even_with_a_different_company_name(self):
        self._first_signup()
        second = self._post()
        third = self._post(company_name='اسم تاني خالص', subdomain='another-link')
        self.assertEqual(_html(second), _html(third),
                         'تغيير اسم الشركة غيّر رد الإيميل المسجّل ⇒ تسريب')

    # ── 4. إيميل واحد على العنوان الصح ─────────────────────────────────
    def test_repeat_signup_sends_exactly_one_link_to_the_registered_address(self):
        self._first_signup()
        mail.outbox.clear()
        self._post()
        self.assertEqual(len(mail.outbox), 1, 'المفروض إيميل واحد بالظبط')
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ['repeat@example.com'])
        self.assertIn('https://repeat-shop.test.com/login/', msg.body)
        self.assertIn('repeat@example.com', msg.body)

    def test_no_email_goes_anywhere_else(self):
        self._first_signup()
        mail.outbox.clear()
        self._post()
        recipients = [addr for msg in mail.outbox for addr in msg.to]
        self.assertEqual(recipients, ['repeat@example.com'])

    def test_email_match_is_case_insensitive(self):
        self._first_signup()
        mail.outbox.clear()
        self._post(email='  REPEAT@Example.COM ')
        self.assertEqual(self._live_clients().count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    # ── 5. المحل القديم مايتلمسش، ومفيش دخول تلقائي ─────────────────────
    def test_repeat_signup_does_not_touch_the_existing_workspace(self):
        self._first_signup()
        before = self._live_clients().get()
        snapshot = (before.pk, before.name, before.schema_name, before.plan,
                    before.is_active, before.email, before.created_on)
        self._post(company_name='اسم جديد', subdomain='new-link')
        after = self._live_clients().get()
        self.assertEqual(
            snapshot,
            (after.pk, after.name, after.schema_name, after.plan,
             after.is_active, after.email, after.created_on),
            'التسجيل المكرر عدّل المحل الموجود')
        self.assertNotIn('_auth_user_id', self.c.session,
                         'التسجيل المكرر دخل العميل على حسابه من غير باسورد')

    # ── 6. تعارض الاسم من إيميل جديد لسه بيعمل محل ─────────────────────
    def test_auto_link_collision_from_a_new_email_still_gets_a_workspace(self):
        # رابط فاضي ⇒ الفيو بيولّده من اسم الشركة. اسم متعارض من إيميل جديد
        # لازم ياخد سكيمة بصوفكس — ده السلوك الصح لصاحب محل تاني بالاسم نفسه.
        # اسم إنجليزي عن قصد: slugify بيرمي العربي، فالرابط التلقائي بيبقى mt_xxxx
        # ومفيش تعارض أصلاً. بالاسم الإنجليزي الرابط واحد للاتنين ⇒ تعارض حقيقي.
        self._first_signup(subdomain='', company_name='Repeat Shop')
        resp = self._post(email='collide@example.com', subdomain='', company_name='Repeat Shop')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._live_clients('collide@example.com').count(), 1,
                         'تعارض الاسم من إيميل جديد بقى يفشل بدل ما ياخد رابط بديل')
        self.assertTrue(
            self._live_clients('collide@example.com')
                .filter(schema_name__startswith='repeat_shop_').exists(),
            'المحل التاني ماخدش رابط بديل')

    # ── 7. المكرر القديم في الداتا مايتلمسش ────────────────────────────
    def test_two_clients_on_one_email_are_left_alone(self):
        made = []
        for i, (schema, name) in enumerate((('dup_one', 'المحل الأول'),
                                            ('dup_two', 'المحل الأول'))):
            t = Client(schema_name=schema, name=name, owner_name='صاحب', phone='01000000000',
                       email='dup@example.com', industry='automotive')
            t.auto_create_schema = False
            t.save()
            made.append(t.pk)
        resp = self._post(email='dup@example.com', subdomain='dup-three')
        self.assertEqual(resp.status_code, 200)
        rows = self._live_clients('dup@example.com').order_by('id')
        self.assertEqual(list(rows.values_list('pk', flat=True)), made,
                         'الصفوف المكررة القديمة اتغيرت أو اتمسحت')
        self.assertEqual(len(mail.outbox), 1)
        # الإيميل بيوجّه على الأقدم (المحل الحقيقي) مش على صوفكس
        self.assertIn('https://dup-one.test.com/login/', mail.outbox[0].body)
        self.assertNotIn('https://dup-three.test.com/login/', mail.outbox[0].body)
