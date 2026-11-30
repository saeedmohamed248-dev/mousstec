"""🧾 كل نداء ذكاء اصطناعي من موس بيتسجّل على المحل بتوكنزه والموديل الحقيقي — وبيتحسب بالجنيه:
السؤال بكام، والمحل كلّف كام في الشهر (صفحة «تكلفة الذكاء الاصطناعي» + تبويب الاشتراكات في متجر الروبوتات).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client as HttpClient, TestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context

from clients.models import AILimitTracker
from clients.services import ai_cost
from inventory.tests.base import ERPTenantTestCase
from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin


def _gemini_reply(text='{"intent": "part"}', tokens_in=2400, tokens_out=80, cached=0, model='gemini-3.5-flash-lite'):
    usage = {'promptTokenCount': tokens_in, 'candidatesTokenCount': tokens_out}
    if cached:
        usage['cachedContentTokenCount'] = cached
    body = {'candidates': [{'content': {'parts': [{'text': text}]}}], 'usageMetadata': usage, 'modelVersion': model}
    return SimpleNamespace(status_code=200, json=lambda: body, text='')


@override_settings(GEMINI_API_KEY='test-key', AI_COST_USD_TO_EGP=55.0)
class RobotUsageTests(ERPTenantTestCase):
    def setUp(self):
        from robot import audio
        audio._forget_model_health()
        self.tenant_id = connection.tenant.pk
        self._clear()                                   # جدول public: مابيترجعش بين الاختبارات
        self.addCleanup(self._clear)

    def _clear(self):
        with schema_context('public'):
            AILimitTracker.objects.filter(tenant_id=self.tenant_id).delete()

    def _rows(self):
        with schema_context('public'):
            return list(AILimitTracker.objects.filter(tenant_id=self.tenant_id, action_type='llm_text')
                        .values_list('metadata', flat=True))

    def test_every_gemini_call_of_the_robot_is_recorded_on_the_shop(self):
        from robot import agent, audio
        with mock.patch('requests.post', return_value=_gemini_reply()):
            self.assertEqual(audio.gemini_generate([{'text': 'x'}], what='understand', json_out=True),
                             '{"intent": "part"}')
        with mock.patch('requests.post', return_value=_gemini_reply('أيوه موجود', 3100, 40, model='gemini-3.6-flash')):
            agent._ask([{'role': 'user', 'parts': [{'text': 'عندك فلتر؟'}]}], 'system', 3)
        rows = sorted(self._rows(), key=lambda m: m['caller'])
        self.assertEqual([(m['caller'], m['model'], m['tokens_in'], m['tokens_out']) for m in rows],
                         [('robot:agent', 'gemini-3.6-flash', 3100, 40),
                          ('robot:understand', 'gemini-3.5-flash-lite', 2400, 80)])

    def test_no_usage_no_row_and_a_failure_never_breaks_the_robot(self):
        from robot import audio
        bare = SimpleNamespace(status_code=200, text='',
                               json=lambda: {'candidates': [{'content': {'parts': [{'text': 'تمام'}]}}]})
        with mock.patch('requests.post', return_value=bare):
            self.assertEqual(audio.gemini_generate([{'text': 'x'}], what='reply'), 'تمام')
        with mock.patch('requests.post', return_value=_gemini_reply('تمام')), \
                mock.patch('clients.models.AILimitTracker.objects.create', side_effect=RuntimeError('db')):
            self.assertEqual(audio.gemini_generate([{'text': 'x'}], what='reply'), 'تمام')
        self.assertEqual(self._rows(), [])

    def test_month_cost_per_question(self):
        # 10 أسئلة: فهم على flash-lite (2,400 داخل + 80 خارج) + 4 منهم راحوا للمخ بأدوات على flash (3,100 + 40)
        with schema_context('public'):
            for _ in range(10):
                AILimitTracker.objects.create(tenant_id=self.tenant_id, action_type='llm_text', metadata={
                    'provider': 'gemini', 'model': 'gemini-3.5-flash-lite', 'tokens_in': 2400, 'tokens_out': 80,
                    'caller': 'robot:understand'})
            for _ in range(4):
                AILimitTracker.objects.create(tenant_id=self.tenant_id, action_type='llm_text', metadata={
                    'provider': 'gemini', 'model': 'gemini-3.6-flash', 'tokens_in': 3100, 'tokens_out': 40,
                    'caller': 'robot:agent'})
            AILimitTracker.objects.create(tenant_id=self.tenant_id, action_type='llm_text', metadata={
                'provider': 'together', 'tokens_in': 1000, 'tokens_out': 0, 'caller': 'invoice_scan'})   # مش موس
            today = timezone.localdate()
            r = ai_cost.robot_month(today.year, today.month)[self.tenant_id]
        # lite: (2400×0.30 + 80×2.50)/1M = 0.00092$ ×10 ؛ flash: (3100×1.50 + 40×7.50)/1M = 0.00495$ ×4
        self.assertEqual((r['questions'], r['calls']), (10, 14))
        self.assertAlmostEqual(r['usd'], 0.0092 + 0.0198, places=6)
        self.assertEqual(r['egp'], Decimal('1.60'))                  # 0.029$ × 55 = 1.595
        self.assertEqual(r['per_question'], Decimal('0.16'))



class PriceTests(ERPTenantTestCase):
    def test_model_prices_cache_and_fallback(self):
        s = SimpleNamespace(AI_COST_GEMINI_MODELS=(('tts', 1.0, 18.0), ('flash-lite', 0.30, 2.50), ('flash', 1.5, 7.5)),
                            AI_COST_CACHED_RATIO=0.1, AI_COST_USD_PER_MTOK={'together': 0.88})
        usd = ai_cost.usd
        self.assertAlmostEqual(usd({'provider': 'gemini', 'model': 'gemini-3.6-flash', 'tokens_in': 1_000_000,
                                    'tokens_out': 100_000}, s), 1.5 + 0.75)
        self.assertAlmostEqual(usd({'provider': 'gemini', 'model': 'gemini-3.6-flash', 'tokens_in': 1_000_000,
                                    'cached': 1_000_000}, s), 0.15)          # الكاش بعُشر السعر
        self.assertAlmostEqual(usd({'provider': 'gemini', 'model': 'gemini-3.8-flash-tts', 'tokens_out': 1_000_000}, s), 18)
        self.assertAlmostEqual(usd({'provider': 'gemini', 'model': 'gemini-flash-lite-latest',
                                    'tokens_in': 1_000_000}, s), 0.30)
        self.assertAlmostEqual(usd({'provider': 'together', 'tokens_in': 500_000, 'tokens_out': 500_000}, s), 0.88)
        self.assertAlmostEqual(usd({'provider': 'gemini', 'tokens_in': 1_000_000}, s), 0.30)  # من غير موديل: سعر المزوّد
        self.assertAlmostEqual(usd({'provider': 'mystery', 'tokens_in': 1_000_000}, s), 0.88)


@override_settings(ALLOWED_HOSTS=['*'], AI_COST_USD_TO_EGP=55.0)
class RobotCostPagesTests(_PublicDomainMixin, TestCase):
    """صفحة «تكلفة الذكاء الاصطناعي» فيها عمود موس، وتبويب الاشتراكات فيه موس كلّف كام لكل محل."""

    def test_pages_show_the_robot_cost(self):
        from clients.models import Client
        shop = Client(name='محل موس', owner_name='x', phone='0100', schema_name='robot_cost_shop')
        shop.auto_create_schema = False
        shop.save()
        for _ in range(10):
            AILimitTracker.objects.create(tenant=shop, action_type='llm_text', metadata={
                'provider': 'gemini', 'model': 'gemini-3.5-flash-lite', 'tokens_in': 2400, 'tokens_out': 80,
                'caller': 'robot:understand'})
        for _ in range(4):
            AILimitTracker.objects.create(tenant=shop, action_type='llm_text', metadata={
                'provider': 'gemini', 'model': 'gemini-3.6-flash', 'tokens_in': 3100, 'tokens_out': 40,
                'caller': 'robot:agent'})
        owner = get_user_model().objects.create_user('cost_owner', password='x', is_superuser=True, is_staff=True)
        c = HttpClient()
        c.force_login(owner)
        page = c.get('/superadmin/ai-usage/')
        self.assertEqual(page.status_code, 200)
        row = next(x for x in page.context['rows'] if x['tenant'] and x['tenant'].pk == shop.pk)
        self.assertEqual((row['robot_cost'], row['robot_questions'], row['robot_per_q']),
                         (Decimal('1.60'), 10, Decimal('0.16')))
        self.assertContains(page, 'منهم موس')
        subs = c.get('/superadmin/robots/?tab=subs')
        self.assertEqual(subs.status_code, 200)
        cost = subs.context['robot_cost']
        self.assertEqual((cost['questions'], cost['total'], cost['per_question']), (10, Decimal('1.60'), Decimal('0.16')))
        self.assertContains(subs, 'محل موس')
