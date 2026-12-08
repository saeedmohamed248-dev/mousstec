"""robot/hq.py — «🧠 مخ موس المركزي»: اللي السوبر أدمن قرره للروبوتات، والشركة دي بالذات.

robot_store.MoussBrain (لكل الروبوتات) + robot_store.TenantBrain (للشركة دي): المخ شغال ولا مقفول، كل مفتاح
(السمع الذكي، جيميناي لايف، التنبيهات، التعلم — فاضي = زي .env)، تعليمات الإدارة والشركة، الموديل، الامتحان،
و«موس سفيرنا». بيتقرا من الكاش (دقيقة): التغيير من السوبر أدمن بيوصل كل الروبوتات في خلال دقيقة.
"""

from __future__ import annotations

import logging

from django.core.cache import cache
from django.db import connection

logger = logging.getLogger("mouss_tec_core")

TTL = 60
_GLOBAL_KEY = "robot:hq:brain"
_TENANT_KEY = "robot:hq:tenant:{}"

# the robot's switch (agent.flag) → the company's own (TenantBrain)
SWITCHES = {"ROBOT_SMART_BRAIN": "smart_hearing", "ROBOT_LIVE": "live", "ROBOT_ALERTS": "alerts",
            "ROBOT_LIVE_LEARN": "learn"}
_GLOBAL_FIELDS = ("instructions", "agent_model", "live_model", "live_voice", "exam_size", "ambassador",
                  "ambassador_schema", "pitch")
_TENANT_FIELDS = ("brain_on", "smart_hearing", "live", "alerts", "learn", "instructions")


def _schema() -> str:
    return getattr(connection, "schema_name", "") or ""


def brain() -> dict:
    """The HQ settings for every robot ({} when the table isn't there yet)."""
    got = cache.get(_GLOBAL_KEY)
    if got is not None:
        return got
    got = {}
    try:
        from robot_store.models import MoussBrain

        row = MoussBrain.objects.order_by("pk").first()
        if row is not None:
            got = {f: getattr(row, f) for f in _GLOBAL_FIELDS}
    except Exception:  # noqa: BLE001 — before the migration: the robot never stops for this
        logger.warning("robot hq: no central brain", exc_info=True)
    cache.set(_GLOBAL_KEY, got, TTL)
    return got


def company(schema: str = "") -> dict:
    """This company's own settings from HQ ({} = as every company)."""
    schema = schema or _schema()
    key = _TENANT_KEY.format(schema)
    got = cache.get(key)
    if got is not None:
        return got
    got = {}
    try:
        from robot_store.models import TenantBrain

        row = TenantBrain.objects.filter(tenant__schema_name=schema).first()
        if row is not None:
            got = {f: getattr(row, f) for f in _TENANT_FIELDS}
    except Exception:  # noqa: BLE001
        logger.warning("robot hq: no company brain for %s", schema, exc_info=True)
    cache.set(key, got, TTL)
    return got


def forget(schema: str = "") -> None:
    """Saved from the super admin: read again now (the cache follows the request's tenant, so the super admin's
    page forgets in that tenant's context — the others within TTL)."""
    cache.delete(_GLOBAL_KEY)
    cache.delete(_TENANT_KEY.format(schema or _schema()))


def switch(name: str):
    """HQ's word on a robot switch (True/False), or None — then .env's."""
    field = SWITCHES.get(name)
    value = company().get(field) if field else None
    return value if isinstance(value, bool) else None


def brain_on() -> bool:
    return company().get("brain_on", True) is not False


def instructions() -> str:
    """Said to the brain before anything else: HQ's for every robot, then this company's."""
    out = []
    general = str(brain().get("instructions") or "").strip()
    if general:
        out.append("— تعليمات من إدارة Mouss Tec (التزم بيها دايماً):\n" + general[:2000])
    own = str(company().get("instructions") or "").strip()
    if own:
        out.append("— تعليمات خاصة بالمحل ده من الإدارة:\n" + own[:2000])
    return ("\n" + "\n".join(out)) if out else ""


def setting(name: str, default=""):
    value = brain().get(name)
    return value if value not in (None, "") else default


def ambassador_schema() -> str:
    """The HQ robot's company: set there, or «جرّب موس»'s demo shop."""
    own = str(brain().get("ambassador_schema") or "").strip()
    if own:
        return own
    try:
        from robot_store.models import RobotStoreSettings

        settings = RobotStoreSettings.objects.order_by("pk").first()
        return (settings.demo_schema or "").strip() if settings is not None else ""
    except Exception:  # noqa: BLE001
        return ""
