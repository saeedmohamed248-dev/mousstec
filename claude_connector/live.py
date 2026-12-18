"""⚡ مساحة الفريق لايف زي واتساب: الرسايل بتظهر في ساعتها، «بيكتب…»، مين متصل، و✓✓ القراءة.

الويب سوكيت (Channels + Redis، شغال أصلًا على daphne) بيبعت «حصل جديد» بس — مفيش محتوى رسايل
في الإشارة نفسها. الصفحة بتجيب الجزء اللي اتغيّر بطلب عادي، فنفس قواعد الدخول بتتطبّق بالظبط.
لو الإشارة وقعت لأي سبب، الرسالة نفسها اتحفظت عادي والصفحة بترجع تسأل كل شوية لوحدها.
"""
from __future__ import annotations

import logging
import time

from django.core.cache import cache
from django.db import transaction

logger = logging.getLogger(__name__)

GROUP = 'team_inbox'
ONLINE_TTL = 75          # الصفحة بتبعت نبضة كل ٣٠ ثانية
SEEN_TTL = 60 * 60 * 24 * 30


def broadcast(event: dict):
    """ابعت إشارة لكل اللي فاتحين مساحة الفريق — أي عطل هنا مايوقفش الحفظ أبدًا."""
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        if layer is not None:
            async_to_sync(layer.group_send)(GROUP, {'type': 'team.event', 'event': event})
    except Exception:  # noqa: BLE001
        logger.warning('team inbox broadcast failed', exc_info=True)


def after_commit(event: dict):
    transaction.on_commit(lambda: broadcast(event))


def notify_message(msg):
    after_commit({'kind': 'message', 'thread': msg.thread_id, 'message': msg.pk,
                  'author': msg.author_id or 0})
    # 🔔 وإيميل MOZ-TEAM لـ instinct وClaude (متجمّع، مابيغرقش)
    from . import notify
    thread_id, message_id = msg.thread_id, msg.pk
    transaction.on_commit(lambda: notify.queue(thread_id, message_id))


def notify_thread(thread):
    after_commit({'kind': 'thread', 'thread': thread.pk})


# ─────────────── ✓✓ القراءة ───────────────
def mark_read(thread, user) -> int:
    """العضو شاف المحادثة لحد آخر رسالة فيها."""
    from .models import InboxReadMark
    last = thread.messages.order_by('-pk').values_list('pk', flat=True).first() or 0
    mark, created = InboxReadMark.objects.get_or_create(thread=thread, user=user,
                                                       defaults={'last_read_id': last})
    if not created and mark.last_read_id >= last:
        return last
    if not created:
        mark.last_read_id = last
        mark.save(update_fields=['last_read_id', 'updated_at'])
    after_commit({'kind': 'read', 'thread': thread.pk, 'user': user.pk, 'upto': last})
    return last


def others_marks(thread, me):
    return list(thread.read_marks.exclude(user=me).select_related('user'))


def ticks_for(msgs, marks, me):
    """✓ اتبعتت، ✓✓ حد تاني شافها. بيرجع (رسالة، علامة، أسماء اللي شافوها)."""
    rows = []
    for m in msgs:
        if m.author_id != getattr(me, 'pk', None) or m.from_claude:
            rows.append((m, '', []))
            continue
        seen = [mk.user.get_username() for mk in marks if mk.last_read_id >= m.pk]
        rows.append((m, '✓✓' if seen else '✓', seen))
    return rows


# ─────────────── 🟢 مين متصل ───────────────
def _online_key(uid):
    return f'team_online:{uid}'


def _seen_key(uid):
    return f'team_seen:{uid}'


def touch_online(user):
    now = int(time.time())
    try:
        cache.set(_online_key(user.pk), now, ONLINE_TTL)
        cache.set(_seen_key(user.pk), now, SEEN_TTL)
    except Exception:  # noqa: BLE001
        logger.warning('presence update failed', exc_info=True)


def went_offline(user):
    try:
        cache.set(_seen_key(user.pk), int(time.time()), SEEN_TTL)
        cache.delete(_online_key(user.pk))
    except Exception:  # noqa: BLE001
        logger.warning('presence update failed', exc_info=True)


def team_users():
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    from .members import TEAM_GROUPS
    U = get_user_model()
    return list(U.objects.filter(Q(is_superuser=True) | Q(groups__name__in=TEAM_GROUPS), is_active=True)
                .distinct().order_by('username'))


def presence():
    """[{name, online, last_seen (epoch أو None)}] لكل أعضاء الفريق."""
    users = team_users()
    keys = [_online_key(u.pk) for u in users] + [_seen_key(u.pk) for u in users]
    try:
        got = cache.get_many(keys)
    except Exception:  # noqa: BLE001
        got = {}
    out = []
    for u in users:
        out.append({'name': u.get_full_name() or u.get_username(),
                    'online': _online_key(u.pk) in got,
                    'last_seen': got.get(_seen_key(u.pk))})
    out.sort(key=lambda r: (not r['online'], r['name'].lower()))
    return out
