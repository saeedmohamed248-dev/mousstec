"""
🎭 «الروبوت الحي» + 🏪 محل التجربة:
* الديزاين الكلاسيك متقطّع طبقات: صفحة التجربة بترسم جسم + راس بتلف + عيون + لمبة (rig.js بيحرّكهم).
* setup_robot_store (بيتشغّل مع كل نشر): محل «جرّب موس» بأصناف وأرصدة، بيتربط بالتجربة أول مرة بس،
  وصور موس بتترفع مرة واحدة — اللي يتمسح من اللوحة مابيرجعش.
"""
import shutil
import tempfile
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import Client as HttpClient, TestCase, override_settings

from clients.tests.test_printing_customer_flow import _TenantDomainMixin
from inventory.tests.base import ERPTenantTestCase
from robot_store import rigs
from robot_store.management.commands import setup_robot_store as cmd
from robot_store.models import RobotDesign, RobotImage, RobotProduct, RobotStoreSettings


def _seeded():
    """موس والديزاين الكلاسيك (من المهاجرات) — ولو اختبار قبلنا مسح الجداول (flush) بنرجّعهم."""
    p = RobotProduct.objects.filter(slug='mouss').first() or RobotProduct.objects.create(
        slug='mouss', name='موس', tagline='روبوت المحل', description='.', has_builder=True, is_active=True)
    d = (RobotDesign.objects.filter(name='موس الكلاسيك').first()
         or RobotDesign.objects.create(name='موس الكلاسيك', rig='mouss-classic', sort_order=1))
    return p, d


class LiveRobotPageTests(_TenantDomainMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.c = HttpClient()
        _p, self.classic = _seeded()

    def test_classic_design_is_a_live_robot(self):
        self.assertEqual(self.classic.rig, 'mouss-classic')            # المهاجرة ربطته
        r = rigs.rig_for('mouss-classic')
        self.assertTrue(r['head_src'].endswith('rigs/mouss-classic/head.webp'))
        self.assertEqual(len(r['eyes_css']), 2)
        self.assertIsNone(rigs.rig_for(''))
        self.assertIsNone(rigs.rig_for('مش موجود'))

    def test_trial_page_draws_the_live_robot(self):
        with mock.patch('robot_store.demo._demo_ready', return_value=True):
            html = self.c.get(f'/robots/try/?product=mouss&design={self.classic.pk}').content.decode()
        for s in ('class="mrig"', 'data-rig="mouss-classic"', 'rigs/mouss-classic/head.webp',
                  'rigs/mouss-classic/body.webp', 'class="mrig-eye"', 'class="mrig-bar"', 'robot_store/rig.js',
                  'stage live', 'عندك فلتر زيت N20؟'):
            self.assertIn(s, html)
        self.assertEqual(html.count('class="mrig-eye"'), 2)
        self.assertNotIn('class="head-wrap"', html)

    def test_design_without_rig_keeps_the_turning_head(self):
        plain = RobotDesign.objects.create(name='موس الفضي', sort_order=5)
        html = self.c.get(f'/robots/try/?product=mouss&design={plain.pk}').content.decode()
        self.assertIn('class="head-wrap"', html)
        self.assertNotIn('class="mrig"', html)

    def test_builder_card_uses_the_robot_picture(self):
        html = self.c.get('/robots/mouss/').content.decode()
        self.assertIn('rigs/mouss-classic/full.webp', html)


class SetupCommandTests(ERPTenantTestCase):
    """المحل التجريبي هنا هو schema الاختبار نفسه (عشان مانعملش schema جديدة في الاختبار)."""

    def setUp(self):
        _seeded()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        s = RobotStoreSettings.load()
        s.demo_schema, s.demo_enabled = 'demo', True
        s.save()

    def _run(self, schema):
        with mock.patch.object(cmd, 'DEMO_SCHEMA', schema), override_settings(MEDIA_ROOT=self.media):
            call_command('setup_robot_store', stdout=StringIO())

    def test_catalog_is_added_once_with_stock(self):
        from inventory.models import Inventory, Product
        schema = connection.schema_name
        self._run(schema)
        connection.set_schema(schema)
        self.assertEqual(Product.objects.filter(part_number__startswith='MD-').count(), len(cmd.CATALOG))
        filt = Product.objects.get(part_number='MD-FO-N20')
        self.assertEqual(str(filt.retail_price), '420.00')
        self.assertEqual(sum(Inventory.objects.filter(product=filt).values_list('quantity', flat=True)), 25)
        self.assertFalse(Inventory.objects.filter(product__part_number='MD-MOUNT-F30', quantity__gt=0).exists())
        filt.retail_price = 999
        filt.save()
        self._run(schema)                                               # تاني: مابيكررش ولا بيرجّع السعر
        connection.set_schema(schema)
        self.assertEqual(Product.objects.filter(part_number__startswith='MD-').count(), len(cmd.CATALOG))
        self.assertEqual(Product.objects.get(part_number='MD-FO-N20').retail_price, 999)
        # المحل كان موجود ⇒ مش أول مرة ⇒ إعدادات التجربة زي ما هي
        self.assertEqual(RobotStoreSettings.load().demo_schema, 'demo')

    def test_first_time_links_the_trial_but_respects_a_later_switch_off(self):
        from clients.models import Client
        schema = 'mouss_demo_t'

        def fake_seed(name, **kw):
            self.assertEqual((name, kw['sub']), ('seed_demo', cmd.DEMO_SUB))
            self.assertGreater(len(kw['password']), 20)                  # كلمة سر عشوائية
            from django_tenants.utils import schema_context
            t = Client(schema_name=schema, name='x')
            t.auto_create_schema = False
            with schema_context('public'):
                t.save()

        with mock.patch.object(cmd, 'call_command', side_effect=fake_seed), \
                mock.patch.object(cmd.Command, '_catalog', return_value=0):
            self._run(schema)
            s = RobotStoreSettings.load()
            self.assertEqual((s.demo_schema, s.demo_enabled), (schema, True))
            t = Client.objects.get(schema_name=schema)
            self.assertEqual(t.name, cmd.DEMO_NAME)
            self.assertIsNone(t.email_verify_deadline)
            s.demo_enabled = False                                       # قفلها من السوبر أدمن
            s.save()
            self._run(schema)                                            # النشر الجاي مابيفتحهاش
            self.assertFalse(RobotStoreSettings.load().demo_enabled)

    def test_pictures_are_uploaded_once(self):
        schema = connection.schema_name
        p = RobotProduct.objects.get(slug='mouss')
        self._run(schema)
        p.refresh_from_db()
        self.assertTrue(p.hero_image.name.endswith('.webp'))
        self.assertEqual(RobotImage.objects.filter(product=p).count(), len(cmd.GALLERY))
        self.assertTrue(RobotDesign.objects.get(rig='mouss-classic').image)
        RobotImage.objects.filter(product=p).delete()                     # اتمسحت من اللوحة
        self._run(schema)
        self.assertFalse(RobotImage.objects.filter(product=p).exists())   # مارجعتش
