"""🎓 إنستنكت وكلود بيعلّموا موس: أسئلة الزباين اللي راحت لجيميناي ⇐ رد جاهز صاحب المحل وافق عليه.

الرد الجاهز (robot.RobotReply) بيتقال فورًا ومن غير جيميناي خالص، حتى والنت واقع. الاقتراح بيتحفظ
مقفول (is_active=False) ومابيتقالش لزبون غير بعد الموافقة. والأسعار والمخزون مابيتحفظوش ردود: بيتغيّروا كل يوم.
"""
from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import timedelta

from django.utils import timezone

_PRIVATE = re.compile(r'\d{5,}')            # موبايل أو رقم فاتورة في كلام الزبون
_PRICE = re.compile(r'\d[\d,.٬]*\s*(?:جنيه|جنية|ج\.?\s?م|egp|le\b)', re.I)
MAX_ROWS = 3000


def _error(msg):
    from .tools import ToolError
    return ToolError(msg)


@contextmanager
def _shop():
    from django.conf import settings
    from django_tenants.utils import tenant_context

    from .tools import _tenants
    schema = getattr(settings, 'FIXIT_TENANT_SCHEMA', None) or os.environ.get('FIXIT_TENANT_SCHEMA') or 'fixit'
    t = _tenants().filter(schema_name=schema).first()
    if t is None:
        raise _error('متجر الروبوت مش متظبط على السيستم (FIXIT_TENANT_SCHEMA).')
    with tenant_context(t):
        yield


def _row(r):
    return {'reply_id': r.pk, 'questions': [q for q in r.questions.splitlines() if q.strip()], 'answer': r.answer,
            'active': r.is_active, 'times_said': r.hit_count, 'updated_at': r.updated_at}


def list_robot_questions(args, ctx):
    from .tools import _int, _limit
    days = max(1, min(_int(args, 'days', required=False) or 14, 90))
    with _shop():
        from robot.brain import replies as matcher
        from robot.models import RobotReply, RobotUnderstanding
        from robot.replies import for_branch
        from robot.understand import AGENT_TURN_STEP
        known = for_branch(None)
        found, total = {}, 0
        rows = (RobotUnderstanding.objects.filter(step=AGENT_TURN_STEP,
                                                  created_at__gte=timezone.now() - timedelta(days=days))
                .order_by('-created_at').values('heard', 'fields', 'created_at')[:MAX_ROWS])
        for row in rows:
            total += 1
            fields = row['fields'] or {}
            said = ' '.join((row['heard'] or '').split())
            if len(said) < 4 or _PRIVATE.search(said):
                continue
            got = found.get(said)
            if got:
                got['times'] += 1
                continue
            found[said] = {'question': said, 'times': 1, 'gemini_answer': str(fields.get('reply') or '')[:500],
                           'used_shop_data': bool(fields.get('tools')), 'last_at': row['created_at']}
        # اللي بيعتمد على السيستم (سعر/مخزون) أو ليه رد جاهز خلاص مايتعلّمش رد ثابت
        ask = [q for q in found.values() if not q['used_shop_data'] and matcher.match(q['question'], known) is None]
        ask.sort(key=lambda q: -q['times'])
        saved = [_row(r) for r in RobotReply.objects.filter(topic='other', branch=None).order_by('is_active', '-updated_at')[:60]]
    return {'count': len(ask), 'questions': ask[:_limit(args)], 'asked_gemini': total, 'replies': saved}


def _clean(args):
    questions = [' '.join(str(q).split())[:200] for q in (args.get('questions') or []) if str(q).strip()]
    answer = ' '.join(str(args.get('answer') or '').split())
    if not questions or not answer:
        raise _error('محتاج سؤال واحد على الأقل ورد.')
    if len(questions) > 30 or len(answer) > 500:
        raise _error('الحد ٣٠ سؤال و٥٠٠ حرف للرد.')
    if _PRICE.search(answer):
        raise _error('الرد فيه سعر. الأسعار بتتغيّر، وموس بيجيبها من السيستم.')
    return questions, answer


def suggest_robot_reply(args, ctx):
    questions, answer = _clean(args)
    with _shop():
        from robot.models import RobotReply
        r = RobotReply.objects.create(topic='other', questions='\n'.join(questions), answer=answer, is_active=False)
        return {'status': 'waiting_for_owner', **_row(r)}


def set_robot_reply(args, ctx):
    from .tools import _int
    pk, on = _int(args, 'reply_id'), args.get('active') is True
    with _shop():
        from robot.models import RobotReply
        r = RobotReply.objects.filter(pk=pk, topic='other').first()
        if r is None:
            raise _error('الرد مش موجود.')
        r.is_active = on
        r.save(update_fields=['is_active', 'updated_at'])
        return {'status': 'active' if on else 'off', **_row(r)}
