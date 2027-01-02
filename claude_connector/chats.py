"""💬 محادثات العملاء في «مركز التحكم»: واتساب وماسنجر موقع فيكست + ماسنجر صفحة موس تك.

فيكست: الموقع هو اللي عنده المحادثات، فبنسأله بنفس رابط وسر المزامنة (FIXIT_SYNC_URL / FIXIT_SYNC_SECRET).
موس تك: سجل بوت الصفحة (messenger_bot.ConversationLog). محادثات عملاء الشركات المشتركة
(omnichannel) بتاعتهم هم ومابتظهرش هنا خالص.
"""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit

from django.utils import timezone

WINDOW = timedelta(hours=24)      # ماسنجر بيسمح بالرد العادي ٢٤ ساعة من آخر رسالة للعميل
_MAX_TEXT = 1900


def _error(msg):
    from .tools import ToolError
    return ToolError(msg)


def _fixit(op, **body):
    import requests

    from inventory.services.fixit_sync import _config
    url, secret = _config()
    if not url:
        raise _error('ربط موقع فيكست مش مضبوط (FIXIT_SYNC_URL / FIXIT_SYNC_SECRET).')
    parts = urlsplit(url)
    try:
        r = requests.post(urlunsplit((parts.scheme, parts.netloc, '/api/whatsapp', '', '')),
                          json={'action': 'hub', 'op': op, **body}, headers={'X-Sync-Secret': secret}, timeout=20)
        data = r.json()
    except (requests.RequestException, ValueError):
        raise _error('موقع فيكست مردّش. لو كنت بتبعت رد، راجع المحادثة قبل ما تعيد.')
    if r.status_code != 200 or not isinstance(data, dict):
        raise _error(str((data or {}).get('error') if isinstance(data, dict) else '') or f'موقع فيكست رفض ({r.status_code}).')
    return data


def _ms(dt):
    return int(dt.timestamp() * 1000)


def _mouss_last_in(sender):
    from messenger_bot.models import ConversationLog
    return (ConversationLog.objects.filter(sender_id=sender).exclude(user_message='')
            .order_by('-created_at').values_list('created_at', flat=True).first())


def _mouss_thread(row):
    last_in = _mouss_last_in(row.sender_id)
    return {'phone': row.sender_id, 'channel': 'messenger', 'name': '',
            'last': (row.bot_response or row.user_message)[:90], 'lastDir': 'out' if row.bot_response else 'in',
            'lastAt': _ms(row.created_at), 'unread': 0, 'needs': bool(row.error), 'botOff': False,
            'canReply': bool(last_in and timezone.now() - last_in < WINDOW)}


def _shop(args):
    shop = args.get('shop')
    if shop not in ('fixit', 'mousstec'):
        raise _error('اختار المحل: fixit أو mousstec.')
    return shop


def _phone(args):
    phone = str(args.get('phone') or '').strip()
    if not phone:
        raise _error('المحادثة مش محددة.')
    return phone


def list_chats(args, ctx):
    if _shop(args) == 'fixit':
        rows = _fixit('threads').get('threads') or []
    else:
        from messenger_bot.models import ConversationLog
        rows, seen = [], set()
        for row in ConversationLog.objects.order_by('-created_at')[:500]:
            if row.sender_id not in seen and len(seen) < 50:
                seen.add(row.sender_id)
                rows.append(_mouss_thread(row))
    return {'count': len(rows), 'threads': rows}


def read_chat(args, ctx):
    shop, phone = _shop(args), _phone(args)
    if shop == 'fixit':
        return _fixit('thread', phone=phone)
    from messenger_bot.models import ConversationLog
    logs = list(ConversationLog.objects.filter(sender_id=phone).order_by('-created_at')[:40])
    if not logs:
        raise _error('المحادثة مش موجودة.')
    messages = []
    for log in reversed(logs):
        at = _ms(log.created_at)
        if log.user_message:
            messages.append({'dir': 'in', 'by': '', 'type': 'text', 'text': log.user_message[:2000], 'at': at,
                             'status': '', 'error': ''})
        if log.bot_response:
            messages.append({'dir': 'out', 'by': 'bot' if log.user_message else 'سعيد', 'type': 'text',
                             'text': log.bot_response[:2000], 'at': at, 'status': 'failed' if log.error else '',
                             'error': 'الرد ماوصلش للعميل' if log.error else ''})
    return {'thread': _mouss_thread(logs[0]), 'messages': messages}


def reply_chat(args, ctx):
    shop, phone = _shop(args), _phone(args)
    text = str(args.get('text') or '').strip()
    if not text:
        raise _error('اكتب الرد الأول.')
    if len(text) > _MAX_TEXT:
        raise _error(f'الرد طويل: الحد {_MAX_TEXT} حرف.')
    if shop == 'fixit':
        _fixit('reply', phone=phone, text=text)
        return {'status': 'sent'}
    from messenger_bot.models import ConversationLog
    from messenger_bot.services.facebook_api import FacebookSendError, send_text_message
    last_in = _mouss_last_in(phone)
    if last_in is None:
        raise _error('المحادثة مش موجودة.')
    if timezone.now() - last_in >= WINDOW:
        raise _error('عدّى ٢٤ ساعة على آخر رسالة من العميل، وماسنجر مابيسمحش بالرد لحد ما يكتب تاني.')
    try:
        send_text_message(phone, text)
    except FacebookSendError:
        raise _error('ماسنجر رفض الرسالة. راجع توكن صفحة موس تك.')
    ConversationLog.objects.create(sender_id=phone, user_message='', bot_response=text)
    return {'status': 'sent'}


def set_chat_bot(args, ctx):
    return _fixit('bot', phone=_phone(args), on=args.get('on') is True)
