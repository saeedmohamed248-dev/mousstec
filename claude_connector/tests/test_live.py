"""⚡ مساحة الفريق لايف: الإشارات بعد الحفظ، ✓✓ القراءة، «بيكتب…»، ومين متصل — بنفس قواعد الدخول."""
import json
from unittest import mock

from asgiref.sync import async_to_sync, sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.test import Client as HttpClient, override_settings

from claude_connector import consumers, inbox, live
from claude_connector.models import InboxReadMark
from claude_connector.tests.test_connector import ConnectorTestBase

INMEM = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}


class LiveInboxTests(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        self.agent = get_user_model().objects.create_user('live_agent', password='Str0ng-pass-123')
        self.agent.groups.add(Group.objects.get(name='agent_inbox_only'))
        self.owner_c = HttpClient()
        self.owner_c.force_login(self.owner)
        self.agent_c = HttpClient()
        self.agent_c.force_login(self.agent)

    def test_new_message_signals_after_commit_without_content(self):
        with mock.patch.object(live, 'broadcast') as b, self.captureOnCommitCallbacks(execute=True):
            t = inbox.start_thread(subject='سعر كروت', body='سر العميل هنا', user=self.agent)
        b.assert_called_once()
        event = b.call_args[0][0]
        self.assertEqual(event['kind'], 'message')
        self.assertEqual(event['thread'], t.pk)
        self.assertNotIn('سر العميل', json.dumps(event, ensure_ascii=False))

    def test_read_ticks(self):
        t = inbox.start_thread(subject='اختبار', body='من صاحب المنصة', user=self.owner)
        r = self.owner_c.get(f'/agent-inbox/{t.pk}/')
        self.assertContains(r, 'class="tick"')            # ✓ اتبعتت ولسه محدش شافها
        self.assertNotContains(r, 'tick seen')
        self.agent_c.get(f'/agent-inbox/{t.pk}/')          # الوكيل فتح المحادثة
        self.assertTrue(InboxReadMark.objects.filter(thread=t, user=self.agent).exists())
        r = self.owner_c.get(f'/agent-inbox/{t.pk}/')
        self.assertContains(r, 'tick seen')               # ✓✓
        self.assertContains(r, 'live_agent')

    def test_page_has_live_parts(self):
        t = inbox.start_thread(subject='x', body='y', user=self.owner)
        r = self.agent_c.get(f'/agent-inbox/{t.pk}/')
        self.assertContains(r, 'id="live-msgs"')
        self.assertContains(r, '/ws/agent-inbox/')
        self.assertContains(r, 'presence-data')
        self.assertContains(self.agent_c.get('/agent-inbox/'), 'id="live-list"')

    def test_presence(self):
        live.touch_online(self.agent)
        people = {p['name']: p for p in live.presence()}
        self.assertTrue(people['live_agent']['online'])
        live.went_offline(self.agent)
        people = {p['name']: p for p in live.presence()}
        self.assertFalse(people['live_agent']['online'])
        self.assertIsNotNone(people['live_agent']['last_seen'])
        self.assertNotIn('staff_mcp@test.com', people)    # staff مش في الفريق

    def test_socket_access_rules(self):
        outsider = get_user_model().objects.create_user('outsider_ws', password='Str0ng-pass-123')
        self.assertTrue(consumers._allowed(self.agent))
        self.assertTrue(consumers._allowed(self.owner))
        self.assertFalse(consumers._allowed(outsider))
        self.assertFalse(consumers._allowed(self.staff))
        self.assertFalse(consumers._allowed(AnonymousUser()))
        self.agent.is_active = False
        self.assertFalse(consumers._allowed(self.agent))


@override_settings(CHANNEL_LAYERS=INMEM)
class LiveSocketTests(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        self.agent = get_user_model().objects.create_user('sock_agent', first_name='Instinct',
                                                          password='Str0ng-pass-123')
        self.agent.groups.add(Group.objects.get(name='agent_inbox_only'))
        # جوه TestCase الداتابيز على نفس الـ thread، وChannels بيقفل الوصلة بعد كل حدث — بنمنع ده هنا بس
        async def _noop():
            return None
        for p in (mock.patch.object(consumers, 'db', lambda f: sync_to_async(f, thread_sensitive=True)),
                  mock.patch('channels.consumer.aclose_old_connections', _noop),
                  mock.patch('channels.generic.websocket.aclose_old_connections', _noop)):
            p.start()
            self.addCleanup(p.stop)

    def comm(self, user, schema='public'):
        c = WebsocketCommunicator(consumers.TeamInboxConsumer.as_asgi(), '/ws/agent-inbox/')
        c.scope['user'] = user
        c.scope['schema_name'] = schema
        return c

    def test_typing_and_presence(self):
        async def run():
            a, o = self.comm(self.agent), self.comm(self.owner)
            self.assertTrue((await a.connect())[0])
            first = json.loads(await a.receive_from())
            self.assertEqual(first['kind'], 'presence')
            self.assertTrue((await o.connect())[0])
            await o.receive_from()
            await a.receive_from()                          # presence بعد ما صاحب المنصة دخل
            await a.send_to(text_data=json.dumps({'type': 'typing', 'thread': 7, 'name': 'مزيف'}))
            got = json.loads(await o.receive_from())
            self.assertEqual(got, {'kind': 'typing', 'thread': 7, 'name': 'Instinct'})
            self.assertTrue(await a.receive_nothing(0.2))   # اللي بيكتب مابيوصلوش نفسه
            await a.disconnect()
            gone = json.loads(await o.receive_from())
            self.assertEqual(gone['kind'], 'presence')
            await o.disconnect()
        async_to_sync(run)()

    def test_rejects_outsiders_and_tenant_hosts(self):
        outsider = get_user_model().objects.create_user('ws_out', password='Str0ng-pass-123')

        async def run():
            for user, schema in ((AnonymousUser(), 'public'), (outsider, 'public'), (self.staff, 'public'),
                                 (self.agent, 'some_shop')):
                c = self.comm(user, schema)
                ok, _ = await c.connect()
                self.assertFalse(ok, (user, schema))
        async_to_sync(run)()

    def test_broadcast_reaches_socket(self):
        async def run():
            c = self.comm(self.agent)
            await c.connect()
            await c.receive_from()
            await sync_to_async(live.broadcast, thread_sensitive=True)({'kind': 'message', 'thread': 3})
            self.assertEqual(json.loads(await c.receive_from())['thread'], 3)
            await c.disconnect()
        async_to_sync(run)()
