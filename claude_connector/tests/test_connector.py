"""🔌 وصلة Claude (MCP): الدخول بـ OAuth، الحماية، والأدوات وحدودها."""
import base64
import hashlib
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client as HttpClient, TestCase, override_settings
from django.utils import timezone

from claude_connector import tools
from claude_connector.models import AccessToken, AuditLog, AuthorizationCode, CustomerNote, OAuthClient
from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin

CB = 'https://claude.ai/api/mcp/auth_callback'
VERIFIER = 'v' * 20 + uuid.uuid4().hex + 'x' * 10          # ٦٢ حرف
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b'=').decode()


def _tenant(schema, **kw):
    from clients.models import Client
    t = Client(name=kw.pop('name', schema), owner_name='o', phone='01000000000', schema_name=schema, **kw)
    t.auto_create_schema = False
    t.save()
    return t


@override_settings(ALLOWED_HOSTS=['*'], CLAUDE_CONNECTOR_BASE_URL='https://mousstec.test', CLAUDE_CONNECTOR_USERS=[])
class ConnectorTestBase(_PublicDomainMixin, TestCase):
    def setUp(self):
        cache.clear()
        U = get_user_model()
        self.owner = U.objects.create_user('owner_mcp@test.com', email='owner_mcp@test.com', password='x',
                                           is_staff=True, is_superuser=True)
        self.staff = U.objects.create_user('staff_mcp@test.com', password='x', is_staff=True)
        self.http = HttpClient()

    # ── مساعدات ──
    def register(self, uris=(CB,)):
        return self.http.post('/mcp/oauth/register/', json.dumps({'client_name': 'Claude', 'redirect_uris': list(uris)}),
                              content_type='application/json')

    def auth_params(self, client_id, **over):
        p = {'response_type': 'code', 'client_id': client_id, 'redirect_uri': CB, 'state': 'st8',
             'code_challenge': CHALLENGE, 'code_challenge_method': 'S256', 'scope': 'mousstec.ops',
             'resource': 'https://mousstec.test/mcp/'}
        p.update(over)
        return p

    def connect(self):
        """التسجيل + موافقة السوبر أدمن + التوكن ⇒ (client_id, body)."""
        cid = self.register().json()['client_id']
        browser = HttpClient()
        browser.force_login(self.owner)
        r = browser.post('/mcp/oauth/authorize/', {**self.auth_params(cid), 'decision': 'allow'})
        self.assertEqual(r.status_code, 302, r.content[:300])
        code = parse_qs(urlsplit(r['Location']).query)['code'][0]
        t = self.http.post('/mcp/oauth/token/', {'grant_type': 'authorization_code', 'code': code, 'client_id': cid,
                                                 'redirect_uri': CB, 'code_verifier': VERIFIER})
        self.assertEqual(t.status_code, 200, t.content)
        return cid, t.json()

    def rpc(self, access, method, params=None, rid=1):
        msg = {'jsonrpc': '2.0', 'id': rid, 'method': method}
        if params is not None:
            msg['params'] = params
        return self.http.post('/mcp/', json.dumps(msg), content_type='application/json',
                              HTTP_AUTHORIZATION=f'Bearer {access}')

    def call(self, access, name, **args):
        r = self.rpc(access, 'tools/call', {'name': name, 'arguments': args})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['result']


class OAuthFlowTests(ConnectorTestBase):
    def test_metadata_documents(self):
        r = self.http.get('/.well-known/oauth-protected-resource')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['resource'], 'https://mousstec.test/mcp/')
        self.assertEqual(r.json()['authorization_servers'], ['https://mousstec.test'])
        self.assertEqual(self.http.get('/.well-known/oauth-protected-resource/mcp').status_code, 200)
        a = self.http.get('/.well-known/oauth-authorization-server').json()
        self.assertEqual(a['token_endpoint'], 'https://mousstec.test/mcp/oauth/token/')
        self.assertEqual(a['code_challenge_methods_supported'], ['S256'])
        self.assertIn('registration_endpoint', a)

    def test_register_only_claude_callbacks(self):
        self.assertEqual(self.register().status_code, 201)
        r = self.register(uris=['https://evil.example/cb'])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'invalid_redirect_uri')
        self.assertEqual(OAuthClient.objects.count(), 1)

    def test_authorize_requires_login_then_shows_consent(self):
        cid = self.register().json()['client_id']
        r = self.http.get('/mcp/oauth/authorize/', self.auth_params(cid))
        self.assertEqual(r.status_code, 302)
        self.assertIn('/secure-portal/login/', r['Location'])
        self.http.force_login(self.owner)
        r = self.http.get('/mcp/oauth/authorize/', self.auth_params(cid))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'decision')
        self.assertContains(r, 'claude.ai')

    def test_non_superuser_cannot_authorize(self):
        cid = self.register().json()['client_id']
        self.http.force_login(self.staff)
        r = self.http.post('/mcp/oauth/authorize/', {**self.auth_params(cid), 'decision': 'allow'})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(AuthorizationCode.objects.exists())

    @override_settings(CLAUDE_CONNECTOR_USERS=['someone_else@test.com'])
    def test_allowlist_blocks_other_superusers(self):
        cid = self.register().json()['client_id']
        self.http.force_login(self.owner)
        self.assertEqual(self.http.get('/mcp/oauth/authorize/', self.auth_params(cid)).status_code, 403)

    def test_bad_redirect_never_redirects(self):
        cid = self.register().json()['client_id']
        self.http.force_login(self.owner)
        r = self.http.get('/mcp/oauth/authorize/', self.auth_params(cid, redirect_uri='https://evil.example/cb'))
        self.assertEqual(r.status_code, 400)

    def test_pkce_is_required(self):
        cid = self.register().json()['client_id']
        self.http.force_login(self.owner)
        r = self.http.get('/mcp/oauth/authorize/', self.auth_params(cid, code_challenge_method='plain'))
        self.assertEqual(r.status_code, 302)
        self.assertIn('error=invalid_request', r['Location'])

    def test_deny_returns_access_denied(self):
        cid = self.register().json()['client_id']
        self.http.force_login(self.owner)
        r = self.http.post('/mcp/oauth/authorize/', {**self.auth_params(cid), 'decision': 'deny'})
        self.assertIn('error=access_denied', r['Location'])
        self.assertIn('state=st8', r['Location'])

    def test_full_flow_wrong_verifier_and_code_reuse(self):
        cid = self.register().json()['client_id']
        browser = HttpClient()
        browser.force_login(self.owner)
        loc = browser.post('/mcp/oauth/authorize/', {**self.auth_params(cid), 'decision': 'allow'})['Location']
        q = parse_qs(urlsplit(loc).query)
        self.assertEqual(q['state'], ['st8'])
        code = q['code'][0]
        bad = self.http.post('/mcp/oauth/token/', {'grant_type': 'authorization_code', 'code': code, 'client_id': cid,
                                                   'redirect_uri': CB, 'code_verifier': 'w' * 50})
        self.assertEqual(bad.json()['error'], 'invalid_grant')
        ok = self.http.post('/mcp/oauth/token/', {'grant_type': 'authorization_code', 'code': code, 'client_id': cid,
                                                  'redirect_uri': CB, 'code_verifier': VERIFIER})
        self.assertEqual(ok.status_code, 200)
        body = ok.json()
        self.assertEqual(body['token_type'], 'Bearer')
        # التوكن نفسه مش متخزّن — بس الـ hash
        self.assertFalse(AccessToken.objects.filter(access_hash=body['access_token']).exists())
        # نفس الكود تاني ⇒ مرفوض والتوكن اللي طلع منه بيتلغي
        again = self.http.post('/mcp/oauth/token/', {'grant_type': 'authorization_code', 'code': code,
                                                     'client_id': cid, 'redirect_uri': CB, 'code_verifier': VERIFIER})
        self.assertEqual(again.json()['error'], 'invalid_grant')
        self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 401)

    def test_refresh_rotates_and_old_refresh_dies(self):
        cid, body = self.connect()
        r = self.http.post('/mcp/oauth/token/', {'grant_type': 'refresh_token', 'client_id': cid,
                                                 'refresh_token': body['refresh_token']})
        self.assertEqual(r.status_code, 200)
        new = r.json()
        self.assertEqual(self.rpc(new['access_token'], 'ping').status_code, 200)
        self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 401)
        r2 = self.http.post('/mcp/oauth/token/', {'grant_type': 'refresh_token', 'client_id': cid,
                                                  'refresh_token': body['refresh_token']})
        self.assertEqual(r2.json()['error'], 'invalid_grant')

    def test_revoke(self):
        cid, body = self.connect()
        self.http.post('/mcp/oauth/revoke/', {'client_id': cid, 'token': body['access_token']})
        self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 401)

    @override_settings(CLAUDE_CONNECTOR_ENABLED=False)
    def test_kill_switch(self):
        self.assertEqual(self.http.get('/.well-known/oauth-authorization-server').status_code, 404)
        self.assertEqual(self.http.post('/mcp/', '{}', content_type='application/json').status_code, 404)


class McpEndpointTests(ConnectorTestBase):
    def test_no_token_is_401_with_metadata_hint(self):
        r = self.http.post('/mcp/', json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'}),
                           content_type='application/json')
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="https://mousstec.test/.well-known/oauth-protected-resource"',
                      r['WWW-Authenticate'])
        self.assertEqual(self.rpc('nope', 'ping').status_code, 401)

    def test_get_not_allowed(self):
        self.assertEqual(self.http.get('/mcp/').status_code, 405)

    def test_token_stops_working_when_user_loses_superuser(self):
        _, body = self.connect()
        self.owner.is_superuser = False
        self.owner.save()
        self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 401)

    def test_initialize_list_and_notifications(self):
        _, body = self.connect()
        r = self.rpc(body['access_token'], 'initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                                           'clientInfo': {'name': 'claude-ai'}})
        res = r.json()['result']
        self.assertEqual(res['protocolVersion'], '2025-03-26')
        self.assertIn('tools', res['capabilities'])
        n = self.http.post('/mcp/', json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}),
                           content_type='application/json', HTTP_AUTHORIZATION=f"Bearer {body['access_token']}")
        self.assertEqual(n.status_code, 202)
        names = {t['name'] for t in self.rpc(body['access_token'], 'tools/list').json()['result']['tools']}
        self.assertEqual(names, set(tools.TOOLS))
        self.assertEqual(self.rpc(body['access_token'], 'nope/x').json()['error']['code'], -32601)

    def test_no_dangerous_tools(self):
        for name in tools.TOOLS:
            for word in ('delete', 'remove', 'password', 'role', 'refund', 'transfer', 'payout', 'confirm_receipt'):
                self.assertNotIn(word, name)
        writes = {n for n, t in tools.TOOLS.items() if t['write']}
        self.assertEqual(writes, {'add_customer_note', 'extend_trial', 'create_discount_code',
                                  'activate_paid_subscription', 'post_inbox_reply', 'start_inbox_thread',
                                  'reply_chat', 'set_chat_bot', 'suggest_robot_reply', 'set_robot_reply'})
        for n, t in tools.TOOLS.items():
            self.assertFalse(t['annotations']['destructiveHint'], n)

    def test_every_call_is_audited(self):
        _, body = self.connect()
        self.call(body['access_token'], 'search_customers', query='x')
        row = AuditLog.objects.filter(action='search_customers').get()
        self.assertTrue(row.ok)
        self.assertEqual(row.user, self.owner)
        self.assertEqual(row.arguments, {'query': 'x'})

    def test_rate_limit_calls(self):
        _, body = self.connect()
        with mock.patch.dict('claude_connector.security.LIMITS', {'call': (2, 60)}):
            self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 200)
            self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 200)
            self.assertEqual(self.rpc(body['access_token'], 'ping').status_code, 429)

    def test_write_limit(self):
        t = _tenant('mcp_wl')
        _, body = self.connect()
        with mock.patch.dict('claude_connector.security.LIMITS', {'write': (1, 3600)}):
            self.assertFalse(self.call(body['access_token'], 'add_customer_note', customer_id=t.pk, note='1')['isError'])
            res = self.call(body['access_token'], 'add_customer_note', customer_id=t.pk, note='2')
            self.assertTrue(res['isError'])
        self.assertEqual(CustomerNote.objects.filter(tenant=t).count(), 1)

    def test_bad_tokens_from_one_ip_get_throttled(self):
        with mock.patch.dict('claude_connector.security.LIMITS', {'bad_token': (3, 300)}):
            codes = [self.rpc('bad', 'ping').status_code for _ in range(5)]
        self.assertEqual(codes[-1], 429)


class ToolTests(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        _, body = self.connect()
        self.access = body['access_token']
        self.trial = _tenant('mcp_trial', name='مطبعة النور', status='trial', industry='printing',
                             trial_ends_at=timezone.localdate() + timedelta(days=2))

    def data(self, res):
        self.assertFalse(res['isError'], res)
        return res['structuredContent']

    def test_search_and_get_customer(self):
        found = self.data(self.call(self.access, 'search_customers', query='النور'))
        self.assertEqual([c['customer_id'] for c in found['customers']], [self.trial.pk])
        with mock.patch('clients.services.trial_watch.tenant_activity', return_value={
                'last_login': None, 'docs_7d': 0, 'docs_total': 0, 'last_doc': None}):
            c = self.data(self.call(self.access, 'get_customer', customer_id=self.trial.pk))
        self.assertEqual(c['status'], 'trial')
        self.assertIn('discount_codes', c)
        self.assertTrue(self.call(self.access, 'get_customer', customer_id=999999)['isError'])

    def test_system_health(self):
        with mock.patch('clients.services.ops_alerts.collect_checks',
                        return_value=[{'name': 'Database', 'status': 'ok', 'detail': 'ok'}]):
            h = self.data(self.call(self.access, 'system_health'))
        self.assertTrue(h['healthy'])
        self.assertIsNotNone(h['errors_last_24h'])
        self.assertEqual(h['top_open_errors_24h'], [])
        self.assertEqual(h['server_errors_24h'], 0)

    def test_system_health_separates_bot_noise(self):
        from clients.models import SystemErrorLog
        SystemErrorLog.objects.create(path='/.env', method='GET', status_code=403, fingerprint='bot', is_resolved=True)
        SystemErrorLog.objects.create(path='/x/', method='GET', status_code=500, fingerprint='real',
                                      exception_class='KeyError')
        with mock.patch('clients.services.ops_alerts.collect_checks', return_value=[]):
            h = self.data(self.call(self.access, 'system_health'))
        self.assertEqual((h['errors_last_24h'], h['needs_attention_24h'], h['auto_closed_noise_24h'],
                          h['server_errors_24h']), (2, 1, 1, 1))
        self.assertEqual(h['by_status_24h'], {'403': 1, '500': 1})
        self.assertEqual([g['exception'] for g in h['top_open_errors_24h']], ['KeyError'])

    def test_recent_errors_grouped_without_private_data(self):
        from clients.models import SystemErrorLog
        for i in range(3):
            SystemErrorLog.objects.create(path=f'/printing/orders/{i}/?token=abc', method='GET', status_code=500,
                                          exception_class='KeyError', message="'x'", fingerprint='aaa',
                                          traceback='Traceback\n  File "a.py"\nKeyError: x',
                                          request_data={'password': 'p'}, ip_address='1.2.3.4', username='u')
        SystemErrorLog.objects.create(path='/b/', method='POST', status_code=403, fingerprint='bbb')
        r = self.data(self.call(self.access, 'recent_errors', hours=24))
        self.assertEqual(r['total'], 4)
        top = r['groups'][0]
        self.assertEqual((top['count'], top['exception'], top['example_path']), (3, 'KeyError', '/printing/orders/2/'))
        self.assertIn('KeyError: x', top['traceback_tail'])
        blob = str(r)
        for secret in ('token=abc', '1.2.3.4', "'password'"):
            self.assertNotIn(secret, blob)
        self.assertEqual(sum(h['count'] for h in r['per_hour']), 4)

    def test_read_lists(self):
        for name in ('list_quote_requests', 'list_print_shops', 'list_payment_receipts'):
            self.data(self.call(self.access, name))
        with mock.patch('clients.services.trial_watch.trial_rows', return_value=[]):
            self.assertEqual(self.data(self.call(self.access, 'list_trial_followups'))['count'], 0)

    def test_note(self):
        self.data(self.call(self.access, 'add_customer_note', customer_id=self.trial.pk, note='كلمته وهيرد بكرة'))
        self.assertEqual(CustomerNote.objects.get(tenant=self.trial).note, 'كلمته وهيرد بكرة')
        self.assertTrue(self.call(self.access, 'add_customer_note', customer_id=self.trial.pk, note=' ')['isError'])

    def test_extend_trial_limits(self):
        r = self.data(self.call(self.access, 'extend_trial', customer_id=self.trial.pk, days=7, reason='طلب'))
        self.assertEqual(r['trial_ends_at'], str(timezone.localdate() + timedelta(days=9)))
        self.assertTrue(self.call(self.access, 'extend_trial', customer_id=self.trial.pk, days=15)['isError'])
        self.data(self.call(self.access, 'extend_trial', customer_id=self.trial.pk, days=14))   # ⇒ ٢٣ يوم
        # مايعدّيش ٣٠ يوم من النهارده
        self.assertTrue(self.call(self.access, 'extend_trial', customer_id=self.trial.pk, days=14)['isError'])
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.trial_ends_at, timezone.localdate() + timedelta(days=23))

    def test_extend_trial_refuses_paying_and_fraud(self):
        paid = _tenant('mcp_paid', status='active', subscription_end_date=timezone.localdate() + timedelta(days=20))
        self.assertTrue(self.call(self.access, 'extend_trial', customer_id=paid.pk, days=3)['isError'])
        fraud = _tenant('mcp_fraud', status='trial', is_fraud_flagged=True,
                        trial_ends_at=timezone.localdate())
        self.assertTrue(self.call(self.access, 'extend_trial', customer_id=fraud.pk, days=3)['isError'])

    def test_discount_capped_at_40_percent_on_server(self):
        from clients.models import Coupon
        res = self.call(self.access, 'create_discount_code', customer_id=self.trial.pk, percent=41)
        self.assertTrue(res['isError'])
        self.assertFalse(Coupon.objects.filter(code__startswith=f'CL-{self.trial.pk}-').exists())
        ok = self.data(self.call(self.access, 'create_discount_code', customer_id=self.trial.pk, percent=40,
                                 min_months=3))
        c = Coupon.objects.get(code=ok['code'])
        self.assertEqual((c.percent_off, c.max_redemptions, c.min_months, c.industry), (40, 1, 3, 'printing'))
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.signup_coupon, ok['code'])
        # كود جديد بيقفل القديم
        ok2 = self.data(self.call(self.access, 'create_discount_code', customer_id=self.trial.pk, percent=20))
        c.refresh_from_db()
        self.assertFalse(c.is_active)
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.signup_coupon, ok2['code'])

    def test_discount_keeps_referral_coupon(self):
        from clients.models import Client
        Client.objects.filter(pk=self.trial.pk).update(signup_coupon='FRIEND10')
        ok = self.data(self.call(self.access, 'create_discount_code', customer_id=self.trial.pk, percent=10))
        self.assertFalse(ok['applied_automatically_at_checkout'])
        self.trial.refresh_from_db()
        self.assertEqual(self.trial.signup_coupon, 'FRIEND10')

    def _receipt(self, **kw):
        from clients.models import ManualPaymentReceipt
        defaults = dict(purchase_type='subscription', purchase_id=1, amount=Decimal('500'),
                        sender_phone='01011112222', txn_reference='TX-' + uuid.uuid4().hex[:6], tenant=self.trial)
        defaults.update(kw)
        return ManualPaymentReceipt.objects.create(**defaults)

    def test_activation_refuses_unconfirmed_receipt(self):
        r = self._receipt(status='pending')
        with mock.patch('clients.services.platform_billing.settle_issued_invoice') as settle:
            res = self.call(self.access, 'activate_paid_subscription', receipt_code=str(r.receipt_code))
        self.assertTrue(res['isError'])
        settle.assert_not_called()
        # «متأكد» من غير أدمن راجعه ⇒ برضه لأ
        r2 = self._receipt(status='confirmed')
        with mock.patch('clients.services.platform_billing.settle_issued_invoice') as settle:
            self.assertTrue(self.call(self.access, 'activate_paid_subscription',
                                      receipt_code=str(r2.receipt_code))['isError'])
        settle.assert_not_called()
        design = self._receipt(purchase_type='design', status='confirmed', reviewed_by=self.owner)
        self.assertTrue(self.call(self.access, 'activate_paid_subscription',
                                  receipt_code=str(design.receipt_code))['isError'])

    def test_activation_settles_admin_confirmed_receipt(self):
        from clients.models import ManualPaymentReceipt
        r = self._receipt(status='confirmed', reviewed_by=self.owner)
        inv = SimpleNamespace(status='issued', tenant=self.trial, invoice_number='INV-9')
        with mock.patch.object(ManualPaymentReceipt, 'get_purchase_object', return_value=inv), \
                mock.patch('clients.services.platform_billing.settle_issued_invoice') as settle:
            res = self.data(self.call(self.access, 'activate_paid_subscription', receipt_code=str(r.receipt_code)))
        settle.assert_called_once()
        self.assertEqual(res['invoice'], 'INV-9')
        self.assertTrue(AuditLog.objects.filter(action='activate_paid_subscription', ok=True, is_write=True).exists())


PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
       b'\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82')


class AgentInboxTests(ConnectorTestBase):
    """📨 صندوق الوكلاء: instinct بحساب محدود، وClaude من الوصلة."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        from claude_connector.models import INBOX_GROUP
        self.group, _ = Group.objects.get_or_create(name=INBOX_GROUP)
        self.agent = get_user_model().objects.create_user('instinct_agent', password='Str0ng-pass-123')
        self.agent.groups.add(self.group)
        self.browser = HttpClient()

    def login_agent(self):
        r = self.browser.post('/agent-inbox/login/', {'username': 'instinct_agent', 'password': 'Str0ng-pass-123'})
        self.assertEqual(r.status_code, 302, r.content[:400])
        self.assertEqual(r['Location'], '/agent-inbox/')

    def test_group_exists_from_migration(self):
        from django.contrib.auth.models import Group
        self.assertTrue(Group.objects.filter(name='agent_inbox_only').exists())

    def test_login_page_and_anonymous_redirect(self):
        self.assertEqual(self.browser.get('/agent-inbox/login/').status_code, 200)
        r = self.browser.get('/agent-inbox/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/agent-inbox/login/', r['Location'])

    def test_normal_user_cannot_log_in_to_inbox(self):
        get_user_model().objects.create_user('random_user', password='Str0ng-pass-123')
        r = self.browser.post('/agent-inbox/login/', {'username': 'random_user', 'password': 'Str0ng-pass-123'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.browser.session)

    def test_agent_sees_only_the_inbox(self):
        self.login_agent()
        self.assertEqual(self.browser.get('/agent-inbox/').status_code, 200)
        for path in ('/superadmin/', '/secure-portal/', '/superadmin/trials/', '/pricing/'):
            r = self.browser.get(path)
            self.assertEqual(r.status_code, 302, path)
            self.assertEqual(r['Location'], '/agent-inbox/', path)
        self.assertEqual(self.browser.post('/superadmin/').status_code, 403)

    def test_agent_token_cannot_be_used_for_mcp_or_oauth(self):
        self.login_agent()
        cid = self.register().json()['client_id']
        r = self.browser.get('/mcp/oauth/authorize/', self.auth_params(cid))
        self.assertEqual(r['Location'], '/agent-inbox/')
        self.assertFalse(AuthorizationCode.objects.exists())

    def test_agent_writes_and_claude_reads_and_replies(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.login_agent()
        r = self.browser.post('/agent-inbox/', {
            'subject': 'تحويل عميل', 'body': 'العميل بعت صورة التحويل',
            'attachment': SimpleUploadedFile('t.png', PNG, content_type='image/png')})
        self.assertEqual(r.status_code, 302)
        thread_url = r['Location']
        _, body = self.connect()
        access = body['access_token']
        listed = self.call(access, 'list_inbox_threads')['structuredContent']
        self.assertEqual(listed['count'], 1)
        tid = listed['threads'][0]['thread_id']
        res = self.call(access, 'read_inbox_thread', thread_id=tid)
        self.assertEqual(res['structuredContent']['messages'][0]['author'], 'instinct_agent')
        self.assertEqual([c['type'] for c in res['content']], ['text', 'image'])
        self.assertNotIn('_images', res['structuredContent'])
        reply = self.call(access, 'post_inbox_reply', thread_id=tid, body='تمام، هراجعه', mark_answered=True)
        self.assertFalse(reply['isError'])
        # بعد رد Claude مابقتش «محتاجة رد»
        self.assertEqual(self.call(access, 'list_inbox_threads')['structuredContent']['count'], 0)
        page = self.browser.get(thread_url)
        self.assertContains(page, 'تمام، هراجعه')
        self.assertContains(page, '(Claude)')
        # الوكيل يرد ⇒ ترجع مفتوحة
        self.browser.post(thread_url, {'body': 'شكراً'})
        self.assertEqual(self.call(access, 'list_inbox_threads')['structuredContent']['count'], 1)
        self.assertTrue(AuditLog.objects.filter(action='post_inbox_reply', is_write=True).exists())

    def test_instinct_posts_for_gemini_with_an_image(self):
        """Gemini في الفريق من غير حساب: instinct بيعلّم «من Gemini» وClaude يشوف مين قال إيه."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.login_agent()
        r = self.browser.post('/agent-inbox/', {
            'subject': 'رأي Gemini في التصميم', 'body': 'شايف اللون الأزرق أحسن', 'from_gemini': '1',
            'attachment': SimpleUploadedFile('g.png', PNG, content_type='image/png')})
        self.assertEqual(r.status_code, 302)
        self.browser.post(r['Location'], {'body': 'وأنا موافقه'})
        _, body = self.connect()
        tid = self.call(body['access_token'], 'list_inbox_threads')['structuredContent']['threads'][0]['thread_id']
        msgs = self.call(body['access_token'], 'read_inbox_thread', thread_id=tid)['structuredContent']['messages']
        self.assertEqual([m['author'] for m in msgs], ['Gemini (عن طريق instinct_agent)', 'instinct_agent'])
        self.assertContains(self.browser.get(r['Location']), 'Gemini (عن طريق instinct_agent)')

    def test_claude_starts_thread(self):
        _, body = self.connect()
        res = self.call(body['access_token'], 'start_inbox_thread', subject='طلب سعر', body='١٠٠٠ كارت')
        self.assertFalse(res['isError'])
        self.login_agent()
        self.assertContains(self.browser.get('/agent-inbox/'), 'طلب سعر')
        self.assertTrue(self.call(body['access_token'], 'start_inbox_thread', subject=' ', body='x')['isError'])

    def test_attachment_type_is_checked_from_content(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.login_agent()
        r = self.browser.post('/agent-inbox/', {
            'subject': 'x', 'body': 'y',
            'attachment': SimpleUploadedFile('evil.png', b'<html><script>alert(1)</script>', content_type='image/png')})
        self.assertEqual(r.status_code, 200)
        from claude_connector.models import InboxThread
        self.assertFalse(InboxThread.objects.exists())

    def test_file_needs_login_and_is_served_safely(self):
        from claude_connector.inbox import start_thread
        t = start_thread(subject='s', body='b', author_name='x', attachment=('a.png', 'image/png', PNG))
        mid = t.messages.get().pk
        anon = HttpClient().get(f'/agent-inbox/file/{mid}/')
        self.assertEqual(anon.status_code, 302)
        self.login_agent()
        r = self.browser.get(f'/agent-inbox/file/{mid}/')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], 'image/png')
        self.assertEqual(r['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(r.content, PNG)

    def test_superadmin_can_use_inbox(self):
        self.browser.force_login(self.owner)
        self.assertEqual(self.browser.get('/agent-inbox/').status_code, 200)
        self.assertEqual(self.browser.get('/superadmin/').status_code, 200)


class TeamSpaceTests(ConnectorTestBase):
    """🎯 مساحة الفريق: أقسام بالمجموعات + أهداف بتقدّم من البيانات الحقيقية."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        self.agent = get_user_model().objects.create_user('team_agent', password='Str0ng-pass-123')
        self.agent.groups.add(Group.objects.get(name='agent_inbox_only'))
        self.browser = HttpClient()
        self.browser.force_login(self.agent)

    def test_sections_follow_groups(self):
        from django.contrib.auth.models import Group
        self.assertEqual(self.browser.get('/agent-inbox/goals/').status_code, 403)
        self.assertEqual(self.browser.get('/agent-inbox/trials/').status_code, 403)
        self.assertNotContains(self.browser.get('/agent-inbox/'), '/agent-inbox/goals/')
        self.agent.groups.add(Group.objects.get(name='team_goals'))
        self.assertEqual(self.browser.get('/agent-inbox/goals/').status_code, 200)
        self.assertContains(self.browser.get('/agent-inbox/'), '/agent-inbox/goals/')
        self.assertEqual(self.browser.get('/agent-inbox/trials/').status_code, 403)

    def test_only_superuser_edits_goals(self):
        from django.contrib.auth.models import Group
        from claude_connector.models import TeamGoal
        self.agent.groups.add(Group.objects.get(name='team_goals'))
        self.browser.post('/agent-inbox/goals/', {'orders': '5'})
        self.assertFalse(TeamGoal.objects.exists())
        owner = HttpClient()
        owner.force_login(self.owner)
        owner.post('/agent-inbox/goals/', {'orders': '120', 'new_paid_subscribers': '12'})
        self.assertEqual(TeamGoal.objects.get(metric='orders').target, 120)

    def test_goal_progress_from_real_data(self):
        from clients.models import CatalogQuoteRequest, PlatformInvoice
        from claude_connector import team
        t1 = _tenant('mcp_g1', status='active')
        t2 = _tenant('mcp_g2', status='active')
        now = timezone.now()
        fields = {f.name for f in PlatformInvoice._meta.get_fields()}
        from clients.models import Plan
        from clients.services import platform_billing as pb
        plan = Plan.objects.update_or_create(slug='mcp-goal-plan', defaults=dict(
            name='Goal', industry='printing', monthly_price=Decimal('500'), is_active=True))[0]
        rev = pb._revision_for(plan)

        def inv(t, paid_at, n):
            d = timezone.localdate(paid_at)
            kw = dict(tenant=t, status='paid', paid_at=paid_at, subtotal=Decimal('500'), total=Decimal('500'),
                      invoice_number=f'T-{t.pk}-{n}', period_start=d, period_end=d + timedelta(days=30),
                      billing_cycle_months=1, plan_revision=rev)
            return PlatformInvoice.objects.create(**{k: v for k, v in kw.items() if k in fields})
        inv(t1, now, 1)                          # أول دفع الشهر ده ⇒ مشترك جديد
        inv(t2, now - timedelta(days=70), 1)     # كان مشترك قبل كده ⇒ تجديد مش جديد
        inv(t2, now, 2)
        req = dict(sector='printing', name='x', phone='01000000001', item_title='كروت')
        req = {k: v for k, v in req.items() if k in {f.name for f in CatalogQuoteRequest._meta.get_fields()}}
        CatalogQuoteRequest.objects.create(status='done', **req)
        CatalogQuoteRequest.objects.create(status='new', **req)
        g = {row['metric']: row for row in team.goals()['goals']}
        self.assertEqual(g['new_paid_subscribers']['value'], 1)
        self.assertEqual(g['new_paid_subscribers']['target'], 10)
        self.assertEqual(g['orders']['value'], 1)
        self.assertEqual(g['orders']['detail']['still_open_requests_this_month'], 1)
        _, body = self.connect()
        res = self.call(body['access_token'], 'get_team_goals')
        self.assertFalse(res['isError'])
        self.assertEqual(res['structuredContent']['goals'][1]['target'], 100)

    def test_trials_section_adds_note(self):
        from django.contrib.auth.models import Group
        self.agent.groups.add(Group.objects.get(name='team_trials'))
        t = _tenant('mcp_tr', status='trial', trial_ends_at=timezone.localdate() + timedelta(days=3))
        row = {'tenant': t, 'days_left': 3, 'verdict': 'closing', 'verdict_label': 'قربت تخلص', 'wa_phone': '201000000000',
               'last_login': None, 'docs_7d': 0, 'docs_total': 0, 'last_doc': None, 'error': ''}
        with mock.patch('clients.services.trial_watch.trial_rows', return_value=[row]):
            self.assertContains(self.browser.get('/agent-inbox/trials/'), t.name)
            self.browser.post('/agent-inbox/trials/', {'customer_id': t.pk, 'note': 'كلمته الساعة ١٠'})
        n = CustomerNote.objects.get(tenant=t)
        self.assertEqual((n.note, n.author), ('كلمته الساعة ١٠', 'team_agent'))


class AddUserGroupsTests(ConnectorTestBase):
    """🐛 [FIX]: صفحة «Add user» على المنصة فيها المجموعات من الأول (لحساب instinct)."""

    def test_platform_add_user_page_lists_team_groups(self):
        from django.contrib.auth.models import Group
        Group.objects.get_or_create(name='agent_inbox_only')
        browser = HttpClient()
        browser.force_login(self.owner)
        from erp_core.urls import ADMIN_URL
        r = browser.get(f'/{ADMIN_URL}/auth/user/add/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('name="groups"', html)
        self.assertIn('agent_inbox_only', html)

    def test_add_user_with_group_saves_the_group(self):
        from django.contrib.auth.models import Group
        g, _ = Group.objects.get_or_create(name='agent_inbox_only')
        browser = HttpClient()
        browser.force_login(self.owner)
        from erp_core.urls import ADMIN_URL
        r = browser.post(f'/{ADMIN_URL}/auth/user/add/', {
            'username': 'team_member_x', 'password1': 'Sx9-long-pass-7781', 'password2': 'Sx9-long-pass-7781',
            'usable_password': 'true', 'groups': [g.pk], '_save': 'Save'})
        self.assertEqual(r.status_code, 302, r.content[:600])
        u = get_user_model().objects.get(username='team_member_x')
        self.assertEqual(list(u.groups.values_list('name', flat=True)), ['agent_inbox_only'])
        self.assertFalse(u.is_staff or u.is_superuser)
