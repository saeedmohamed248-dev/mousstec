"""
👑 لوحة المشرف الأعلى (/superadmin/) — كل زرار ورابط في الصفحة لازم يشتغل.

* الصفحة بتفتح، وكل رابط داخلي فيها (الأدوات + روابط التابات + 360° لكل شركة)
  بيرجع صفحة سليمة مش 404/500، وكل endpoint بيندَه من JavaScript موجود.
* إيصال فودافون كاش اللي العميل لسه مارفعش فيه حاجة مش بيتعد في «محتاج قرارك»
  (كان بيظهر بزرار «تأكيد» مقفول من غير سبب).
* 💸 سعر مودال «تفعيل اشتراك» = نفس إجمالي الفاتورة اللي بتتسجّل (كان 3 باقات سيارات
  بأسعار وخصومات مكتوبة في القالب، والفاتورة بتتحسب من الـ DB + الإضافات).
* بعد أي إجراء على شركة الصفحة بترجع على تاب الشركات (#tenants).
* «موافقة ونشر» قطعة غيار من اللوحة بيرجع JSON (AJAX) بدل ما يوديك لصفحة تانية.
"""
import json
import re
from datetime import date
from decimal import Decimal
from unittest import mock
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import connection
from django.test import Client as HttpClient, override_settings
from django.urls import Resolver404, resolve

from clients.models import Client, Domain, ManualPaymentReceipt, Plan, PlatformInvoice
from .base import ERPTenantTestCase

PLATFORM_HOST = 'platform-sa.test.com'

# روابط مقصود إنها مش صفحات عادية: الدخول على شركة بيحوّل لدومين الشركة.
_SKIP_PREFIXES = ('/superadmin/enter/',)
_PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
        b'\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82')


@override_settings(ALLOWED_HOSTS=['*'])
class SuperAdminDashboardTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_schema_to_public()
        pub = Client.objects.filter(schema_name='public').first()
        if pub is None:
            pub = Client(schema_name='public', name='Platform', owner_name='o', phone='0')
            pub.auto_create_schema = False
            pub.save()
        Domain.objects.get_or_create(domain=PLATFORM_HOST, defaults={'tenant': pub, 'is_primary': False})
        self.owner, _ = User.objects.get_or_create(
            username='sa_owner@test.com', defaults={'is_staff': True, 'is_superuser': True})
        self.c = HttpClient()
        self.c.force_login(self.owner)
        # نفس slugs الإنتاج (المهاجرات بتعملها) — مش قيم Client.plan القديمة silver/gold
        self.silver, _ = Plan.objects.get_or_create(
            slug='auto-silver', defaults={'name': 'Silver', 'industry': 'automotive',
                                          'monthly_price': Decimal('550.00'), 'is_active': True})
        self.gold, _ = Plan.objects.get_or_create(
            slug='auto-gold', defaults={'name': 'Gold', 'industry': 'automotive',
                                        'monthly_price': Decimal('850.00'), 'is_active': True})
        self.print_plan, _ = Plan.objects.get_or_create(
            slug='print-starter', defaults={'name': 'Print Starter', 'industry': 'printing',
                                            'monthly_price': Decimal('875.00'), 'is_active': True})
        Plan.objects.filter(pk__in=[self.silver.pk, self.gold.pk, self.print_plan.pk]).update(is_active=True)
        self.tenant.refresh_from_db()

    def tearDown(self):
        # ⚠️ TransactionTestCase بيفضّي جداول السكيمة الحالية — لازم نرجع لسكيمة الشركة
        connection.set_tenant(self.tenant)
        super().tearDown()

    def _get(self, url):
        return self.c.get(url, HTTP_HOST=PLATFORM_HOST)

    def _post(self, url, data=None, **extra):
        return self.c.post(url, data or {}, HTTP_HOST=PLATFORM_HOST, **extra)

    # ── الروابط والأزرار ─────────────────────────────────────────────
    def test_every_internal_link_on_the_dashboard_works(self):
        r = self._get('/superadmin/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        links = sorted({
            h for h in re.findall(r'href="(/[^"#{}\'+]*)"', html)
            if not h.startswith(('/static/', '/media/')) and not h.startswith(_SKIP_PREFIXES)
        })
        self.assertIn(f'/superadmin/tenant/{self.tenant.pk}/360/', links)
        self.assertIn('/superadmin/promotions/', links)      # أدوات كانت في البحث بس ومالهاش زرار
        broken = [(h, s) for h in links if (s := self._get(h).status_code) >= 400]
        self.assertEqual(broken, [], f'روابط بايظة في لوحة المشرف: {broken}')

    def test_control_center_button_opens_in_a_new_tab(self):
        """🎛️ زرار «مركز التحكم» ظاهر فوق، وبيفتح في تاب جديد."""
        html = self._get('/superadmin/').content.decode()
        tag = re.search(r'<a [^>]*id="sa-hub"[^>]*>', html)
        self.assertIsNotNone(tag)
        self.assertIn('href="https://claude.ai/artifact/', tag.group(0))
        self.assertIn('target="_blank"', tag.group(0))
        self.assertIn('rel="noopener noreferrer"', tag.group(0))

    def test_revenue_page_works_in_every_month(self):
        """🐛 «الشهر الجاي» من ديسمبر كان بيطلع شهر ١٣ — تحليلات الإيرادات بتقع ٥٠٠ طول ديسمبر."""
        for day in (date(2026, 12, 15), date(2027, 1, 5), date(2026, 6, 30)):
            with self.subTest(day=day), mock.patch('django.utils.timezone.localdate', return_value=day):
                self.assertEqual(self._get('/superadmin/revenue-intel/').status_code, 200)

    def test_every_javascript_endpoint_exists(self):
        html = self._get('/superadmin/').content.decode()
        urls = set(re.findall(r"fetch\(\s*[`'\"](/[^`'\"]+)[`'\"]", html))
        self.assertIn('/superadmin/parts/moderation/${id}/approve/', urls)
        missing = []
        for raw in urls:
            candidates = [urlsplit(re.sub(r'\$\{[^}]+\}', sub, raw)).path
                          for sub in ('1', '00000000-0000-0000-0000-000000000001')]
            for path in candidates:
                try:
                    resolve(path)
                    break
                except Resolver404:
                    continue
            else:
                missing.append(raw)
        self.assertEqual(missing, [], f'endpoints مش موجودة: {missing}')

    def test_tenant_action_returns_to_the_tenants_tab(self):
        r = self._post('/superadmin/', {'action': 'unflag_fraud', 'tenant_id': self.tenant.pk})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], '/superadmin/#tenants')

    def test_trial_extension_label_matches_the_real_days(self):
        from clients.models.tenancy import TRIAL_DAYS
        Client.all_objects.filter(pk=self.tenant.pk).update(status='trial')
        html = self._get('/superadmin/').content.decode()
        self.assertIn(f'+{TRIAL_DAYS} يوم', html)
        self.assertNotIn('تمديد +7 أيام', html)

    # ── إيصالات فودافون كاش ─────────────────────────────────────────
    def test_receipts_without_upload_are_not_counted_as_waiting(self):
        uploaded = ManualPaymentReceipt(purchase_type='design', purchase_id=1, amount=Decimal('100'),
                                        sender_phone='01099998888', txn_reference='TXN12345')
        uploaded.receipt_image.save('r.png', ContentFile(_PNG), save=True)
        empty = ManualPaymentReceipt.objects.create(purchase_type='design', purchase_id=2, amount=Decimal('50'),
                                                    sender_phone='', txn_reference='')
        self.addCleanup(lambda: ManualPaymentReceipt.objects.filter(pk__in=[uploaded.pk, empty.pk]).delete())
        r = self._get('/superadmin/')
        ctx = r.context
        # (اختبارات تانية في نفس التشغيل ممكن تسيب إيصالات في جداول المنصة — نقارن بإيصالاتنا بس)
        ready = [x.pk for x in ctx['pending_manual_receipts']]
        waiting = [x.pk for x in ctx['unsubmitted_receipts']]
        self.assertIn(uploaded.pk, ready)
        self.assertNotIn(empty.pk, ready)
        self.assertIn(empty.pk, waiting)
        self.assertNotIn(uploaded.pk, waiting)
        self.assertEqual(ctx['uploaded_receipts_count'], len(ready))
        html = r.content.decode()
        self.assertIn('إيصالات دفع مستنية تأكيد', html)
        # زرار التأكيد مابقاش متعطّل لإيصال جاهز
        self.assertNotRegex(html, r"reviewReceipt\('[^']+', 'confirm'\)\"\s+disabled")

    # ── 💸 مودال تفعيل الاشتراك = الفاتورة ───────────────────────────
    def test_subscription_modal_price_equals_the_issued_invoice(self):
        Client.all_objects.filter(pk=self.tenant.pk).update(extra_users_purchased=2, plan='gold')
        self.tenant.refresh_from_db()
        r = self._get('/superadmin/')
        plans = {p['slug']: p for p in r.context['sub_plans']}
        self.assertIn('print-starter', plans)                 # باقات الطباعة بقت موجودة
        self.assertEqual(plans['print-starter']['industry'], 'printing')
        row = next(t for t in r.context['tenants'] if t['obj'].pk == self.tenant.pk)
        # نفس الحساب اللي الـ JS بيعمله: سعر الباقة للمدة + الإضافات × الشهور
        shown = Decimal(str(plans['auto-silver']['prices']['3'])) + row['addons_monthly'] * 3
        self.assertGreater(row['addons_monthly'], 0)
        self.assertEqual(Decimal(str(plans['auto-silver']['prices']['3'])), self.silver.price_for_period(3))
        self.assertEqual(row['plan_slug'], 'auto-gold')        # Client.plan='gold' ⇒ باقة الـ DB

        self._post('/superadmin/', {'action': 'activate_subscription', 'tenant_id': self.tenant.pk,
                                    'plan': 'auto-silver', 'billing_period': 'quarterly', 'payment_mode': 'paid'})
        inv = PlatformInvoice.objects.filter(tenant=self.tenant).order_by('-pk').first()
        self.assertEqual(inv.total, shown.quantize(Decimal('0.01')))
        self.assertEqual(inv.billing_cycle_months, 3)
        self.assertIn('data-plan="print-starter"', r.content.decode())

    def test_activate_and_renew_accept_the_legacy_plan_value(self):
        """زرار «اشتراك» القديم كان بيبعت 'silver' والباقة اسمها 'auto-silver' ⇒ عمره ما اشتغل."""
        from clients.models import TenantSubscription
        # باقة بـ slug قديم حرفياً (silver/gold) لو اختبار تاني عملها بتكسب بالظبط — نوقفها مؤقتاً
        legacy = list(Plan.objects.filter(slug__in=['silver', 'gold'], is_active=True).values_list('pk', flat=True))
        Plan.objects.filter(pk__in=legacy).update(is_active=False)
        self.addCleanup(lambda: Plan.objects.filter(pk__in=legacy).update(is_active=True))
        before = PlatformInvoice.objects.filter(tenant=self.tenant).count()
        self._post('/superadmin/', {'action': 'activate_subscription', 'tenant_id': self.tenant.pk,
                                    'plan': 'silver', 'billing_period': 'monthly', 'payment_mode': 'gift'})
        inv = PlatformInvoice.objects.filter(tenant=self.tenant).order_by('-pk').first()
        self.assertEqual(PlatformInvoice.objects.filter(tenant=self.tenant).count(), before + 1)
        self.assertEqual((inv.total, inv.plan_revision.plan_id), (Decimal('0.00'), self.silver.pk))
        # تجديد شركة اشتراكها مش مربوط بباقة — بيدوّر بـ Client.plan ('gold' ⇒ auto-gold)
        TenantSubscription.objects.filter(tenant=self.tenant).update(plan=None)
        Client.all_objects.filter(pk=self.tenant.pk).update(plan='gold')
        r = self._post('/superadmin/', {'action': 'renew_subscription', 'tenant_id': self.tenant.pk})
        self.assertEqual(r['Location'], '/superadmin/#tenants')
        inv = PlatformInvoice.objects.filter(tenant=self.tenant).order_by('-pk').first()
        self.assertEqual(inv.plan_revision.plan_id, self.gold.pk)
        self.assertEqual(inv.total, self.gold.price_for_period(1))

    # ── مراجعة قطع الغيار من اللوحة ─────────────────────────────────
    def test_part_listing_approve_answers_ajax_with_json(self):
        from clients.models import PartCarMake, PartListing
        make, _ = PartCarMake.objects.get_or_create(slug='sa-test-make', defaults={'name': 'SA Test Make'})
        listing = PartListing.objects.create(title='فانوس أمامي', description='سليم', car_make=make,
                                             price_egp=Decimal('900'), moderation_status='pending_approval',
                                             seller_tenant=self.tenant)
        # جداول المنصة (public) مابتتفضّاش بين الاختبارات — نمسح اللي عملناه
        self.addCleanup(lambda: (PartListing._base_manager.filter(car_make=make).delete(), make.delete()))
        html = self._get('/superadmin/').content.decode()
        self.assertIn(f'approvePartListing({listing.pk}, this)', html)
        r = self._post(f'/superadmin/parts/moderation/{listing.pk}/approve/', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(r.status_code, 200)
        self.assertIn('message', r.json())
        listing.refresh_from_db()
        self.assertEqual(listing.moderation_status, 'approved')
        # الطلب العادي (من صفحة المراجعة الكاملة) لسه بيحوّل زي الأول
        listing2 = PartListing.objects.create(title='مراية', description='x', car_make=make,
                                              price_egp=Decimal('300'), moderation_status='pending_approval',
                                              seller_tenant=self.tenant)
        r = self._post(f'/superadmin/parts/moderation/{listing2.pk}/approve/')
        self.assertEqual(r.status_code, 302)

    def test_dashboard_page_is_valid_json_for_the_modal(self):
        html = self._get('/superadmin/').content.decode()
        m = re.search(r'<script id="sub-plans-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m)
        data = json.loads(m.group(1))
        self.assertTrue(all(set(p['prices']) == {'1', '3', '6', '12'} for p in data))

    # ── 🌐 عربي / إنجليزي + أرقام حقيقية ─────────────────────────────
    def test_dashboard_in_english_has_no_untranslated_arabic(self):
        """زرار تغيير اللغة موجود، والصفحة بالإنجليزي مافيهاش جمل عربي متسابة (غير الداتا نفسها)."""
        from clients.models import MarketplaceCustomer, PlatformEvent
        # أوصاف الأحداث وأسماء العملاء داتا متسجّلة (من اختبارات تانية) مش نصوص الصفحة
        PlatformEvent.objects.all().delete()
        MarketplaceCustomer.objects.all().delete()
        html = self._get('/superadmin/').content.decode()
        self.assertIn('name="language" value="en"', html)
        self.assertIn('dir="rtl"', html)
        self.c.cookies['django_language'] = 'en'
        r = self.c.get('/superadmin/', HTTP_HOST=PLATFORM_HOST, HTTP_ACCEPT_LANGUAGE='en')
        html = r.content.decode()
        self.assertIn('dir="ltr"', html)
        self.assertIn('name="language" value="ar"', html)
        for s in ('Overview', 'Companies', 'Platform numbers', 'Event log'):
            self.assertIn(s, html)
        # نشيل الداتا (أسماء الشركات) والسطر الوحيد اللي مقصود يفضل عربي (زرار «العربية»)
        body = html.replace(self.tenant.name, '').replace('العربية', '').replace('التحويل للعربي', '')
        # 🐛 [FIX]: شركات اختبارات تانية (schemas مابتتمسحش بين الكلاسات) أسماؤها داتا برضه — الاختبار كان
        # بيقع حسب ترتيب الموديولات في الـ shard (مثلاً «تاجر الجملة» من اختبارات طلبات الشراء B2B).
        for name in sorted(Client.all_objects.values_list('name', flat=True), key=len, reverse=True):
            body = body.replace(name, '') if name else body
        body = re.sub(r'<script.*?</script>', lambda m: m.group(0) if 'openCmdk' in m.group(0) else '', body,
                      flags=re.S)
        body = re.sub(r'<!--.*?-->|//[^\n]*|/\*.*?\*/', '', body, flags=re.S)
        left = sorted(set(re.findall(r'[ء-ي][ء-ي ]{3,}', body)))
        self.assertEqual(left, [], left[:40])

    def test_owner_traffic_is_not_counted_as_visitors(self):
        from clients.models import VisitorLog
        VisitorLog.objects.all().delete()
        for _ in range(5):
            VisitorLog.objects.create(ip_address='10.9.9.9', path='/superadmin/support/count/', tenant_schema='public')
        VisitorLog.objects.create(ip_address='41.1.1.1', path='/marketplace/', tenant_schema='public')
        VisitorLog.objects.create(ip_address='41.1.1.1', path='/marketplace/notifications/', tenant_schema='public')
        r = self._get('/superadmin/')
        vs = r.context['visitor_stats']
        self.assertEqual(vs['unique_today'], 1)
        self.assertEqual([p['path'] for p in vs['top_pages']], ['/marketplace/'])

    def test_customer_spent_counts_paid_purchases_once(self):
        """«المصروف» كان بيتضرب في عدد الطلبات×التصاميم وبيحسب اللي ماتدفعش."""
        import uuid
        from clients.models import CustomerDesign, DesignPackage, DesignPurchase, MarketplaceCustomer
        cust = MarketplaceCustomer.objects.create(customer_type='individual', full_name='عميل', sector='printing',
                                                  phone=f'+2010{uuid.uuid4().int % 10**8:08d}', is_verified=True)
        pkg = DesignPackage.objects.create(slug=f'p-{uuid.uuid4().hex[:6]}', name_ar='باقة', designs_count=10,
                                           price_egp=Decimal('100'), price_per_design=Decimal('10'))
        for st in ('paid', 'exhausted', 'rejected', 'pending'):
            DesignPurchase.objects.create(customer=cust, package=pkg, designs_total=10, price_paid=Decimal('100'),
                                          status=st)
        for i in range(3):
            CustomerDesign.objects.create(customer=cust, title=f'd{i}', description='x')
        r = self._get('/superadmin/')
        row = next(c for c in r.context['marketplace_customers'] if c.pk == cust.pk)
        self.assertEqual(row.spent_total, Decimal('200'))
        self.assertEqual(row.purchases_count, 4)

    def test_every_tenant_action_shows_a_message(self):
        for action in ('suspend', 'activate', 'flag_fraud', 'unflag_fraud', 'extend_trial', 'bogus'):
            r = self._post('/superadmin/', {'action': action, 'tenant_id': self.tenant.pk}, follow=True)
            self.assertTrue(list(r.context['messages']), action)
