"""⚡ ويب سوكيت مساحة الفريق: نفس قواعد الصفحة (الدومين الرئيسي + حساب نشط مسموحله بالصندوق).

اللي بيعدّي هنا إشارات بس: «رسالة جديدة في محادثة كذا»، «فلان بيكتب»، «فلان قرا»، «مين متصل».
اسم اللي بيكتب بيتاخد من حسابه على السيرفر — مش من اللي المتصفح بيبعته.
"""
from __future__ import annotations

import json
import time

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer

from . import live

db = database_sync_to_async   # الاختبارات بتبدّلها بنسخة على نفس الـ thread


def _public():
    from django_tenants.utils import schema_context
    return schema_context('public')


def _allowed(user) -> bool:
    from .inbox import can_use_inbox
    with _public():
        return bool(user and getattr(user, 'is_authenticated', False) and can_use_inbox(user))


def _join(user):
    with _public():
        live.touch_online(user)
        return live.presence()


def _leave(user):
    with _public():
        live.went_offline(user)
        return live.presence()


def _ping(user):
    with _public():
        live.touch_online(user)


def _read(user, thread_id):
    from .models import InboxThread
    with _public():
        thread = InboxThread.objects.filter(pk=thread_id).first()
        if thread is not None:
            live.mark_read(thread, user)


class TeamInboxConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get('user')
        self.joined = False
        self.last_typing = 0.0
        if self.scope.get('schema_name', 'public') != 'public' or not await db(_allowed)(self.user):
            await self.close()
            return
        await self.channel_layer.group_add(live.GROUP, self.channel_name)
        self.joined = True
        await self.accept()
        people = await db(_join)(self.user)
        await self._fanout({'kind': 'presence', 'people': people})

    async def disconnect(self, code):
        if not getattr(self, 'joined', False):
            return
        await self.channel_layer.group_discard(live.GROUP, self.channel_name)
        people = await db(_leave)(self.user)
        await self._fanout({'kind': 'presence', 'people': people})

    async def receive(self, text_data=None, bytes_data=None):
        try:
            data = json.loads(text_data or '{}')
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        kind = data.get('type')
        thread = data.get('thread')
        thread = thread if isinstance(thread, int) and thread > 0 else None
        if kind == 'typing':
            now = time.monotonic()
            if now - self.last_typing < 1.0:      # مفيش إغراق
                return
            self.last_typing = now
            await self._fanout({'kind': 'typing', 'thread': thread,
                                'name': self.user.get_full_name() or self.user.get_username()})
        elif kind == 'read' and thread:
            await db(_read)(self.user, thread)
        elif kind == 'ping':
            await db(_ping)(self.user)

    async def _fanout(self, event):
        await self.channel_layer.group_send(live.GROUP, {'type': 'team.event', 'event': event,
                                                         'sender': self.channel_name})

    async def team_event(self, message):
        event = message.get('event') or {}
        if event.get('kind') == 'typing' and message.get('sender') == self.channel_name:
            return   # مابنقولش لحد إنه هو اللي بيكتب
        await self.send(text_data=json.dumps(event))
