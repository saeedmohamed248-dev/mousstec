# -*- coding: utf-8 -*-
"""🐝 رفض المصيدة كان صامت: الخطأ على حقل مخفي ومش بيتعرض، فالمستخدم بيرجع
لنفس الصفحة من غير رسالة.

🐛 القصة: فورم التسجيل فيه حقل مصيدة off-screen (website_url_honeypot). لو
اتملى، الفورم بيرمي ValidationError على الحقل ده. القالب كان بيعرض أخطاء كل
الحقول ما عدا الحقل ده — لأن خطأه مربوط بحقل مخفي ومفيش مكان بيرسمه — فالبشر
اللي الإكمال التلقائي/إضافة في المتصفح مليت الحقل كانوا بيرجعوا لنفس الفورم
من غير أي رسالة.

🩺 الـ 302 اللي وقف التحقق قبل كده: الاختبار القديم كان بيبعت بـ
HTTP_HOST='mousstec.com' — دومين مش موجود في داتا الاختبار (كلاسات الاختبار
بتعمل مستأجر باسم test-xxxx.test.com). الطلب في الحالة دي بيترد عليه قبل ما
يوصل للـ view، فبيطلع 302 لـ "/" بدل ما الفورم يترجع. الاختبار ده بيبعت على
دومين موجود فعلاً في الداتا (self.domain.domain) زي
inventory/tests/test_signup_from_subdomain.py بالظبط — والـ view بترجع 200.
"""
import os
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import Client as HttpClient, override_settings

from clients.models import Client, Domain, TenantSubscription
from inventory.tests.base import ERPTenantTestCase

BANNER = 'التسجيل ما تمّش'
BASE = {
    'company_name': 'ورشة المصيدة', 'full_name': 'سعيد محمد',
    'email': 'honeypot@banner.test', 'phone': '01132852978',
    'password': 'Str0ng#Pass2026', 'subdomain': 'honeypot-shop',
    'industry': 'automotive', 'business_type': 'service_center',
}


@override_settings(ALLOWED_HOSTS=['*'],
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class SignupHoneypotBannerTests(ERPTenantTestCase):

    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {'BASE_DOMAIN': 'test.com'})
        self.env.start()
        cache.delete('signup_ip:127.0.0.1')
        self.c = HttpClient()
        connection.set_schema_to_public()
        # نفس سبب إيقاف العدّاد في test_signup_repeat_email: الكاش مشترك مع الإنتاج
        # ومفتاحه مبدوء باسم السكيمة، فالعدّاد بيتجمّع بين الاختبارات.
        self._throttle = mock.patch('clients.views.auth_views._throttle',
                                    return_value=(False, 0))
        self._throttle.start()

    def tearDown(self):
        connection.set_schema_to_public()
        for t in Client.all_objects.filter(email='honeypot@banner.test'):
            TenantSubscription.objects.filter(tenant=t).delete()
            Domain.objects.filter(tenant=t).delete()
            try:
                t.delete(force_drop=True)
            except Exception:
                Client.all_objects.filter(pk=t.pk).delete()
        self._throttle.stop()
        self.env.stop()
        connection.set_tenant(self.tenant)
        super().tearDown()

    def test_filled_honeypot_shows_a_visible_message_and_creates_nothing(self):
        resp = self.c.post('/connect/signup/',
                           dict(BASE, website_url_honeypot='http://spam.example'),
                           HTTP_HOST=self.domain.domain)
        self.assertEqual(resp.status_code, 200,
                         'الطلب اتحوّل لـ %s بدل ما الفورم يترجع' % resp.get('Location'))
        body = resp.content.decode('utf-8')
        self.assertIn(BANNER, body, 'المصيدة رجّعت الفورم من غير رسالة (الرفض الصامت)')
        self.assertIn('01132852978', body, 'الرسالة مافيهاش رقم الدعم')
        connection.set_schema_to_public()
        self.assertFalse(Client.all_objects.filter(email='honeypot@banner.test').exists(),
                         'المصيدة عملت شركة')

    def test_banner_is_not_shown_for_ordinary_validation_errors(self):
        # الفورم الغلط في حقل تاني ⇒ أخطاء عادية بس، من غير رسالة المصيدة
        resp = self.c.post('/connect/signup/',
                           dict(BASE, phone='123', website_url_honeypot=''),
                           HTTP_HOST=self.domain.domain)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8')
        self.assertNotIn(BANNER, body)
        self.assertIn('رقم الهاتف غير صالح', body)
        connection.set_schema_to_public()
        self.assertFalse(Client.all_objects.filter(email='honeypot@banner.test').exists())
