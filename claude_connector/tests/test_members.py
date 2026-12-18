"""👥 أعضاء الفريق: صاحب المنصة بس، أدوار جاهزة، ومفيش staff ولا superuser ولا لمس لحسابات الأدمن."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client as HttpClient

from claude_connector.tests.test_connector import ConnectorTestBase

STRONG = 'Mousstec-Team-2026!x'


class TeamMembersTests(ConnectorTestBase):
    def setUp(self):
        super().setUp()
        self.browser = HttpClient()
        self.browser.force_login(self.owner)

    def add(self, **over):
        data = {'action': 'add', 'name': 'Instinct Two', 'username': 'instinct2', 'role': 'agent',
                'password': STRONG, 'password2': STRONG}
        data.update(over)
        return self.browser.post('/agent-inbox/members/', data)

    def groups(self, user):
        return set(user.groups.values_list('name', flat=True))

    def test_owner_sees_tab_and_page(self):
        self.assertContains(self.browser.get('/agent-inbox/'), '/agent-inbox/members/')
        r = self.browser.get('/agent-inbox/members/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'name="password2"')

    def test_agent_cannot_open_or_post(self):
        agent = get_user_model().objects.create_user('agent_m', password=STRONG)
        agent.groups.add(Group.objects.get(name='agent_inbox_only'), Group.objects.get(name='team_goals'))
        c = HttpClient()
        c.force_login(agent)
        self.assertNotContains(c.get('/agent-inbox/'), '/agent-inbox/members/')
        self.assertEqual(c.get('/agent-inbox/members/').status_code, 403)
        r = c.post('/agent-inbox/members/', {'action': 'add', 'username': 'sneaky', 'role': 'agent',
                                             'password': STRONG, 'password2': STRONG})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(get_user_model().objects.filter(username='sneaky').exists())

    def test_add_member_with_role(self):
        r = self.add()
        self.assertEqual(r.status_code, 302)
        u = get_user_model().objects.get(username='instinct2')
        self.assertFalse(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertTrue(u.check_password(STRONG))
        self.assertEqual(u.first_name, 'Instinct Two')
        self.assertEqual(self.groups(u), {'agent_inbox_only', 'team_goals'})
        self.assertContains(self.browser.get(r['Location']), 'instinct2')
        # العضو الجديد يدخل مساحة الفريق والأهداف بس
        c = HttpClient()
        c.force_login(u)
        self.assertEqual(c.get('/agent-inbox/goals/').status_code, 200)
        self.assertEqual(c.get('/agent-inbox/trials/').status_code, 403)

    def test_cannot_smuggle_admin_flags(self):
        self.add(is_staff='on', is_superuser='on')
        u = get_user_model().objects.get(username='instinct2')
        self.assertFalse(u.is_staff or u.is_superuser)

    def test_rejects_weak_mismatched_duplicate_and_bad_role(self):
        self.assertEqual(self.add(password='123', password2='123').status_code, 200)
        self.assertEqual(self.add(password2='Other-pass-2026!').status_code, 200)
        self.assertEqual(self.add(role='superuser').status_code, 200)
        r = self.add(username='OWNER_MCP@test.com')
        self.assertContains(r, 'موجود قبل كده')
        self.assertNotContains(r, STRONG)
        self.assertFalse(get_user_model().objects.filter(username='instinct2').exists())

    def test_change_role_and_deactivate(self):
        self.add()
        u = get_user_model().objects.get(username='instinct2')
        self.browser.post('/agent-inbox/members/', {'action': 'role', 'user_id': u.pk, 'role': 'agent_trials'})
        self.assertEqual(self.groups(u), {'agent_inbox_only', 'team_goals', 'team_trials'})
        self.browser.post('/agent-inbox/members/', {'action': 'role', 'user_id': u.pk, 'role': 'inbox'})
        self.assertEqual(self.groups(u), {'agent_inbox_only'})
        self.browser.post('/agent-inbox/members/', {'action': 'deactivate', 'user_id': u.pk})
        u.refresh_from_db()
        self.assertFalse(u.is_active)
        c = HttpClient()
        c.force_login(u, backend='django.contrib.auth.backends.ModelBackend')
        self.assertEqual(c.get('/agent-inbox/').status_code, 302)   # الحساب الموقوف مايدخلش
        self.browser.post('/agent-inbox/members/', {'action': 'activate', 'user_id': u.pk})
        u.refresh_from_db()
        self.assertTrue(u.is_active)
        self.assertTrue(u.check_password(STRONG))   # الباسورد ماتلمسش

    def test_never_touches_admin_accounts(self):
        self.staff.groups.add(Group.objects.get(name='agent_inbox_only'))
        for action in ('deactivate', 'role'):
            self.browser.post('/agent-inbox/members/', {'action': action, 'user_id': self.staff.pk, 'role': 'inbox'})
            self.browser.post('/agent-inbox/members/', {'action': action, 'user_id': self.owner.pk, 'role': 'inbox'})
        self.staff.refresh_from_db()
        self.owner.refresh_from_db()
        self.assertTrue(self.staff.is_active and self.owner.is_active)
        self.assertFalse(self.owner.groups.exists())
        self.assertEqual(self.groups(self.staff), {'agent_inbox_only'})
