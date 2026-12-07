"""robot/alerts.py — «📣 الروبوت بيلاحظ لوحده» (د).

قبل كده الروبوت كان بيرد بس: محدش سأل ⇒ محدش عرف إن فيه آجل متأخر شهرين، ولا إن الفلتر اللي بيتباع كل يوم
خلص، ولا إن فاتورة اتعملت بأقل من التكلفة. دلوقتي كل ساعة (في مواعيد الشغل) بيبص على السيستم ويقول للموظفين
بصوته اللي محتاج يتعمل — مرة واحدة لكل تنبيه في اليوم (مش كل ساعة نفس الكلام) — وبيظهر في تنبيهات اللوحة.
ونفس التنبيهات بتتقال للمخ (robot/agent.py) لما موظف بيكلّمه، فيقدر يفكّره بيها في وسط الكلام.
"""

from __future__ import annotations

import logging

from django.core.cache import cache

logger = logging.getLogger("mouss_tec_core")

HOURS = range(10, 22)          # بيتكلم من ١٠ الصبح لـ ١٠ بالليل بس (مواعيد المحل)
OVERDUE_DAYS = 30
MOST_PER_HOUR = 2              # جملتين بالكتير كل مرة: الروبوت مش راديو
SAID_S = 20 * 3600             # اللي اتقال النهارده مبيتقالش تاني
BRIEF_S = 600                  # تنبيهات المخ: بتتحسب كل ١٠ دقايق مش كل جملة


def for_branch(branch) -> list:
    """[(key, spoken)] of what the staff should know now — the key tells one alert from another."""
    from django.db.models import F, Sum
    from django.utils import timezone

    from inventory.models import Inventory, SaleInvoice

    from .agent_reads import _price, overdue

    out = []
    late = overdue(OVERDUE_DAYS, branch)
    count = late.count()
    if count:
        total = late.aggregate(left=Sum(F("total_amount") - F("paid_amount")))["left"]
        biggest = late.order_by(F("paid_amount") - F("total_amount")).first()
        out.append((f"overdue:{count}",
                    f"تنبيه: فيه {count} فاتورة آجل متأخرة أكتر من شهر، عليها {_price(total)}، "
                    f"أكبرها على {biggest.customer_display_name}. محتاجين نتصل بيهم."))
    low = (Inventory.objects.filter(branch=branch, quantity__lte=F("product__min_stock_level"),
                                    product__is_active=True)
           .select_related("product").order_by("quantity"))
    gone = list(low.filter(quantity=0)[:2])
    if gone:
        out.append((f"out:{','.join(str(i.product_id) for i in gone)}",
                    f"{' و'.join(i.product.name for i in gone)} خلص من المخزن"
                    + (f"، وفيه {low.count() - len(gone)} صنف تاني قرّب يخلص." if low.count() > len(gone) else ".")))
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    for invoice in (SaleInvoice.objects.filter(branch=branch, is_return=False, date_created__gte=today,
                                               net_profit__lt=0).exclude(status="quotation")[:2]):
        out.append((f"loss:{invoice.pk}",
                    f"خلّي بالكم: فاتورة رقم {invoice.pk} النهارده اتباعت بأقل من التكلفة بـ "
                    f"{_price(-invoice.net_profit)}. حد يراجعها."))
    return out


def _said_key(device) -> str:
    from django.utils import timezone

    return f"robot:alerts:said:{device.pk}:{timezone.localdate().isoformat()}"


def speak(now=None) -> int:
    """One tenant: what's new said by each robot that's on, in working hours. The sentences said."""
    from django.utils import timezone

    from . import agent
    from .models import RobotAlert, RobotCommand, RobotDevice

    if not agent.flag("ROBOT_ALERTS"):
        return 0
    now = now or timezone.localtime()
    if now.hour not in HOURS:
        return 0
    spoken = 0
    for device in RobotDevice.objects.filter(is_active=True, branch__isnull=False).select_related("branch"):
        if not device.is_online:
            continue
        said = set(cache.get(_said_key(device)) or [])
        try:
            fresh = [(key, text) for key, text in for_branch(device.branch) if key not in said][:MOST_PER_HOUR]
        except Exception:  # noqa: BLE001 — a broken alert never stops the others
            logger.warning("robot alerts: %s failed", device.pk, exc_info=True)
            continue
        if not fresh:
            continue
        text = " ".join(t for _key, t in fresh)
        RobotCommand.objects.create(device=device, kind="say", payload={"text": text, "alert": True})
        RobotAlert.objects.create(device=device, kind="other", message=f"📣 {text}"[:255])
        cache.set(_said_key(device), sorted(said | {key for key, _t in fresh}), SAID_S)
        spoken += len(fresh)
    return spoken


def brief(device) -> str:
    """The alerts, for the brain talking to the staff: «على فكرة…» when it fits."""
    branch = getattr(device, "branch", None)
    if branch is None:
        return ""
    key = f"robot:alerts:brief:{branch.pk}"
    try:
        said = cache.get(key)
        if said is None:
            said = " ".join(text for _key, text in for_branch(branch))
            cache.set(key, said, BRIEF_S)
    except Exception:  # noqa: BLE001
        logger.warning("robot alerts: no brief", exc_info=True)
        return ""
    return ("\nتنبيهات المحل دلوقتي (للموظفين — فكّرهم بيها لو الكلام جه عليها أو لو مفيش حاجة مستعجلة): "
            + said) if said else ""
