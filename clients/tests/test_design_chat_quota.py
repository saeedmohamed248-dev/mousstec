"""🛡️ حدود توليد الصور في محادثة التصميم: رصيد التصاميم + سقف العميل + سقف المنصة."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from clients.models import DesignConversation, DesignPackage, DesignPurchase, MarketplaceCustomer
from clients.services import design_chat_quota as quota
from clients.tests.test_printing_customer_flow import _TenantDomainMixin


def _customer(free=0):
    c = MarketplaceCustomer.objects.create(
        customer_type='individual', full_name='Quota Tester',
        phone=f'+2010{uuid.uuid4().int % 100000000:08d}', sector='printing',
        is_verified=True,
    )
    # هدية التسجيل بتدّي تصميم — نثبّت الرصيد اللي الاختبار عايزه
    MarketplaceCustomer.objects.filter(pk=c.pk).update(free_designs_total=free)
    c.refresh_from_db()
    return c


def _paid_package(customer, designs=1):
    package, _ = DesignPackage.objects.get_or_create(
        slug='starter',
        defaults={'name_ar': 'Starter', 'designs_count': 25, 'price_egp': Decimal('100')},
    )
    return DesignPurchase.objects.create(
        customer=customer, package=package, designs_total=designs,
        price_paid=Decimal('100'), status='paid',
    )


@override_settings(DESIGN_CHAT_DAILY_IMAGE_CAP=10, DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP=100)
class ReserveImageTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_new_design_without_credit_is_refused_and_counts_nothing(self):
        c = _customer(free=0)
        r = quota.reserve_image(c, 'generate')
        self.assertFalse(r.ok)
        self.assertEqual((r.status, r.code), (402, 'no_design_credit'))
        self.assertEqual(cache.get(quota.customer_daily_key(c.pk), 0), 0)
        self.assertEqual(cache.get(quota.platform_daily_key(), 0), 0)

    def test_free_design_is_taken_then_refunded_when_generation_fails(self):
        c = _customer(free=1)
        r = quota.reserve_image(c, 'generate')
        self.assertTrue(r.ok)
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 1)
        # الرصيد اتصرف، فطلب تاني في نفس الوقت مايعدّيش
        self.assertFalse(quota.reserve_image(c, 'generate').ok)
        r.release()
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 0)
        self.assertEqual(cache.get(quota.customer_daily_key(c.pk)), 0)

    def test_paid_package_is_used_and_marked_exhausted_then_restored_on_refund(self):
        c = _customer(free=0)
        purchase = _paid_package(c, designs=1)
        r = quota.reserve_image(c, 'generate')
        self.assertTrue(r.ok)
        purchase.refresh_from_db()
        self.assertEqual((purchase.designs_used, purchase.status), (1, 'exhausted'))
        r.release()
        purchase.refresh_from_db()
        self.assertEqual((purchase.designs_used, purchase.status), (0, 'paid'))

    def test_commit_keeps_the_credit_spent(self):
        c = _customer(free=1)
        r = quota.reserve_image(c, 'generate')
        r.commit()
        r.release()  # بعد الـ commit مفيش حاجة ترجع
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 1)
        self.assertEqual(cache.get(quota.customer_daily_key(c.pk)), 1)

    def test_refine_needs_no_credit_but_counts_toward_the_daily_cap(self):
        c = _customer(free=0)
        with self.settings(DESIGN_CHAT_DAILY_IMAGE_CAP=2):
            self.assertTrue(quota.reserve_image(c, 'refine').ok)
            self.assertTrue(quota.reserve_image(c, 'refine').ok)
            r = quota.reserve_image(c, 'refine')
        self.assertEqual((r.ok, r.status, r.code), (False, 429, 'daily_image_cap_reached'))
        self.assertEqual(cache.get(quota.customer_daily_key(c.pk)), 2)

    def test_daily_cap_refusal_does_not_spend_a_design(self):
        c = _customer(free=5)
        with self.settings(DESIGN_CHAT_DAILY_IMAGE_CAP=1):
            quota.reserve_image(c, 'generate').commit()
            r = quota.reserve_image(c, 'generate')
        self.assertFalse(r.ok)
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 1)

    def test_platform_cap_applies_across_customers(self):
        a, b = _customer(free=1), _customer(free=1)
        with self.settings(DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP=1):
            self.assertTrue(quota.reserve_image(a, 'generate').ok)
            r = quota.reserve_image(b, 'generate')
        self.assertEqual((r.ok, r.status, r.code), (False, 503, 'platform_image_cap_reached'))
        b.refresh_from_db()
        self.assertEqual(b.free_designs_used, 0)
        self.assertEqual(cache.get(quota.customer_daily_key(b.pk), 0), 0)

    def test_cache_outage_refuses_instead_of_generating_without_limits(self):
        c = _customer(free=1)
        with mock.patch.object(quota.cache, 'incr', side_effect=RuntimeError('redis down')):
            r = quota.reserve_image(c, 'generate')
        self.assertFalse(r.ok)
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 0)


@override_settings(DESIGN_CHAT_ENABLED=True, DESIGN_CHAT_DAILY_IMAGE_CAP=10,
                   DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP=100)
class DesignChatEndpointQuotaTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        cache.clear()

    def _post(self, customer, conv, intent):
        client = Client()
        client.cookies['mp_session'] = str(customer.session_token)
        return client.post(
            f'/marketplace/design-chat/{conv.conversation_code}/message/',
            data=json.dumps({'message': 'اعملي بوستر', 'intent': intent}),
            content_type='application/json',
        )

    def _conv(self, customer):
        return DesignConversation.objects.create(
            customer=customer, stage='planning',
            accumulated_context={'raw_idea': 'بوستر', 'selections': {}, 'history': []},
        )

    def test_customer_without_credit_cannot_generate_an_image(self):
        c = _customer(free=0)
        with mock.patch('clients.views.design_chat_views._exec_generate') as gen:
            resp = self._post(c, self._conv(c), 'generate')
        self.assertEqual(resp.status_code, 402)
        self.assertEqual(resp.json()['error'], 'no_design_credit')
        gen.assert_not_called()

    def test_failed_generation_gives_the_design_back(self):
        c = _customer(free=1)
        failed = {'reply': 'x', 'image_url': None, 'design_id': None,
                  'engine_used': 'flux', 'image_cost': 0.0, 'error': 'image_gen_failed'}
        with mock.patch('clients.views.design_chat_views._exec_generate', return_value=failed):
            resp = self._post(c, self._conv(c), 'generate')
        self.assertEqual(resp.status_code, 200)
        c.refresh_from_db()
        self.assertEqual(c.free_designs_used, 0)
        self.assertEqual(cache.get(quota.customer_daily_key(c.pk)), 0)

    def test_plain_chat_turn_needs_no_credit(self):
        c = _customer(free=0)
        reply = {'reply': 'أهلا', 'image_url': None, 'design_id': None,
                 'engine_used': 'llm_only', 'image_cost': 0.0, 'error': None}
        with mock.patch('clients.views.design_chat_views._exec_chat', return_value=reply):
            resp = self._post(c, self._conv(c), 'chat')
        self.assertEqual(resp.status_code, 200)
