"""🎟️ إضافات موس المدفوعة (متجر الروبوتات — /superadmin/robots/?tab=subs).

موس الأساسي = شغل السيستم كله (بيع وفاتورة، مشتريات ومصاريف ومخزون، جرد، حضور، «أبلغك»، الموردين،
القرآن والموسيقى الهادية). الإضافات بتتفتح لكل محل من السوبر أدمن:
- workshop:  شرح أكواد الأعطال والأسطى (الكهربا، أماكن القطع، الفيش).
- live:      الرد على تعليقات لايف فيسبوك.
- companion: الدردشة العامة في أي موضوع، وتشغيل الأغاني والمحطات من النت.

محل مالوش صف اشتراك = كل حاجة مفتوحة (المحلات اللي شغالة قبل الباقات — زي محل صاحب المنصة).
الاشتراك اللي انتهى (active_until عدّى) بيقفل الإضافات بس؛ الأساسي بيفضل شغال.
"""
import contextvars
import logging
from contextlib import contextmanager

from django.core.cache import cache
from django.db import connection
from django.utils import timezone

logger = logging.getLogger("mouss_tec_core")

SKILLS = ("workshop", "live", "companion")
TTL = 60

# اللي الروبوت بيقوله لما الإضافة مقفولة — للزبون قدامه، من غير كلام عن فلوس
WORKSHOP_OFF = "الأسئلة الفنية والأعطال مش متاحة عندي دلوقتي — اسأل حد من الفنيين، وأنا تحت أمرك في أي قطعة أو سعر."
COMPANION_OFF = "أنا هنا لشغل المحل — اسألني عن أي قطعة أو سعر أو حاجة في السيستم."
SONGS_OFF = "تشغيل الأغاني والمحطات مش مفعّل عندي — أقدر أشغّل القرآن أو موسيقى هادية."
LIVE_OFF = "لايف فيسبوك مش مفعّل في باقة موس عندكم — كلّم Mouss Tec يفعّلوه."


# تجربة موس أونلاين (robot_store/demo.py): الإضافات اللي العميل اختارها بس هي اللي شغالة في التجربة
_OVERRIDE = contextvars.ContextVar("robot_skills_override", default=None)


@contextmanager
def override(skills: dict):
    token = _OVERRIDE.set({s: bool(skills.get(s)) for s in SKILLS})
    try:
        yield
    finally:
        _OVERRIDE.reset(token)


def _key(schema):
    return f"robot:skills:{schema}"


def skills_for(schema=None) -> dict:
    """{'workshop': bool, 'live': bool, 'companion': bool} للمحل الحالي (من الكاش دقيقة)."""
    forced = _OVERRIDE.get()
    if forced is not None:
        return forced
    schema = schema or getattr(connection, "schema_name", "") or ""
    cached = cache.get(_key(schema))
    if cached is not None:
        return cached
    skills = dict.fromkeys(SKILLS, True)
    try:
        from robot_store.models import RobotEntitlement
        ent = RobotEntitlement.objects.filter(tenant__schema_name=schema).first()
        if ent is not None:
            on = ent.active_until is None or ent.active_until >= timezone.localdate()
            skills = {s: bool(on and getattr(ent, s)) for s in SKILLS}
    except Exception:                       # الجدول مش موجود (قبل المهاجرة) — الروبوت مايقفش
        logger.warning("robot entitlements unavailable for %s", schema, exc_info=True)
    try:
        cache.set(_key(schema), skills, TTL)
    except Exception:
        pass
    return skills


def allows(skill: str, schema=None) -> bool:
    return bool(skills_for(schema).get(skill, True))


def forget(schema: str):
    """بعد ما السوبر أدمن يغيّر اشتراك محل: يتطبق على طول."""
    try:
        cache.delete(_key(schema))
    except Exception:
        pass
