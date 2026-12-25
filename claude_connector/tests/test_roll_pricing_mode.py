"""🏷️ وضع Mouss Tec لتسعير المتر (P0-2 من ليستة سعيد، ١٩ ديسمبر ٢٠٢٦).

* التلات أرقام: تكلفة المطبعة | سعر المطبعة | سعر العميل = سعر المطبعة × 1.2 مقرّب لأقرب جنيه.
* النسبة قابلة للتغيير من الإعدادات.
* رسالة العميل فيها سعر Mouss Tec بس — مفيش تكلفة المطبعة ولا سعرها.
* للفريق بس: أدوات الوصلة + صفحة «تسعير موس تك» لصاحب المنصة؛ ولا حاجة منها في شاشات المطبعة.
(الأرقام بيانات اختبار بس.)
"""
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings

from claude_connector import roll_pricing as rp
from claude_connector import tools
from inventory.tests.base import ERPTenantTestCase
from printing.tests.test_roll_pricing import FULL


@override_settings(ALLOWED_HOSTS=['*'])
class MozTechPricingModeTests(ERPTenantTestCase):
    def setUp(self):
        super().setUp()
        connection.set_schema_to_public()
        # TransactionTestCase بيفضّي جداول public بين الاختبارات ⇒ صف الشركة بيترجع (السكيمة نفسها موجودة)
        T = type(self.tenant)
        if not T.objects.filter(pk=self.tenant.pk).exists():
            self.tenant.auto_create_schema = False
            self.tenant.save(verbosity=0)
        T.objects.filter(pk=self.tenant.pk).update(industry='printing', name='مطبعة الاختبار')
        connection.set_tenant(self.tenant)
        from printing.models import RollCostProfile
        self.p = RollCostProfile.objects.create(**FULL)
        self.empty = RollCostProfile.objects.create(name='فاضي', process='dtf')
        connection.set_schema_to_public()
        self.job = {'designs': [{'label': 'صدر', 'width_cm': 10, 'height_cm': 10},
                                {'label': 'ضهر', 'width_cm': 28, 'height_cm': 35}],
                    'pieces': 50, 'pressing': True}

    def test_three_numbers(self):
        r = rp.quote(self.tenant.pk, self.p.pk, **self.job)
        self.assertEqual(r['shop_price']['per_meter'], D('300'))
        self.assertEqual(r['customer_price']['per_meter'], D('360'))            # 300 × 1.2
        self.assertEqual(r['shop_price']['total'], D('4027.00'))
        self.assertEqual(r['customer_price']['total'], D('4832'))               # 4832.4 ⇒ أقرب جنيه
        self.assertEqual(r['customer_price']['per_piece'], D('97'))             # 80.54 × 1.2 = 96.65
        self.assertEqual(r['presses'], 100)
        self.assertTrue(r['cost']['complete'])

    @override_settings(MOUSSTEC_CUSTOMER_MARKUP='1.3')
    def test_markup_is_configurable(self):
        r = rp.quote(self.tenant.pk, self.p.pk, meters=10)
        self.assertEqual(r['customer_price']['per_meter'], D('390'))

    def test_customer_message_has_only_the_customer_price(self):
        r = rp.quote(self.tenant.pk, self.p.pk, **self.job)
        text = rp.customer_text(r)
        self.assertIn('360', text)
        self.assertIn('4832', text)
        for leak in ('300', '4027', 'تكلفة', 'مطبعة الاختبار', '1.2'):
            self.assertNotIn(leak, text)

    def test_shop_without_a_price_gives_no_customer_price(self):
        r = rp.quote(self.tenant.pk, self.empty.pk, meters=5)
        self.assertIsNone(r['customer_price'])
        self.assertIn('سعر بيعك للمتر', r['blocking'])
        self.assertEqual(rp.customer_text(r), '')

    def test_mcp_tools(self):
        lines = tools.list_roll_lines({'customer_id': self.tenant.pk}, None)
        self.assertEqual({ln['name'] for ln in lines['lines']}, {'DTF 60', 'فاضي'})
        r = tools.price_roll_job({'customer_id': self.tenant.pk, 'profile_id': self.p.pk, **self.job}, None)
        self.assertEqual(r['customer_price']['per_meter'], D('360'))
        self.assertIn('360', r['customer_message'])
        with self.assertRaises(tools.ToolError):
            tools.price_roll_job({'customer_id': self.tenant.pk, 'profile_id': 999999, 'meters': 3}, None)
        self.assertTrue(tools.TOOLS['price_roll_job']['annotations']['readOnlyHint'])

    def test_lines_show_each_cost_item_and_flag_a_suspicious_one(self):
        # بسكي برنت (٢٥ ديسمبر): التكلفة طالعة بالآلاف للمتر — لازم نعرف أنهي بند وليه
        connection.set_tenant(self.tenant)
        type(self.p).objects.filter(pk=self.p.pk).update(head_life_m=D('1'))
        connection.set_schema_to_public()
        lines = {ln['name']: ln for ln in rp.list_lines(self.tenant.pk)['lines']}
        dtf = lines['DTF 60']
        head = next(x for x in dtf['cost_lines'] if x['item'] == 'إهلاك الهيد')
        self.assertEqual(head['per_meter'], D('60000.00'))
        self.assertEqual(len(dtf['suspicious']), 1)
        self.assertIn('إهلاك الهيد', dtf['suspicious'][0])
        empty_machine = next(x for x in lines['فاضي']['cost_lines'] if x['item'] == 'إهلاك الماكينة')
        self.assertIsNone(empty_machine['per_meter'])
        self.assertIn('سعر الماكينة', empty_machine['not_counted_because'])

    def test_quote_reports_the_run_waste_and_the_loss_floor(self):
        connection.set_tenant(self.tenant)
        type(self.p).objects.filter(pk=self.p.pk).update(waste_cm_per_run=D('20'))
        connection.set_schema_to_public()
        r = rp.quote(self.tenant.pk, self.p.pk, **self.job)
        self.assertEqual(r['run_waste']['cm'], D('20'))               # مرة واحدة على الشغلانة
        self.assertEqual(r['meters'], r['run_waste']['meters_before_waste'] + D('0.20'))
        self.assertEqual(r['loss_floor_per_meter'], D('150.81'))
        self.assertFalse(r['below_loss_floor'])
        self.assertEqual(r['fixed_spread_over']['basis'], 'actual')

    def test_bad_design_is_a_clear_error(self):
        with self.assertRaises(rp.PricingError):
            rp.quote(self.tenant.pk, self.p.pk, designs=[{'width_cm': 'x', 'height_cm': 10}], pieces=5)

    def test_team_page_is_owner_only(self):
        from django_tenants.utils import get_tenant_domain_model
        Domain = get_tenant_domain_model()
        public = type(self.tenant).objects.get(schema_name='public') if type(self.tenant).objects.filter(
            schema_name='public').exists() else None
        if public is None:
            public = type(self.tenant)(schema_name='public', name='Public', owner_name='T', phone='000')
            public.auto_create_schema = False
            public.save(verbosity=0)
        Domain.objects.get_or_create(domain='pricing.public.test', defaults={'tenant': public, 'is_primary': False})
        U = get_user_model()
        owner = U.objects.create_superuser('price_owner', 'po@x.com', 'x')
        member = U.objects.create_user('price_member', 'pm@x.com', 'x')
        from django.contrib.auth.models import Group
        member.groups.add(Group.objects.get_or_create(name='agent_inbox_only')[0])
        c = Client(HTTP_HOST='pricing.public.test')
        c.force_login(owner)
        r = c.get(f'/agent-inbox/pricing/?shop={self.tenant.pk}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'DTF 60')
        r = c.post('/agent-inbox/pricing/', {'shop': self.tenant.pk, 'profile': self.p.pk, 'mode': 'meters',
                                             'meters': '10'})
        self.assertContains(r, '3600')                 # 3000 × 1.2
        m = Client(HTTP_HOST='pricing.public.test')
        m.force_login(member)
        self.assertEqual(m.get('/agent-inbox/pricing/').status_code, 403)
