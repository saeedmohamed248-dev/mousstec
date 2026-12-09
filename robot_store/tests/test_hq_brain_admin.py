"""🧠 صفحة «مخ موس المركزي» في السوبر أدمن (/superadmin/robots/brain/): لصاحب المنصة بس، والحفظ بيوصل المخ."""
from django.contrib.auth import get_user_model
from django.test import Client as HttpClient, TestCase, override_settings

from marketplace_c2c.tests.test_parts_order_lifecycle import _PublicDomainMixin
from robot_store.models import MoussBrain

User = get_user_model()


@override_settings(ALLOWED_HOSTS=['*'])
class HQBrainPageTests(_PublicDomainMixin, TestCase):

    def setUp(self):
        super().setUp()
        self.owner = User.objects.create_user('hq_owner', password='x', is_superuser=True, is_staff=True)
        self.c = HttpClient()
        self.c.force_login(self.owner)

    def test_owner_only(self):
        self.assertIn('/secure-portal/login/', HttpClient().get('/superadmin/robots/brain/')['Location'])
        staff = User.objects.create_user('hq_staff', password='x', is_staff=True)
        c = HttpClient()
        c.force_login(staff)
        self.assertEqual(c.get('/superadmin/robots/brain/').status_code, 403)

    def test_the_super_admins_home_has_a_tile_for_it(self):
        # 🐛 [FIX]: the brain was only linked from inside «طلبات الروبوتات» — the owner couldn't find it from home
        home = self.c.get('/superadmin/')
        self.assertEqual(home.status_code, 200)
        self.assertContains(home, 'href="/superadmin/robots/brain/"')

    def test_the_page_and_the_brain_for_every_robot(self):
        page = self.c.get('/superadmin/robots/brain/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'مخ موس المركزي')
        self.assertContains(page, 'موس سفيرنا')
        self.assertContains(self.c.get('/superadmin/robots/'), '/superadmin/robots/brain/')   # linked
        got = self.c.post('/superadmin/robots/brain/save/', {
            'instructions': 'متقولش أسعار منافسين', 'agent_model': 'gemini-flash-latest', 'exam_size': '500',
            'ambassador': 'on', 'ambassador_schema': 'hq_robot', 'pitch': 'الروبوت ببلاش أول شهر'})
        self.assertEqual(got.status_code, 302)
        row = MoussBrain.get()
        self.assertEqual((row.instructions, row.agent_model, row.exam_size, row.ambassador, row.ambassador_schema,
                          row.updated_by), ('متقولش أسعار منافسين', 'gemini-flash-latest', 200, True, 'hq_robot',
                                            'hq_owner'))
        self.c.post('/superadmin/robots/brain/save/', {'exam_size': 'x'})
        row.refresh_from_db()
        self.assertEqual((row.ambassador, row.exam_size), (False, 60))
