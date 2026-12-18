"""🔔 إيميل MOZ-TEAM أول ما حد يكتب: متجمّع، فيه الكاتب والكلام واللينك، وماحدش بيغرق."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings

from claude_connector import inbox, notify, tasks
from claude_connector.tests.test_connector import ConnectorTestBase


class TeamNotifyTests(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        self.agent = get_user_model().objects.create_user('instinct_n', password='Str0ng-pass-123')

    def _write(self, *bodies, thread=None, user=None):
        with self.captureOnCommitCallbacks(execute=True):
            if thread is None:
                thread = inbox.start_thread(subject='سعر ١٠٠٠ كارت', body=bodies[0], user=user or self.agent)
                bodies = bodies[1:]
            for b in bodies:
                inbox.post_message(thread, body=b, user=user or self.agent)
        return thread

    def test_burst_schedules_one_email(self):
        with mock.patch.object(tasks.send_team_notification, 'apply_async') as aa:
            t = self._write('أول رسالة', 'تانية', 'تالتة')
        aa.assert_called_once()
        self.assertEqual(aa.call_args.args[0], (t.pk,))
        self.assertEqual(aa.call_args.kwargs['queue'], 'notifications')

    def test_one_email_with_everything(self):
        with mock.patch.object(tasks.send_team_notification, 'apply_async'):
            t = self._write('أول رسالة', 'تانية')
        self.assertTrue(notify.send_now(t.pk))
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertTrue(m.subject.startswith('MOZ-TEAM: سعر ١٠٠٠ كارت'))
        self.assertIn('instinct_n', m.subject)
        self.assertIn('أول رسالة', m.body)
        self.assertIn('تانية', m.body)
        self.assertIn(f'https://mousstec.com/agent-inbox/{t.pk}/', m.body)
        self.assertEqual(m.to, ['owner_mcp@test.com'])          # إيميل صاحب المنصة
        # مفيش جديد ⇒ مفيش إيميل تاني
        self.assertFalse(notify.send_now(t.pk))
        self.assertEqual(len(mail.outbox), 1)
        # رسالة جديدة بعد كده ⇒ إيميل فيه الجديدة بس
        with mock.patch.object(tasks.send_team_notification, 'apply_async') as aa:
            self._write('رد Saeed', thread=t, user=self.owner)
        aa.assert_called_once()
        notify.send_now(t.pk)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('رد Saeed', mail.outbox[1].body)
        self.assertNotIn('أول رسالة', mail.outbox[1].body)

    @override_settings(TEAM_NOTIFY_EMAILS='a@x.test, b@x.test')
    def test_configured_recipients(self):
        self.assertEqual(notify.recipients(), ['a@x.test', 'b@x.test'])

    def test_falls_back_to_sending_now_when_celery_is_down(self):
        with mock.patch.object(tasks.send_team_notification, 'apply_async', side_effect=OSError('broker down')):
            self._write('مستعجل')
        self.assertEqual(len(mail.outbox), 1)

    def test_email_failure_never_breaks_the_message(self):
        with mock.patch.object(tasks.send_team_notification, 'apply_async', side_effect=OSError('x')), \
                mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('smtp down')):
            t = self._write('الرسالة لازم تتحفظ')
        self.assertTrue(t.messages.filter(body='الرسالة لازم تتحفظ').exists())
