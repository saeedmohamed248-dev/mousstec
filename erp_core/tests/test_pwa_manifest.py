"""📱 manifest الـ PWA بيتغيّر حسب نشاط الشركة + صفحة الأوفلاين بتترجم."""
import json
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase
from django.test.utils import override_settings

from erp_core import pwa


def _manifest_for(tenant):
    with mock.patch.object(pwa, 'connection', SimpleNamespace(tenant=tenant)):
        resp = pwa.manifest(RequestFactory().get('/manifest.json'))
    assert resp['Content-Type'].startswith('application/manifest+json')
    return json.loads(resp.content)


class PwaManifestTests(SimpleTestCase):
    def _urls(self, data):
        return [s['url'] for s in data['shortcuts']]

    def test_automotive_tenant_gets_workshop_and_accounting_shortcuts(self):
        data = _manifest_for(SimpleNamespace(schema_name='shop1', industry='automotive'))
        self.assertIn('/system/job-card/', self._urls(data))
        self.assertIn('/system/accounting/', self._urls(data))
        self.assertIn('/system/treasuries/', self._urls(data))
        self.assertIn('ورش', data['name'])

    def test_printing_tenant_gets_printing_shortcuts(self):
        data = _manifest_for(SimpleNamespace(schema_name='press1', industry='printing'))
        self.assertIn('/printing/dashboard/', self._urls(data))
        self.assertIn('/printing/accounting/', self._urls(data))
        self.assertNotIn('/system/job-card/', self._urls(data))

    def test_public_schema_gets_generic_manifest(self):
        data = _manifest_for(SimpleNamespace(schema_name='public', industry='automotive'))
        self.assertEqual(data['name'], 'Mouss Tec ERP')
        self.assertEqual(data['scope'], '/')
        self.assertLessEqual(len(data['shortcuts']), 4)  # كروم بيعرض ٤ بس

    def test_every_shortcut_resolves(self):
        from django.urls import resolve
        for ind in ('automotive', 'printing', None):
            data = _manifest_for(SimpleNamespace(schema_name='t' if ind else 'public', industry=ind))
            for u in self._urls(data):
                resolve(u.split('?')[0])  # Resolver404 لو اللينك بايظ


class OfflinePageTests(SimpleTestCase):
    @override_settings(LANGUAGE_CODE='en')
    def test_offline_template_renders_in_english(self):
        from django.template.loader import render_to_string
        from django.utils import translation
        with translation.override('en'):
            html = render_to_string('offline.html')
        self.assertIn('You are offline', html)
        self.assertIn('Back online', html)
        with translation.override('ar'):
            self.assertIn('أنت غير متصل بالإنترنت', render_to_string('offline.html'))
