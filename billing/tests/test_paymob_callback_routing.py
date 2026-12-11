"""💳 إشعارات Paymob بتوصل كلها على /payment/paymob/callback/ (الرابط الوحيد المضبوط في
الداشبورد — PAYMOB_SETUP.md)، و create_iframe_url بيتجاهل callback_url.

قبل التصليح: دفع القطع وترقية التشخيص بالكارت كان بيوصل للرابط ده ويرجع «اترفض» —
الفلوس تتخصم والطلب/الباقة مايتفعّلوش. وإشعار التشخيص نفسه كان بيدوّر على الباقة في
payment_key_claims.extra (مابتتبعتش أصلاً)، ومن غير ما يتأكد إن المبلغ يغطي الباقة،
وكل إعادة للإشعار كانت بتمدّ ٣٠ يوم. وزرار «اشترك بالفيزا» كان بيفعّل الباقة ببلاش
في أي سيرفر مفيهوش PAYMOB_API_KEY.
"""
import json
from unittest import mock

from django.core.cache import cache
from django.test import Client as DjangoClient, TestCase, override_settings

from clients.models import CustomerDiagnosticsSubscription
from marketplace_c2c.tests.test_parts_order_lifecycle import (
    _PublicDomainMixin, _customer, _listing, _login, _pending_order,
)

CALLBACK = '/payment/paymob/callback/'


def _txn(order_id, amount_cents, txn_id=501, success=True):
    return {'type': 'TRANSACTION', 'obj': {
        'id': txn_id, 'success': success, 'amount_cents': amount_cents,
        'order': {'id': order_id},
    }}


@mock.patch('clients.services.paymob.verify_paymob_hmac', return_value=(True, 'ok'))
class PaymobCallbackRoutingTests(_PublicDomainMixin, TestCase):

    def setUp(self):
        cache.clear()

    def _post(self, payload):
        return DjangoClient().post(CALLBACK, data=json.dumps(payload), content_type='application/json')

    def _diag_order(self, order_id, tier='pro'):
        customer = _customer()
        sub = CustomerDiagnosticsSubscription.grant_trial(customer)
        cache.set(f'paymob_diag_{order_id}', {'customer_pk': customer.pk, 'tier': tier}, 7200)
        return sub

    # ── قطع الغيار ────────────────────────────────────────────────────
    def test_parts_payment_on_main_callback_marks_order_paid(self, _hmac):
        order = _pending_order(_listing(_customer()), _customer(), paymob_order_id='PM-R1')
        res = self._post(_txn('PM-R1', 100000))
        self.assertEqual(res.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, 'paid_held')

    def test_parts_browser_return_goes_to_orders_page(self, _hmac):
        _pending_order(_listing(_customer()), _customer(), paymob_order_id='PM-R2')
        res = DjangoClient().get(CALLBACK, {'success': 'true', 'order': 'PM-R2', 'amount_cents': '100000'})
        self.assertEqual(res.status_code, 302)
        self.assertIn('/marketplace/parts/orders/', res['Location'])

    def test_parts_underpayment_is_not_applied(self, _hmac):
        order = _pending_order(_listing(_customer()), _customer(), paymob_order_id='PM-R3')
        self._post(_txn('PM-R3', 100))
        order.refresh_from_db()
        self.assertEqual(order.status, 'pending_payment')

    # ── التشخيص ───────────────────────────────────────────────────────
    def test_diag_payment_on_main_callback_upgrades_tier(self, _hmac):
        sub = self._diag_order('PM-D1', 'pro')
        res = self._post(_txn('PM-D1', 19900, txn_id=901))
        self.assertEqual(res.status_code, 200, res.content)
        sub.refresh_from_db()
        self.assertEqual(sub.tier, 'pro')
        self.assertEqual(sub.last_payment_ref, 'paymob-901')

    def test_diag_underpayment_does_not_upgrade(self, _hmac):
        sub = self._diag_order('PM-D2', 'empire')
        res = self._post(_txn('PM-D2', 9900))   # دفع سعر Basic وطالب Empire
        self.assertEqual(res.status_code, 400)
        sub.refresh_from_db()
        self.assertEqual(sub.tier, 'trial')

    def test_diag_repeated_notification_extends_once(self, _hmac):
        sub = self._diag_order('PM-D3', 'basic')
        self._post(_txn('PM-D3', 9900, txn_id=903))
        sub.refresh_from_db()
        first_until = sub.paid_until
        res = self._post(_txn('PM-D3', 9900, txn_id=903))
        self.assertEqual(res.json()['status'], 'duplicate')
        sub.refresh_from_db()
        self.assertEqual(sub.paid_until, first_until)

    def test_diag_browser_return_goes_to_diagnostics_page(self, _hmac):
        self._diag_order('PM-D4')
        res = DjangoClient().get(CALLBACK, {'success': 'true', 'order': 'PM-D4'})
        self.assertEqual(res.status_code, 302)
        self.assertIn('/marketplace/diagnostics/', res['Location'])


class DiagnosticsCardWithoutGatewayTests(_PublicDomainMixin, TestCase):

    @override_settings(PAYMOB_API_KEY='', DEBUG=False)
    def test_no_gateway_in_production_does_not_activate_for_free(self):
        customer = _customer()
        CustomerDiagnosticsSubscription.grant_trial(customer)
        res = _login(customer).get('/marketplace/diagnostics/upgrade/empire/')
        self.assertEqual(res.status_code, 302)
        self.assertIn('/payment/manual/diagnostics/empire/start/', res['Location'])
        sub = CustomerDiagnosticsSubscription.objects.get(customer=customer)
        self.assertEqual(sub.tier, 'trial')

    @override_settings(PAYMOB_API_KEY='', DEBUG=False)
    def test_no_gateway_post_returns_manual_redirect(self):
        customer = _customer()
        CustomerDiagnosticsSubscription.grant_trial(customer)
        res = _login(customer).post('/marketplace/diagnostics/upgrade/pro/')
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json()['redirect'], '/payment/manual/diagnostics/pro/start/')
        self.assertEqual(CustomerDiagnosticsSubscription.objects.get(customer=customer).tier, 'trial')


@mock.patch('clients.services.paymob.verify_paymob_hmac', return_value=(True, 'ok'))
class PaymobForgedMetadataTests(_PublicDomainMixin, TestCase):
    """🐛 [FIX]: payment_key_claims.extra مش داخل في توقيع Paymob — أي حد دفع مرة واحدة كان يقدر
    يعيد إرسال الإشعار الموقّع بـ extra مزوّر ويفعّل اشتراك لأي شركة/عميل، ومرة ورا مرة."""

    def setUp(self):
        cache.clear()

    def _post(self, url, payload):
        return DjangoClient().post(url, data=json.dumps(payload), content_type='application/json')

    @staticmethod
    def _forged(order_id, extra, txn_id=700, cents=25000):
        body = _txn(order_id, cents, txn_id=txn_id)
        body['obj']['payment_key_claims'] = {'extra': extra}
        return body

    def _tenant(self):
        from clients.models import Client
        return Client.objects.get(schema_name='public')

    def test_social_forged_extra_is_ignored(self, _hmac):
        from social_ads.models import SocialAdsConfig
        t = self._tenant()
        res = self._post('/social-studio/paymob-callback/',
                         self._forged('PM-S1', {'kind': 'social_ads_sub', 'client_pk': t.pk}))
        self.assertEqual(res.json()['status'], 'ignored')
        self.assertFalse(SocialAdsConfig.objects.filter(tenant_id=t.pk, is_subscription_active=True).exists())

    def test_social_same_order_grants_once_even_with_new_txn_id(self, _hmac):
        from billing.services.paymob import paymob_cache
        from social_ads.models import SocialAdsConfig
        t = self._tenant()
        paymob_cache.set('paymob_social_PM-S2', {'kind': 'social_ads_sub', 'client_pk': t.pk}, 7200)
        self.assertEqual(self._post('/social-studio/paymob-callback/', _txn('PM-S2', 25000, txn_id=1)).json()['status'], 'ok')
        until = SocialAdsConfig.objects.get(tenant_id=t.pk).subscription_expires_at
        res = self._post('/social-studio/paymob-callback/', _txn('PM-S2', 25000, txn_id=2))
        self.assertEqual(res.json()['status'], 'duplicate')
        self.assertEqual(SocialAdsConfig.objects.get(tenant_id=t.pk).subscription_expires_at, until)

    def test_omnichannel_forged_extra_is_ignored(self, _hmac):
        from omnichannel.models import TenantChannelConfig
        t = self._tenant()
        res = self._post('/omnichannel/paymob-callback/',
                         self._forged('PM-O1', {'kind': 'omnichannel_sub', 'client_pk': t.pk}))
        self.assertEqual(res.json()['status'], 'ignored')
        self.assertFalse(TenantChannelConfig.objects.filter(tenant_id=t.pk).exists())

    def test_omnichannel_same_order_grants_once(self, _hmac):
        from billing.services.paymob import paymob_cache
        t = self._tenant()
        paymob_cache.set('paymob_omni_PM-O2', {'kind': 'omnichannel_sub', 'client_pk': t.pk}, 7200)
        self.assertEqual(self._post('/omnichannel/paymob-callback/', _txn('PM-O2', 25000, txn_id=1)).json()['status'], 'ok')
        self.assertEqual(self._post('/omnichannel/paymob-callback/', _txn('PM-O2', 25000, txn_id=2)).json()['status'], 'duplicate')

    def test_diag_forged_extra_cannot_upgrade_another_customer(self, _hmac):
        victim = _customer()
        CustomerDiagnosticsSubscription.grant_trial(victim)
        res = self._post('/marketplace/diagnostics/paymob-callback/',
                         self._forged('PM-D9', {'customer_pk': victim.pk, 'tier': 'empire'}, cents=10_000_000))
        self.assertEqual(res.status_code, 400)
        self.assertEqual(CustomerDiagnosticsSubscription.objects.get(customer=victim).tier, 'trial')
