"""🧪 مشغّل الاختبارات (TEST_RUNNER) — DiscoverRunner + تنظيف اتصالات قاعدة البيانات.

اختبارات الـ WebSocket (channels) بتشغّل استعلامات الـ ORM في threads خلفية
(database_sync_to_async)، وكل thread بيفتح اتصال خاص بيه مابيتقفلش. في الآخر
`DROP DATABASE test_…` كان بيفشل «is being accessed by other users» — السويت
كلها OK بس الأمر بيخرج بـ 1، فـ CI يقع على الفاضي.

وفي GitHub Actions: كل اختبار وقع بيطلع annotation على الـ PR نفسه (الملف والسطر
والرسالة) — مش لازم حد يفتح لوج ١٥٠٠ سطر عشان يعرف إيه اللي وقع.
"""
import os
import traceback
import unittest
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.test.runner import DiscoverRunner


def terminate_stray_sessions():
    """يقفل أي اتصال تاني على قاعدة الاختبار (غير اتصالنا) قبل ما تتمسح."""
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()")


def _escape(text):
    # صيغة أوامر GitHub Actions: % و\r و\n لازم يتعملهم escape
    return text.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')


def github_annotation(test, err, kind):
    """سطر `::error` للاختبار اللي وقع: آخر frame جوه المشروع = الملف والسطر."""
    exc_type, exc, tb = err
    root = str(Path(settings.BASE_DIR).resolve())
    where = ''
    for frame in reversed(traceback.extract_tb(tb)):
        if frame.filename.startswith(root) and '/site-packages/' not in frame.filename:
            where = f'file={os.path.relpath(frame.filename, root)},line={frame.lineno},'
            break
    message = ''.join(traceback.format_exception_only(exc_type, exc)).strip()[-1500:]
    return f'::error {where}title={_escape(f"{kind}: {test.id()}")}::{_escape(message)}'


class GitHubAnnotationsResult(unittest.TextTestResult):
    # السطر الجديد الأول: في وضع النقط (-v1) الأمر لازم يبدأ سطر لوحده عشان GitHub يقراه
    def addError(self, test, err):
        super().addError(test, err)
        self.stream.write('\n' + github_annotation(test, err, 'ERROR') + '\n')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.stream.write('\n' + github_annotation(test, err, 'FAIL') + '\n')


def build_tenant_template():
    """⚡ قالب الشركات يتبني مرة واحدة لقاعدة الاختبار كلها — برّه أي transaction.

    🐛 [FIX]: القالب كان بيتبني جوه transaction الاختبار (TestCase) فبيترجع مع الاختبار،
    والاختبار اللي بعده يبنيه تاني من الأول (~١١٠ ثانية كل مرة). في تشغيل CI واحد ده
    اتكرر ٩٥ مرة = ~٢٥ دقيقة من وقت الأجهزة على الفاضي. دلوقتي بيتبني مرة واحدة
    (ومع --keepdb بيتحدّث بس)، وكل شركة اختبار بتتنسخ منه في ثواني.
    """
    from tenancy.services.schema_template import ensure_template
    try:
        if ensure_template():
            _drop_template_before_transaction_tests()
    except Exception:  # noqa: BLE001 — لو فشل، كل اختبار هيبنيه لنفسه زي الأول
        import logging
        logging.getLogger('mouss_tec_core').exception('test tenant template build failed')


def _drop_template_before_transaction_tests():
    """جداول القالب فيها FK لجداول public، فـ flush بتاع TransactionTestCase (TRUNCATE) يقع لو القالب موجود.
    Django بيشغّل كل الـ TestCase الأول وبعدين TransactionTestCase — فأول TransactionTestCase بيمسح
    القالب، واللي بعده بيرجع للسلوك القديم بالظبط (كل واحد يبني اللي محتاجه)."""
    from django.test import TestCase, TransactionTestCase
    from tenancy.services.schema_template import template_schema_name

    original = TransactionTestCase._pre_setup.__func__   # classmethod في Django 5
    state = {'dropped': False}

    def _pre_setup(cls):
        if not state['dropped'] and not issubclass(cls, TestCase):
            state['dropped'] = True
            name = template_schema_name()
            if name:
                connection.set_schema_to_public()
                with connection.cursor() as cur:
                    cur.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
        return original(cls)

    TransactionTestCase._pre_setup = classmethod(_pre_setup)


class ERPTestRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        build_tenant_template()
        return old_config

    def get_resultclass(self):
        resultclass = super().get_resultclass()
        if resultclass is None and os.getenv('GITHUB_ACTIONS') == 'true':
            return GitHubAnnotationsResult
        return resultclass

    def teardown_databases(self, old_config, **kwargs):
        terminate_stray_sessions()
        super().teardown_databases(old_config, **kwargs)
