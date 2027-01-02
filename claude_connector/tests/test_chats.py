"""💬 محادثات «مركز التحكم»: القراية والرد، والحدود اللي مابتتعدّاش."""
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from claude_connector import tools
from messenger_bot.models import ConversationLog

SEND = 'messenger_bot.services.facebook_api.send_text_message'


class MoussChatsTests(TestCase):
    def setUp(self):
        self.log = ConversationLog.objects.create(sender_id='555', user_message='السعر كام؟', bot_response='أهلا')

    def call(self, name, **args):
        return tools.TOOLS[name]['fn'](args, {})

    def test_list_and_read(self):
        row = self.call('list_chats', shop='mousstec')['threads'][0]
        self.assertEqual((row['phone'], row['canReply']), ('555', True))
        msgs = self.call('read_chat', shop='mousstec', phone='555')['messages']
        self.assertEqual([m['dir'] for m in msgs], ['in', 'out'])

    def test_reply_is_sent_and_kept(self):
        with mock.patch(SEND) as send:
            self.call('reply_chat', shop='mousstec', phone='555', text='بـ ١٠٠')
        send.assert_called_once_with('555', 'بـ ١٠٠')
        self.assertEqual(self.call('read_chat', shop='mousstec', phone='555')['messages'][-1]['by'], 'سعيد')

    def test_no_reply_after_a_day_or_to_a_stranger(self):
        ConversationLog.objects.filter(pk=self.log.pk).update(created_at=timezone.now() - timedelta(hours=25))
        with mock.patch(SEND) as send:
            for phone in ('555', '999'):
                with self.assertRaises(tools.ToolError):
                    self.call('reply_chat', shop='mousstec', phone=phone, text='x')
        send.assert_not_called()


@override_settings(FIXIT_SYNC_URL='https://example.test/api/sync', FIXIT_SYNC_SECRET='s')
class FixitChatsTests(TestCase):
    def post(self, status, data):
        return mock.patch('requests.post', return_value=SimpleNamespace(status_code=status, json=lambda: data))

    def test_asks_the_site_with_the_secret(self):
        with self.post(200, {'threads': [{'phone': '201'}]}) as post:
            out = tools.TOOLS['list_chats']['fn']({'shop': 'fixit'}, {})
        self.assertEqual(out['count'], 1)
        self.assertEqual(post.call_args.args[0], 'https://example.test/api/whatsapp')
        self.assertEqual(post.call_args.kwargs['headers'], {'X-Sync-Secret': 's'})

    def test_the_sites_refusal_reaches_the_owner(self):
        with self.post(409, {'error': 'عدّى 24 ساعة'}):
            with self.assertRaisesMessage(tools.ToolError, 'عدّى 24 ساعة'):
                tools.TOOLS['reply_chat']['fn']({'shop': 'fixit', 'phone': '201', 'text': 'x'}, {})
