"""👥 مهاجرة 0003: حساب Instinct اللي سعيد عمله بيدخل مجموعات الفريق — من غير ما نلمس أي حاجة تانية."""
import importlib

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

mig = importlib.import_module('claude_connector.migrations.0003_instinct_team_groups')


class InstinctGroupsMigrationTests(TestCase):
    def run_migration(self):
        mig.add_instinct_to_team(apps, connection.schema_editor())

    def test_adds_inbox_and_goals_groups_only(self):
        u = get_user_model().objects.create_user('Instinct', password='Keep-Th1s-Pass-99')
        self.run_migration()
        u.refresh_from_db()
        self.assertEqual(set(u.groups.values_list('name', flat=True)), {'agent_inbox_only', 'team_goals'})
        self.assertTrue(u.check_password('Keep-Th1s-Pass-99'))
        self.assertFalse(u.is_staff or u.is_superuser)

    def test_does_not_create_a_user(self):
        self.run_migration()
        self.assertFalse(get_user_model().objects.filter(username__iexact='instinct').exists())

    def test_leaves_an_admin_account_alone(self):
        u = get_user_model().objects.create_user('instinct', password='x', is_staff=True)
        self.run_migration()
        self.assertFalse(u.groups.exists())
