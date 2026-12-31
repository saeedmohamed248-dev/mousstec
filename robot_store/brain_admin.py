"""🧠 «مخ موس المركزي» في السوبر أدمن (/superadmin/robots/brain/) — لصاحب المنصة بس.

* المخ لكل الروبوتات: تعليمات الإدارة، الموديل، جيميناي لايف، حجم الامتحان، و«موس سفيرنا».
* كل شركة: روبوتاتها الشغالة، نتيجة امتحانها، دروسها، تكلفتها الشهر ده — ومفاتيحها: المخ شغال، السمع الذكي،
  جيميناي لايف، التنبيهات، التعلم (فاضي = زي الإعداد العام)، وتعليماتها.
* الكونسول: سؤال لمخ أي شركة بنفس بياناتها وأدواتها، من غير ما يتنفذ حاجة بجد (زي الامتحان).
* «قول من الروبوتات»: جملة تتقال من كل روبوتات الشركة دي.
* 📶 «واي فاي الروبوت»: الشبكة الجديدة بتوصل للروبوت وهو بيجربها ويرجع للقديمة لو ماشتغلتش (robot/wifimove.py).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from clients.permissions import platform_owner_required

from .models import MoussBrain, TenantBrain

logger = logging.getLogger('mouss_tec_core')

BASE = '/superadmin/robots/brain/'
FLEET_KEY = 'robots:hq:fleet'
FLEET_S = 120
MOST_COMPANIES = 300
_SWITCHES = ('smart_hearing', 'live', 'alerts', 'learn')
_TRI = {'': None, 'on': True, 'off': False}


def _who(request) -> str:
    return (getattr(request.user, 'username', '') or '')[:150]


def _clients():
    from clients.models import Client

    return (Client.objects.exclude(schema_name='public').filter(is_deleted=False).order_by('name')
            [:MOST_COMPANIES])


ALONE_DAYS = 30
OWN = ('learned', 'model', 'plan')               # اتفهمت من غير Gemini: درس متكرر، موديلنا، أو مسودة متعلّمة


def _alone(model, since) -> dict:
    """🎓 من الجمل اللي اتفهمت آخر ٣٠ يوم: كام في المية من غير Gemini — ده اللي بيقول إمتى نستغنى عنه."""
    from django.db.models import Count, Q

    got = model.objects.filter(created_at__gte=since, source__in=('gemini',) + OWN).aggregate(
        total=Count('id'), own=Count('id', filter=Q(source__in=OWN)))
    total = got['total'] or 0
    return {'total': total, 'pct': round(100 * (got['own'] or 0) / total) if total else None}


def _fleet() -> list:
    """Each company with a robot (or HQ settings, or this month's robot cost): its robots, exam, lessons, cost."""
    got = cache.get(FLEET_KEY)
    if got is not None:
        return got
    from django.conf import settings
    from django.utils import timezone
    from django_tenants.utils import tenant_context

    from clients.services import ai_cost
    from robot import exam
    from robot.models import RobotDevice, RobotUnderstanding

    today = timezone.localdate()
    costs = ai_cost.robot_month(today.year, today.month)
    controls = {tb.tenant_id: tb for tb in TenantBrain.objects.all()}
    rows = []
    for client in _clients():
        try:
            with tenant_context(client):
                devices = list(RobotDevice.objects.filter(is_active=True)
                               .only('pk', 'name', 'last_seen_at', 'firmware_version'))
                if not devices and client.pk not in controls and client.pk not in costs:
                    continue
                lessons = RobotUnderstanding.objects.count()
                alone = _alone(RobotUnderstanding, timezone.now() - timedelta(days=ALONE_DAYS))
            last = exam.summary(settings.MEDIA_ROOT / 'robot_exam' / client.schema_name)['last'] or {}
        except Exception:  # noqa: BLE001 — one broken company never hides the others
            logger.warning('robot hq: fleet row failed for %s', client.schema_name, exc_info=True)
            continue
        cost = costs.get(client.pk) or {}
        control = controls.get(client.pk)
        rows.append({
            'pk': client.pk, 'name': client.name, 'schema': client.schema_name,
            'country': getattr(client, 'country', 'EG') or 'EG',
            'devices': [(d.pk, d.name) for d in devices],
            'robots': len(devices), 'online': sum(1 for d in devices if d.is_online),
            'versions': sorted({d.firmware_version for d in devices if d.firmware_version}),
            'exam': last.get('pct'), 'exam_at': (last.get('at') or '')[:10], 'lessons': lessons,
            'alone': alone['pct'], 'heard_month': alone['total'],
            'cost': cost.get('egp'), 'questions': cost.get('questions', 0),
            'brain_on': control.brain_on if control else True,
            **{s: (getattr(control, s) if control else None) for s in _SWITCHES},
            'instructions': control.instructions if control else '', 'note': control.note if control else '',
        })
    cache.set(FLEET_KEY, rows, FLEET_S)
    return rows


def _wifi_robots(fleet) -> list:
    """📶 The robots whose Wi-Fi can be changed from here, and what each board is on (read now, not cached)."""
    from clients.models import Client
    from django_tenants.utils import tenant_context

    from robot import wifimove
    from robot.models import RobotDevice

    said = {
        'waiting': _('مستنيين يجرّبها'), 'ok': _('اتغيّرت واشتغلت'), 'not_joined': _('الباسورد غلط، ورجع للقديمة'),
        'not_found': _('مش لاقي الشبكة، ورجع للقديمة'), 'no_server': _('الشبكة مفيهاش نت، ورجع للقديمة'),
        'bad': _('الاسم أو الباسورد مش مظبوط'), 'restarted': _('الكهربا قطعت وهو بيجرّب، ورجع للقديمة'),
    }
    parts = {'body': _('الجسم'), 'cam': _('الكاميرا')}
    clients = {c.pk: c for c in Client.objects.filter(pk__in=[r['pk'] for r in fleet if r.get('devices')])}
    rows = []
    for r in fleet:
        client = clients.get(r['pk'])
        if client is None:
            continue
        with tenant_context(client):
            for pk, name in r['devices']:
                state = wifimove.state(RobotDevice(pk=pk))
                if state:
                    for p in state['parts']:
                        p.update(label=parts[p['part']], said=said.get(p['result'], ''))
                    rows.append({'value': f'{client.pk}:{pk}', 'company': r['name'], 'name': name, **state})
    return rows


@platform_owner_required
def brain(request, console=None):
    from robot import hq

    hq_brain = MoussBrain.get()
    fleet = _fleet()
    return render(request, 'robot_store/admin/brain.html', {
        'brain': hq_brain, 'fleet': fleet, 'console': console, 'wifi_robots': _wifi_robots(fleet),
        'ambassador_home': hq.ambassador_schema() if hq_brain.ambassador else '',
        'kpis': {'companies': len(fleet), 'robots': sum(r['robots'] for r in fleet),
                 'online': sum(r['online'] for r in fleet),
                 'off': sum(1 for r in fleet if not r['brain_on'])},
    })


@platform_owner_required
@require_POST
def brain_save(request):
    """المخ لكل الروبوتات."""
    row = MoussBrain.get()
    row.instructions = request.POST.get('instructions', '')[:6000]
    row.agent_model = request.POST.get('agent_model', '').strip()[:60]
    row.live_model = request.POST.get('live_model', '').strip()[:60]
    row.live_voice = request.POST.get('live_voice', '').strip()[:30]
    try:
        row.exam_size = max(1, min(int(request.POST.get('exam_size') or 60), 200))
    except ValueError:
        row.exam_size = 60
    row.ambassador = request.POST.get('ambassador') == 'on'
    row.ambassador_schema = request.POST.get('ambassador_schema', '').strip()[:63]
    row.pitch = request.POST.get('pitch', '')[:4000]
    row.updated_by = _who(request)
    row.save()
    _forget_everywhere()
    messages.success(request, '🧠 اتحفظ — هيوصل كل الروبوتات في خلال دقيقة.')
    return redirect(BASE)


def _forget_everywhere() -> None:
    """Every company reads HQ again now (each company's cache is its own)."""
    from django_tenants.utils import tenant_context

    from robot import hq

    cache.delete(FLEET_KEY)
    for client in _clients():
        try:
            with tenant_context(client):
                hq.forget(client.schema_name)
        except Exception:  # noqa: BLE001
            continue


@platform_owner_required
@require_POST
def company_save(request, pk):
    """مفاتيح شركة واحدة وتعليماتها."""
    from django_tenants.utils import tenant_context

    from clients.models import Client
    from robot import hq

    client = get_object_or_404(Client, pk=pk)
    row, _created = TenantBrain.objects.get_or_create(tenant=client)
    row.brain_on = request.POST.get('brain_on') == 'on'
    for name in _SWITCHES:
        setattr(row, name, _TRI.get(request.POST.get(name, ''), None))
    row.instructions = request.POST.get('instructions', '')[:4000]
    row.note = request.POST.get('note', '')[:200]
    row.updated_by = _who(request)
    row.save()
    with tenant_context(client):
        hq.forget(client.schema_name)
    cache.delete(FLEET_KEY)
    messages.success(request, f'🏢 مخ «{client.name}» اتحفظ.')
    return redirect(f'{BASE}#c{client.pk}')


def ask_company(client, text: str) -> dict:
    """The company's own brain, its own data and tools — nothing it does done for real (robot/exam.ask)."""
    from django_tenants.utils import tenant_context

    from erp_core.localization import in_tenant_time
    from robot import agent, exam
    from robot.models import RobotDevice

    with tenant_context(client), in_tenant_time(client):
        device = (RobotDevice.objects.filter(is_active=True, branch__isnull=False).select_related('branch')
                  .order_by('-last_seen_at').first())
        if device is None:
            return {'error': 'الشركة دي مفيهاش روبوت لسه.'}
        if not agent.enabled():
            return {'error': 'المخ مقفول هنا (أو مفيش مفتاح Gemini).'}
        trace, reply = exam.ask(device, exam._examiner(), {'said': text})
    return {'reply': reply or '—', 'device': device.name,
            'tools': [{'name': t.get('name'), 'args': json.dumps(t.get('args') or {}, ensure_ascii=False)[:300],
                       'result': str(t.get('result') or '')[:400]} for t in trace if isinstance(t, dict)]}


@platform_owner_required
@require_POST
def console(request):
    from clients.models import Client

    client = get_object_or_404(Client, pk=request.POST.get('company') or 0)
    text = ' '.join(request.POST.get('text', '').split())[:500]
    result = {'company': client.name, 'company_pk': client.pk, 'text': text}
    if text:
        try:
            result.update(ask_company(client, text))
        except Exception as exc:  # noqa: BLE001 — the page always comes back
            logger.warning('robot hq: console failed for %s', client.schema_name, exc_info=True)
            result['error'] = f'حصل خطأ: {type(exc).__name__}'
    return brain(request, console=result)


@platform_owner_required
@require_POST
def speak(request):
    """جملة تتقال من كل روبوتات الشركة دي (أمر «say» زي اللوحة)."""
    from django_tenants.utils import tenant_context

    from clients.models import Client
    from robot.models import RobotCommand, RobotDevice

    client = get_object_or_404(Client, pk=request.POST.get('company') or 0)
    text = ' '.join(request.POST.get('text', '').split())[:400]
    if not text:
        messages.error(request, 'اكتب الجملة الأول.')
        return redirect(BASE)
    with tenant_context(client):
        devices = list(RobotDevice.objects.filter(is_active=True))
        for device in devices:
            RobotCommand.objects.create(device=device, kind='say', payload={'text': text, 'hq': True})
    if devices:
        messages.success(request, f'📣 هتتقال من {len(devices)} روبوت في «{client.name}».')
    else:
        messages.error(request, f'«{client.name}» مفيهاش روبوت.')
    return redirect(BASE)


@sensitive_post_parameters('password')
@platform_owner_required
@require_POST
def wifi(request):
    """📶 شبكة جديدة لروبوت واحد. الباسورد مابيتحفظش في قاعدة البيانات ومابيرجعش للصفحة (robot/wifimove.py)."""
    from django_tenants.utils import tenant_context

    from clients.models import Client
    from robot import wifimove
    from robot.models import RobotDevice

    company, _sep, robot = request.POST.get('robot', '').partition(':')
    if not (company.isdecimal() and robot.isdecimal()):
        messages.error(request, _('اختار الروبوت الأول.'))
        return redirect(f'{BASE}#wifi')
    client = get_object_or_404(Client, pk=int(company))
    ssid, password = request.POST.get('ssid', '').strip(), request.POST.get('password', '')
    wrong = wifimove.problem(ssid, password)
    if wrong:
        messages.error(request, _('اكتب اسم الشبكة مظبوط.') if wrong == 'ssid'
                       else _('الباسورد لازم من ٨ لـ ٦٣ حرف إنجليزي.'))
        return redirect(f'{BASE}#wifi')
    with tenant_context(client):
        device = get_object_or_404(RobotDevice, pk=int(robot), is_active=True)
        wifimove.ask(device, ssid, password)
        name = device.name
    logger.info('robot hq: %s asked robot %s of %s to change its wifi', _who(request), robot, client.schema_name)
    messages.success(request, _('📶 الشبكة هتوصل لـ «%(robot)s» في أقل من دقيقة. لو ماشتغلتش هيرجع للقديمة لوحده.')
                     % {'robot': name})
    return redirect(f'{BASE}#wifi')
