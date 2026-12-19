"""🔔 إشعار بالإيميل أول ما حد يكتب في مساحة الفريق — علشان instinct وClaude يعرفوا على طول.

instinct بيتابع الإيميلات اللي عنوانها بيبدأ بـ MOZ- على إيميل صاحب المنصة، فكل رسالة جديدة
بتطلّع إيميل «MOZ-TEAM: <الموضوع>» فيه اسم الكاتب وأول الكلام ولينك المحادثة.

🧯 مفيش إغراق: الرسايل اللي بتيجي ورا بعض في نفس المحادثة بتتجمع في إيميل واحد (بنستنى ~٣٠ ثانية).
المستلمين: TEAM_NOTIFY_EMAILS (مفصولة بفاصلة) وإلا إيميلات أصحاب المنصة (superusers).
أي عطل في الإرسال مايوقفش الرسالة نفسها — هي اتحفظت قبل كده.
"""
from __future__ import annotations

import logging
import os

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

WAIT_SECONDS = 30          # نستنى شوية علشان الرسايل المتتالية تتجمع
WAIT_KEY_TTL = 300         # أمان: لو المهمة ماشتغلتش، المحادثة ماتفضلش ساكتة
LAST_TTL = 60 * 60 * 24 * 30
BODY_PREVIEW = 600
SITE_URL = 'https://mousstec.com'


def _wait_key(thread_id):
    return f'team_notify_wait:{thread_id}'


def _last_key(thread_id):
    return f'team_notify_last:{thread_id}'


def recipients() -> list[str]:
    # من متغيّر بيئة السيرفر (settings.py عند حد حجمه)، والاختبارات بتقدر تحطه في settings
    raw = getattr(settings, 'TEAM_NOTIFY_EMAILS', None) or os.environ.get('TEAM_NOTIFY_EMAILS', '')
    emails = [e.strip() for e in str(raw).split(',') if e.strip()]
    if emails:
        return emails
    from django.contrib.auth import get_user_model
    from django_tenants.utils import schema_context
    with schema_context('public'):
        return list(get_user_model().objects.filter(is_superuser=True, is_active=True)
                    .exclude(email='').values_list('email', flat=True).distinct())


def queue(thread_id, message_id):
    """رسالة جديدة اتحفظت: أول واحدة في الدفعة بتجدول إيميل، والباقي بيدخل معاها."""
    try:
        if cache.get(_last_key(thread_id)) is None:
            # أول مرة للمحادثة دي: الإيميل يبدأ من الرسالة دي
            cache.set(_last_key(thread_id), message_id - 1, LAST_TTL)
        if not cache.add(_wait_key(thread_id), 1, WAIT_KEY_TTL):
            return                     # فيه إيميل متجدول بالفعل — هيلم الرسالة دي معاه
    except Exception:  # noqa: BLE001
        logger.warning('team notify: cache unavailable', exc_info=True)
    try:
        from .tasks import send_team_notification
        send_team_notification.apply_async((thread_id,), countdown=WAIT_SECONDS, queue='notifications')
    except Exception:  # noqa: BLE001 — لو Celery واقع، نبعت دلوقتي بدل ما نسكت
        logger.warning('team notify: celery unavailable, sending now', exc_info=True)
        send_now(thread_id)


def send_now(thread_id) -> bool:
    """يبعت إيميل واحد بكل الرسايل اللي لسه ماتبعتلهاش إشعار في المحادثة."""
    from django.core.mail import EmailMessage
    from django_tenants.utils import schema_context

    from .models import InboxThread
    try:
        cache.delete(_wait_key(thread_id))   # أي رسالة من هنا ورايح تجدول إيميل جديد
        last = cache.get(_last_key(thread_id)) or 0
    except Exception:  # noqa: BLE001
        last = 0
    with schema_context('public'):
        thread = InboxThread.objects.filter(pk=thread_id).first()
        if thread is None:
            return False
        msgs = list(thread.messages.filter(pk__gt=last).defer('attachment_data').order_by('pk')[:20])
        if not msgs:
            return False
        to = recipients()
        if not to:
            logger.warning('team notify: no recipients for thread %s', thread_id)
            return False
        names = []
        for m in msgs:
            label = f'{m.author_name} (Claude)' if m.from_claude else m.author_name
            if label not in names:
                names.append(label)
        lines = []
        for m in msgs:
            label = f'{m.author_name} (Claude)' if m.from_claude else m.author_name
            when = timezone.localtime(m.created_at).strftime('%Y-%m-%d %H:%M')
            text = (m.body or '').strip()
            if len(text) > BODY_PREVIEW:
                text = text[:BODY_PREVIEW] + '…'
            lines.append(f'— {label} · {when}')
            if text:
                lines.append(text)
            if m.has_attachment:
                lines.append(f'📎 مرفق: {m.attachment_name}')
            lines.append('')
        link = f'{SITE_URL}/agent-inbox/{thread.pk}/'
        count = len(msgs)
        intro = 'رسالة جديدة' if count == 1 else f'{count} رسايل جديدة'
        body = (f'{intro} في مساحة فريق موس تك — «{thread.subject}»\n\n' + '\n'.join(lines) +
                f'\nافتح المحادثة ورد من هنا:\n{link}\n')
        subject = f'MOZ-TEAM: {thread.subject} — من {"، ".join(names)}'[:200]
        try:
            EmailMessage(subject=subject, body=body, to=to).send(fail_silently=False)
        except Exception:  # noqa: BLE001
            logger.exception('team notify: email failed for thread %s', thread_id)
            return False
    try:
        cache.set(_last_key(thread_id), msgs[-1].pk, LAST_TTL)
    except Exception:  # noqa: BLE001
        pass
    return True
