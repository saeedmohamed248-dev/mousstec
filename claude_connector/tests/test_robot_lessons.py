"""🎓 تعليم موس: الاقتراح مابيتقالش قبل الموافقة، ومفيش أسعار محفوظة، والسؤال اللي اتعلّمه مابيرجعش."""
from django.db import connection
from django.test import override_settings

from claude_connector import tools
from inventory.tests.base import ERPTenantTestCase
from inventory.tests.factories import make_branch
from robot import replies
from robot.models import RobotDevice, RobotReply, RobotUnderstanding
from robot.understand import AGENT_TURN_STEP

Q = 'بتفتحوا في رمضان الفجر'


class RobotLessonsTests(ERPTenantTestCase):
    def setUp(self):
        connection.set_tenant(self.tenant)
        self.device = RobotDevice(name='موس', device_uid='esp-lessons', branch=make_branch(name='الرئيسي'))
        self.device.issue_token()
        self.device.save()
        over = override_settings(FIXIT_TENANT_SCHEMA=self.tenant.schema_name)
        over.enable()
        self.addCleanup(over.disable)

    def call(self, name, **args):
        return tools.TOOLS[name]['fn'](args, {})

    def heard(self, text, used=()):
        RobotUnderstanding.objects.create(device=self.device, step=AGENT_TURN_STEP, heard=text, source='gemini',
                                          fields={'said': text, 'reply': 'رد جيميناي', 'tools': list(used)})

    def test_suggest_approve_then_said_without_gemini(self):
        self.heard(Q)
        self.heard(Q)
        self.heard('عندك فلتر زيت بكام', used=[{'name': 'find_part'}])
        self.heard('كلمني على 01012345678')
        asked = self.call('list_robot_questions')['questions']
        self.assertEqual([(q['question'], q['times']) for q in asked], [(Q, 2)])
        got = self.call('suggest_robot_reply', questions=[Q], answer='لأ، بنفتح من الضهر في رمضان.')
        self.assertIsNone(replies.answer(Q, None))
        self.call('set_robot_reply', reply_id=got['reply_id'], active=True)
        self.assertEqual(replies.answer(Q, None)['answer'], 'لأ، بنفتح من الضهر في رمضان.')
        self.assertEqual(self.call('list_robot_questions')['questions'], [])
        self.call('set_robot_reply', reply_id=got['reply_id'], active=False)
        self.assertIsNone(replies.answer(Q, None))

    def test_prices_are_never_kept(self):
        with self.assertRaises(tools.ToolError):
            self.call('suggest_robot_reply', questions=['الفلتر بكام'], answer='بـ 450 جنيه')
        self.assertEqual(RobotReply.objects.count(), 0)
