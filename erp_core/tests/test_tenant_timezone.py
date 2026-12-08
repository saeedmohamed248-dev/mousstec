"""🕰️ كل شركة بتوقيت دولتها (erp_core.localization + TenantTimezoneMiddleware): محل في دبي بيشوف ساعة دبي
و«النهارده» بتاعه — مصر زي ما هي بالظبط."""

from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import timezone

from erp_core.localization import activate_tenant_time, in_tenant_time, tenant_timezone
from erp_core.middleware import TenantTimezoneMiddleware

DUBAI = SimpleNamespace(schema_name="gulf_parts", country="AE", timezone="")
CAIRO = SimpleNamespace(schema_name="fixit", country="EG", timezone="")


class TenantTimezoneTests(SimpleTestCase):

    def tearDown(self):
        timezone.deactivate()

    def test_each_country_its_own_time(self):
        self.assertEqual(tenant_timezone(DUBAI), "Asia/Dubai")
        self.assertEqual(tenant_timezone(SimpleNamespace(country="AE", timezone="Not/AZone")), "")   # a bad one
        activate_tenant_time(DUBAI)
        self.assertEqual(timezone.get_current_timezone_name(), "Asia/Dubai")
        activate_tenant_time(CAIRO)
        self.assertEqual(timezone.get_current_timezone_name(), "Africa/Cairo")      # the server's own: as ever

    def test_a_night_task_loops_the_shops_each_in_its_time(self):
        late = datetime(2026, 12, 8, 21, 30, tzinfo=dt_timezone.utc)            # 11:30 PM Cairo, 1:30 AM Dubai
        with in_tenant_time(DUBAI):
            self.assertEqual(timezone.localtime(late).date().isoformat(), "2026-12-09")
        with in_tenant_time(CAIRO):
            self.assertEqual(timezone.localtime(late).date().isoformat(), "2026-12-08")
        self.assertEqual(timezone.get_current_timezone_name(), "Africa/Cairo")      # back as it was

    def test_every_request_in_the_shops_time_and_none_left_after(self):
        seen = []
        middleware = TenantTimezoneMiddleware(lambda request: seen.append(timezone.get_current_timezone_name()))
        middleware(SimpleNamespace(tenant=DUBAI))
        middleware(SimpleNamespace(tenant=CAIRO))
        middleware(SimpleNamespace(tenant=SimpleNamespace(schema_name="public", country="AE")))  # the platform
        self.assertEqual(seen, ["Asia/Dubai", "Africa/Cairo", "Africa/Cairo"])
        self.assertEqual(timezone.get_current_timezone_name(), "Africa/Cairo")
