"""🛡️ حدود توليد الصور في محادثة التصميم (عدد + رصيد).

كل صورة في المحادثة بتتكلّف فلوس عند مزوّد الصور، فقبل أي توليد:
  1. سقف يومي على مستوى المنصة كلها (DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP).
  2. سقف يومي لكل عميل (DESIGN_CHAT_DAILY_IMAGE_CAP).
  3. تصميم جديد (generate) لازم العميل يكون معاه رصيد تصاميم — زي متجر التصاميم بالظبط —
     وبيتخصم تصميم واحد. التعديل (refine) على تصميم اتدفع تمنه مش بيخصم.

كل ده بيتحجز ذرّيًا قبل التوليد، وبيرجع لو التوليد فشل.
لو الكاش مش شغّال بنرفض التوليد بدل ما نسيبه من غير حد.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger('mouss_tec_core')

_DAY_TTL = 60 * 60 * 25  # يغطي تغيير اليوم


def _today() -> str:
    return timezone.now().date().isoformat()


def customer_daily_key(customer_pk: int) -> str:
    return f'design_chat_daily_images:{customer_pk}:{_today()}'


def platform_daily_key() -> str:
    return f'design_chat_platform_images:{_today()}'


def _reserve(key: str) -> int | None:
    """زيادة ذرّية للعدّاد. بترجع القيمة الجديدة، أو None لو الكاش مش شغّال."""
    for _ in range(2):
        try:
            cache.add(key, 0, _DAY_TTL)
            value = cache.incr(key)
        except ValueError:
            continue  # المفتاح انتهى بين add و incr — نجرّب تاني
        except Exception as exc:  # noqa: BLE001
            logger.error('[DESIGN CHAT QUOTA] cache unavailable: %s', exc)
            return None
        return value if isinstance(value, int) else None
    return None


def _release(key: str) -> None:
    try:
        cache.decr(key)
    except Exception:  # noqa: BLE001 — المفتاح ممكن يكون انتهى، مش مشكلة
        pass


def _take_design_credit(customer):
    """اخصم تصميم واحد ذرّيًا (مجاني الأول، بعدين أقدم باقة مدفوعة).

    بترجع ('free', None) أو ('package', purchase_pk) أو None لو مفيش رصيد.
    الخصم بشرط في نفس الـ UPDATE، فطلبين في نفس اللحظة مايقدروش يصرفوا نفس التصميم.
    """
    from django.db.models import F

    from clients.models import DesignPurchase, MarketplaceCustomer

    taken = MarketplaceCustomer.objects.filter(
        pk=customer.pk, free_designs_used__lt=F('free_designs_total'),
    ).update(free_designs_used=F('free_designs_used') + 1)
    if taken:
        return ('free', None)
    for purchase in customer.design_purchases.filter(status='paid').order_by('created_at'):
        if not purchase.is_usable:
            continue
        taken = DesignPurchase.objects.filter(
            pk=purchase.pk, status='paid', designs_used__lt=F('designs_total'),
        ).update(designs_used=F('designs_used') + 1)
        if taken:
            DesignPurchase.objects.filter(
                pk=purchase.pk, designs_used__gte=F('designs_total'),
            ).update(status='exhausted')
            return ('package', purchase.pk)
    return None


def _refund_design_credit(customer, credit) -> None:
    from django.db.models import F

    from clients.models import DesignPurchase, MarketplaceCustomer

    kind, purchase_pk = credit
    if kind == 'free':
        MarketplaceCustomer.objects.filter(pk=customer.pk, free_designs_used__gt=0).update(
            free_designs_used=F('free_designs_used') - 1)
    elif purchase_pk:
        DesignPurchase.objects.filter(pk=purchase_pk, designs_used__gt=0).update(
            designs_used=F('designs_used') - 1)
        DesignPurchase.objects.filter(
            pk=purchase_pk, status='exhausted', designs_used__lt=F('designs_total'),
        ).update(status='paid')


@dataclass
class ImageReservation:
    ok: bool
    status: int = 200
    code: str = ''
    message: str = ''
    customer: object = None
    credit: tuple | None = None
    _keys: list[str] = field(default_factory=list)

    def release(self) -> None:
        """التوليد فشل — نرجّع العدّادات والتصميم المخصوم."""
        for key in self._keys:
            _release(key)
        self._keys = []
        if self.credit and self.customer is not None:
            _refund_design_credit(self.customer, self.credit)
        self.credit = None

    def commit(self) -> None:
        """الصورة طلعت — الحجز بقى نهائي."""
        self._keys = []
        self.credit = None


def reserve_image(customer, intent: str) -> ImageReservation:
    """احجز صورة واحدة قبل ما نكلّم مزوّد الصور."""
    keys: list[str] = []
    # بيتظبط من الـ .env (0 = من غير سقف). مش في settings.py عشان الملف واصل لحده.
    platform_cap = int(getattr(settings, 'DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP',
                               os.environ.get('DESIGN_CHAT_PLATFORM_DAILY_IMAGE_CAP') or 200))
    if platform_cap > 0:
        key = platform_daily_key()
        count = _reserve(key)
        if count is not None:
            keys.append(key)
        if count is None or count > platform_cap:
            ImageReservation(ok=False, _keys=keys).release()
            return ImageReservation(
                ok=False, status=503, code='platform_image_cap_reached',
                message='توليد الصور واقف مؤقتًا. جرّب تاني بعد شوية.',
            )

    customer_cap = int(getattr(settings, 'DESIGN_CHAT_DAILY_IMAGE_CAP', 10))
    key = customer_daily_key(customer.pk)
    count = _reserve(key)
    if count is not None:
        keys.append(key)
    if count is None or count > customer_cap:
        ImageReservation(ok=False, _keys=keys).release()
        return ImageReservation(
            ok=False, status=429, code='daily_image_cap_reached',
            message=f'وصلت للحد اليومي ({customer_cap} صورة). جرّب بكرة.',
        )

    credit = None
    if intent == 'generate':
        credit = _take_design_credit(customer)
        if credit is None:
            ImageReservation(ok=False, _keys=keys).release()
            return ImageReservation(
                ok=False, status=402, code='no_design_credit',
                message='رصيد التصاميم خلص. اشترِ باقة من متجر التصاميم علشان تولّد تصميم جديد.',
            )

    return ImageReservation(ok=True, customer=customer, credit=credit, _keys=keys)
