"""
🤖 متجر الروبوتات (/robots/):
* الصفحة الرئيسية فيها عيلة موس (5 روبوتات بالمهاجرة) وجدول «مين بيعمل إيه»، عربي وإنجليزي.
* الحجز وعرض السعر بيتسجّلوا من غير دفع، وصاحب المنصة والعميل بيوصلهم إيميل.
* الشراء/العربون بيروح لـ Paymob، ونتيجة الدفع (موقّعة) بتعلّم الطلب «اتدفع» مرة واحدة، والمبلغ الأقل بيترفض.
* الدفع أونلاين مقفول من الإعدادات ⇒ الشراء بيتسجّل طلب من غير دفع.
"""
import json
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import Client as HttpClient, TestCase, override_settings

from clients.tests.test_printing_customer_flow import _TenantDomainMixin
from robot_store.models import RobotOrder, RobotProduct, RobotStoreSettings


@override_settings(OWNER_NOTIFY_SYNC=True, CATALOG_NOTIFY_EMAIL='owner@mousstec.test',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RobotStoreTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()                     # حد الطلبات لكل IP عدّاده في الكاش
        self.c = HttpClient()
        self.bot = RobotProduct.objects.get(slug='mouss')
        self.form = {'full_name': 'سعيد محمد', 'phone': '01012345678', 'email': 'buyer@example.com',
                     'city': 'القاهرة', 'quantity': '2'}

    def test_pages_render_ar_and_en(self):
        """🎯 المتجر بيعرض موس اللي اتجرّب + «موس ميني — قريباً» بس؛ الباقي مخفي."""
        r = self.c.get('/robots/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        for s in ('موس روبوت من صنع Mouss Tec', 'موس ميني', 'سجّل اهتمامك', 'demo-lines', 'بيسجّل المشتريات والمصاريف'):
            self.assertIn(s, html)
        for hidden in ('موس البيّاع', 'موس المراسل', 'موس المخزن', 'موس لايف', 'id="compare"', '#compare', 'واتساب للعملاء'):
            self.assertNotIn(hidden, html)
        r = self.c.get('/robots/mouss/')
        self.assertNotContains(r, '#compare')
        self.assertContains(r, 'بيسجّل المشتريات والمصاريف وإضافة المخزون بالصوت')
        self.assertContains(r, 'بيرد على تعليقات لايف فيسبوك')
        self.assertNotContains(r, 'value="buy"')          # حجز مسبق ⇒ مفيش «اشتري»
        self.assertEqual(self.c.get('/robots/mouss-messenger/').status_code, 404)
        mini = self.c.get('/robots/mouss-mini/')
        self.assertContains(mini, 'سجّل اهتمامي')
        self.assertContains(mini, 'هيتعلن قريب')
        self.c.cookies['django_language'] = 'en'
        en = self.c.get('/robots/').content.decode()
        self.assertIn('Mouss Mini', en)
        self.assertIn('Pre-order Mouss', en)
        self.assertEqual(self.c.get('/robots/not-here/').status_code, 404)

    def test_shared_link_shows_the_robots_image(self):
        """🐛 لينك /robots/ على فيسبوك كان بيطلع بصورة «برنامج حسابات وأسواق» العامة."""
        for url in ('/robots/', '/robots/mouss/'):
            html = self.c.get(url).content.decode()
            self.assertIn('og-robots', html, url)
            self.assertNotIn('og-default', html, url)

    def test_compare_only_between_robots_with_features(self):
        RobotProduct.objects.filter(slug='mouss-seller').update(is_active=True)
        html = self.c.get('/robots/').content.decode()
        self.assertIn('id="compare"', html)
        table = html[html.index('id="compare"'):]
        self.assertIn('موس البيّاع', table)
        self.assertNotIn('موس ميني', table[:table.index('</table>')])
        self.assertEqual(table.count('class="yes"'),
                         sum(RobotProduct.objects.get(slug=x).capabilities.count() for x in ('mouss', 'mouss-seller')))

    def test_mini_register_interest(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.c.post('/robots/mouss-mini/order/', dict(self.form, kind='preorder', quantity='1'))
        o = RobotOrder.objects.get()
        self.assertEqual((o.product.slug, o.kind, o.amount_egp), ('mouss-mini', 'preorder', Decimal('0')))
        self.assertContains(self.c.get(r['Location']), 'اهتمامك اتسجّل')
        self.assertTrue(any('اهتمامك بـ موس ميني' in m.body for m in mail.outbox))

    def test_internal_specs_are_not_public(self):
        """🔒 مواصفات موس الداخلية (المخ/الحواس/الربط) مش بتظهر للعامة، ولو اتكتبت تاني بتظهر عادي."""
        html = self.c.get('/robots/mouss/').content.decode()
        for secret in ('مخ موس', 'الحواس', 'class="specs"'):
            self.assertNotIn(secret, html)
        # المهاجرة 0004 بتشيل النص القديم بس، ومابتلمسش اللي صاحب المنصة كتبه
        import importlib
        from django.apps import apps as django_apps
        hide = importlib.import_module('robot_store.migrations.0004_hide_internal_specs').hide
        RobotProduct.objects.filter(slug='mouss').update(specs='المخ: كمبيوتر صغير «مخ موس»\nالحواس: كاميرا',
                                                         specs_en='Brain: «Mouss brain» mini PC')
        hide(django_apps, None)
        self.bot.refresh_from_db()
        self.assertEqual((self.bot.specs, self.bot.specs_en), ('', ''))
        RobotProduct.objects.filter(slug='mouss').update(specs='الضمان: سنة')
        hide(django_apps, None)
        self.bot.refresh_from_db()
        self.assertEqual(self.bot.specs, 'الضمان: سنة')
        self.assertContains(self.c.get('/robots/mouss/'), 'الضمان')

    def test_hidden_product_and_sections_follow_settings(self):
        RobotProduct.objects.filter(slug='mouss-live').update(is_active=False)
        s = RobotStoreSettings.load()
        s.show_compare = False
        s.hero_title = 'عنوان جديد من السوبر أدمن'
        s.announcement = 'خصم الافتتاح'
        s.save()
        html = self.c.get('/robots/').content.decode()
        self.assertNotIn('موس لايف', html)
        self.assertNotIn('id="compare"', html)
        self.assertIn('عنوان جديد من السوبر أدمن', html)
        self.assertIn('خصم الافتتاح', html)
        self.assertEqual(self.c.get('/robots/mouss-live/').status_code, 404)

    def test_preorder_and_quote(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder'))
        o = RobotOrder.objects.get()
        self.assertRedirects(r, f'/robots/order/{o.code}/', fetch_redirect_response=False)
        self.assertEqual((o.kind, o.quantity, o.amount_egp, o.status), ('preorder', 2, Decimal('0'), 'new'))
        to = [m.to[0] for m in mail.outbox]
        self.assertIn('owner@mousstec.test', to)
        self.assertIn('buyer@example.com', to)
        self.assertContains(self.c.get(r['Location']), 'حجزك اتسجّل')
        r = self.c.post('/robots/mouss/order/', dict(self.form, kind='quote', quantity='20'))
        self.assertContains(r, 'اسم الشركة', status_code=400)
        with self.captureOnCommitCallbacks(execute=True):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='quote', quantity='20', company='سلسلة X'))
        self.assertEqual(RobotOrder.objects.filter(kind='quote', quantity=20).count(), 1)

    def test_bad_input_and_buy_not_allowed(self):
        r = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', email='x', phone='12'))
        self.assertContains(r, 'الإيميل مكتوب غلط', status_code=400)
        self.assertEqual(self.c.post('/robots/mouss/order/', dict(self.form, kind='buy')).status_code, 404)
        self.assertFalse(RobotOrder.objects.exists())

    def test_order_without_email_is_accepted(self):
        """📞 عميل الإعلانات بيكتب رقمه بس — الطلب بيتسجّل من غير إيميل، ومفيش إيميل للعميل بيتبعت لحد."""
        with self.captureOnCommitCallbacks(execute=True):
            r = self.c.post('/robots/mouss/order/', dict(self.form, kind='quote', company='محل X', email=''))
        o = RobotOrder.objects.get()
        self.assertEqual(o.email, '')
        self.assertEqual(r.status_code, 302)
        self.assertFalse([m for m in mail.outbox if '' in m.to])
        page = self.c.get(f'/robots/order/{o.code}/')
        self.assertContains(page, 'wa.me/')                       # «كمّل معانا على واتساب» برقم الطلب
        self.assertContains(page, str(o.code)[:8])

    @override_settings(META_PIXEL_ID='1234567890', META_CAPI_TOKEN='tok', META_CAPI_TEST_CODE='')
    def test_ads_see_robot_leads(self):
        """📣 الإعلانات بتشوف طلبات الروبوت: Pixel على المتجر، ViewContent على صفحة الروبوت،
        و Lead بنفس الـ id من المتصفح (صفحة الشكر) ومن السيرفر (Conversions API)."""
        self.assertContains(self.c.get('/robots/'), "fbq('init', '1234567890')")
        self.assertContains(self.c.get('/robots/mouss/'), "fbq('track', 'ViewContent')")
        class _Now:        # الـ thread بيتشغّل فوراً — من غير سباق في الاختبار
            def __init__(self, target, args=(), daemon=None):
                self.target, self.args = target, args

            def start(self):
                self.target(*self.args)

        with mock.patch('clients.services.meta_capi._post') as post, \
                mock.patch('clients.services.meta_capi.threading.Thread', _Now), \
                self.captureOnCommitCallbacks(execute=True):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='quote', company='محل X'))
        o = RobotOrder.objects.get()
        sent = [c.args[0] for c in post.call_args_list]
        self.assertEqual([e['event_name'] for e in sent], ['Lead'])
        self.assertEqual(sent[0]['event_id'], f'rob-{o.code}')
        from django.utils.html import escapejs   # القالب بيعدّي الـ id على escapejs («-» ⇒ \u002D)
        self.assertContains(self.c.get(f'/robots/order/{o.code}/'), f"eventID: '{escapejs(f'rob-{o.code}')}'")

    def test_hero_leads_with_the_live_trial(self):
        """🎤 زرار البطل الأول «كلّم موس بصوتك» (التجربة)، والحجز تاني اختيار."""
        RobotStoreSettings.objects.update(demo_enabled=True)
        RobotProduct.objects.filter(pk=self.bot.pk).update(has_builder=True, is_featured=True)
        html = self.c.get('/robots/').content.decode()
        self.assertIn('/robots/try/?product=mouss', html)
        self.assertLess(html.index('/robots/try/?product=mouss'), html.index('/robots/mouss/#act'))

    def _paymob_post(self, order_id, cents, merchant_ref=''):
        body = {'type': 'TRANSACTION', 'obj': {'id': 99, 'success': True, 'amount_cents': cents,
                                                 'order': {'id': order_id, 'merchant_order_id': merchant_ref}}}
        with mock.patch('clients.services.paymob.verify_paymob_hmac', return_value=(True, '')), \
                self.captureOnCommitCallbacks(execute=True):
            return self.c.post('/payment/paymob/callback/', json.dumps(body), content_type='application/json')

    def test_buy_goes_to_paymob_and_callback_marks_paid_once(self):
        self.bot.status, self.bot.price_egp = 'available', Decimal('45000')
        self.bot.save()
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/x') as pay:
            r = self.c.post('/robots/mouss/order/', dict(self.form, kind='buy'))
        self.assertEqual(r['Location'], 'https://pay.test/x')
        o = RobotOrder.objects.get()
        self.assertEqual((o.amount_egp, o.status), (Decimal('90000'), 'awaiting_payment'))
        self.assertEqual(pay.call_args.kwargs['amount_egp'], Decimal('90000'))
        self.assertEqual(self._paymob_post(777, 100, f'robot_{o.pk}_abc').status_code, 400)
        o.refresh_from_db()
        self.assertEqual(o.status, 'awaiting_payment')
        self.assertEqual(self._paymob_post(777, 9000000, f'robot_{o.pk}_abc').json()['status'], 'ok')
        o.refresh_from_db()
        self.assertEqual((o.status, o.paid_egp, o.paymob_order_id), ('paid', Decimal('90000'), '777'))
        self.assertEqual(self._paymob_post(777, 9000000, f'robot_{o.pk}_abc').json()['status'], 'duplicate')
        self.assertContains(self.c.get(f'/robots/order/{o.code}/'), 'دفعتك وصلت')

    def test_one_paymob_payment_cannot_pay_a_second_robot_order(self):
        """🐛 [FIX]: merchant_order_id مش موقّع — دفعة قديمة كانت ممكن تتعاد وتعلّم طلب تاني مدفوع."""
        self.bot.status, self.bot.price_egp = 'available', Decimal('45000')
        self.bot.save()
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/x'):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='buy'))
            cache.clear()
            self.c.post('/robots/mouss/order/', dict(self.form, kind='buy', phone='01098765432'))
        first, second = RobotOrder.objects.order_by('pk')
        self.assertEqual(self._paymob_post(888, 9000000, f'robot_{first.pk}_a').json()['status'], 'ok')
        cache.clear()   # الكاش خلص (بعد ساعتين) — المهاجم بيغيّر merchant_order_id بس
        self.assertEqual(self._paymob_post(888, 9000000, f'robot_{second.pk}_b').json()['status'], 'duplicate')
        second.refresh_from_db()
        self.assertEqual(second.status, 'awaiting_payment')

    def test_monthly_digital_and_payment_switched_off(self):
        m = RobotProduct.objects.get(slug='mouss-messenger')
        m.status, m.price_egp, m.is_active = 'available', Decimal('750'), True
        m.save()
        self.assertContains(self.c.get('/robots/mouss-messenger/'), 'ادفع أول شهر واشترك')
        s = RobotStoreSettings.load()
        s.online_payment = False
        s.save()
        with mock.patch('billing.services.paymob.create_iframe_url') as pay, \
                self.captureOnCommitCallbacks(execute=True):
            r = self.c.post('/robots/mouss-messenger/order/', dict(self.form, kind='buy', quantity='1'))
        pay.assert_not_called()
        o = RobotOrder.objects.get()
        self.assertEqual((o.amount_egp, o.status), (Decimal('0'), 'new'))
        self.assertContains(self.c.get(r['Location']), 'طلب الشراء وصل')

    def test_gateway_down_keeps_order(self):
        self.bot.deposit_egp = Decimal('2000')
        self.bot.save()
        with mock.patch('billing.services.paymob.create_iframe_url', side_effect=RuntimeError('x')), \
                self.captureOnCommitCallbacks(execute=True):
            r = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder'))
        o = RobotOrder.objects.get()
        self.assertEqual((o.amount_egp, o.status), (Decimal('4000'), 'new'))
        self.assertIn(f'/robots/order/{o.code}/', r['Location'])

    # ── مراجعة ٢٠٢٦-١٢: صفحة البيع ──
    def test_deposit_shown_is_the_deposit_charged(self):
        """🐛 الصفحة كانت بتكتب «عربون 2,000» والحساب بياخد نسبة العربون من السعر (5%)."""
        self.bot.price_egp, self.bot.deposit_egp = Decimal('60000'), Decimal('2000')
        self.bot.save()
        html = self.c.get('/robots/mouss/').content.decode()
        self.assertIn('3,000', html)                       # 5% × 60,000
        self.assertNotIn('عربون 2,000', html)
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/d') as pay:
            self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', quantity='1'))
        self.assertEqual(pay.call_args.kwargs['amount_egp'], Decimal('3000'))

    def test_double_submit_makes_one_order(self):
        """🐛 دبل كليك / رجوع من صفحة الدفع كان بيعمل طلبين وإشعارين."""
        self.bot.deposit_egp = Decimal('2000')
        self.bot.save()
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/x') as pay, \
                self.captureOnCommitCallbacks(execute=True):
            first = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder'))
            again = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder'))
        self.assertEqual(RobotOrder.objects.count(), 1)
        self.assertEqual((first['Location'], again['Location']), ('https://pay.test/x', 'https://pay.test/x'))
        self.assertEqual(pay.call_count, 2)                     # نفس الطلب، صفحة دفع جديدة
        self.assertEqual(sum('طلب روبوت جديد' in m.subject for m in mail.outbox), 1)
        # كمية مختلفة = طلب تاني فعلاً
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/y'):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', quantity='3'))
        self.assertEqual(RobotOrder.objects.count(), 2)

    def test_retry_payment_from_the_order_page(self):
        """🐛 «الدفع ماتمّش — جرّب تاني» ومفيش زرار يجرّب بيه."""
        self.bot.deposit_egp = Decimal('2000')
        self.bot.save()
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/1'):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder'))
        o = RobotOrder.objects.get()
        page = self.c.get(f'/robots/order/{o.code}/?payment=failed')
        self.assertContains(page, f'/robots/order/{o.code}/pay/')
        self.assertContains(page, 'ادفع 4,000 ج.م دلوقتي')
        with mock.patch('billing.services.paymob.create_iframe_url', return_value='https://pay.test/2') as pay:
            r = self.c.post(f'/robots/order/{o.code}/pay/')
        self.assertEqual(r['Location'], 'https://pay.test/2')
        self.assertEqual(pay.call_args.kwargs['amount_egp'], Decimal('4000'))
        RobotOrder.objects.filter(pk=o.pk).update(status='paid')
        self.assertNotContains(self.c.get(f'/robots/order/{o.code}/'), f'/robots/order/{o.code}/pay/')
        with mock.patch('billing.services.paymob.create_iframe_url') as pay:
            self.c.post(f'/robots/order/{o.code}/pay/')
        pay.assert_not_called()                                 # اتدفع خلاص

    def test_bots_and_floods_are_stopped(self):
        """🔒 الفورم عام: خانة مخفية للبوتات وحد لكل IP — من غيرهم الموقع يبعت إيميلات لأي حد."""
        r = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', website='http://spam'))
        self.assertEqual(r.status_code, 302)
        self.assertFalse(RobotOrder.objects.exists())
        with mock.patch('robot_store.views.ORDERS_PER_IP_HOUR', 1), self.captureOnCommitCallbacks(execute=True):
            self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', email='a@example.com'))
            r = self.c.post('/robots/mouss/order/', dict(self.form, kind='preorder', email='b@example.com'))
        self.assertEqual(r.status_code, 429)
        self.assertEqual(RobotOrder.objects.count(), 1)
        self.assertFalse(any('b@example.com' in m.to for m in mail.outbox))
