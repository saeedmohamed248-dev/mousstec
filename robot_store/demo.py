"""🧪 «جرّب موس» — العميل يكلّم نفس مخ موس من اللاب/الموبايل قبل ما يحجز.

- كود على الإيميل (التجربة لكل إيميل مرة في اليوم، وحد لكل IP) — والإيميل بيتسجّل في «التجارب» كعميل مهتم.
- بيانات محل تجريبي (RobotStoreSettings.demo_schema — اعمله بـ manage.py seed_demo) وبصفة زبون:
  مفيش بيع ولا شراء ولا تعديل في أي حاجة.
- المدة والأسئلة محدودين من السوبر أدمن، والإضافات اللي العميل اختارها بس هي اللي شغالة في التجربة.
- السماع في متصفح العميل (ببلاش)، والرد بنفس مخ المحل، والصوت صوت موس (ولو مش متاح: صوت المتصفح).
"""
import logging
import secrets
import time
from datetime import timedelta
from types import SimpleNamespace

from django.core.cache import cache
from django.core.mail import send_mail
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import rigs
from .lang import from_link
from .models import RobotAddon, RobotDesign, RobotProduct, RobotStoreSettings, RobotTrial

logger = logging.getLogger('mouss_tec_core')
SESSION = 'robot_trial'
CODES_PER_HOUR = 3            # لكل إيميل
CODES_PER_IP_HOUR = 6         # 🐛 [FIX]: من غيره IP واحد يبعت أكواد لإيميلات ناس كتير (٣ لكل إيميل)
CODE_TRIES = 5                # 🐛 [FIX]: الكود ٦ أرقام ومكانش ليه حد محاولات — بعد ٥ غلط بيتلغي
TRIALS_PER_IP_DAY = 3
DEVICE_UID = 'web-demo'


def _ip(request):
    # 🐛 [FIX]: كانت بتاخد أي نص في X-Forwarded-For زي ما هو — مش IP سليم = عمود inet بيقع.
    from erp_core.client_ip import client_ip
    return client_ip(request)


def _hit(key, limit, ttl):
    """عدّاد بسيط في الكاش — True لو عدّى الحد."""
    try:
        cache.add(key, 0, ttl)
        return cache.incr(key) > limit
    except Exception:
        return False


def _demo_ready(s):
    from clients.models import Client
    return bool(s.demo_enabled and s.demo_schema and Client.objects.filter(schema_name=s.demo_schema).exists())


def _trial(request):
    pk = request.session.get(SESSION, {}).get('trial')
    return RobotTrial.objects.filter(pk=pk).first() if pk else None


TESTER_SECONDS, TESTER_QUESTIONS = 3600, 500     # تجربتك انت: ساعة و٥٠٠ سؤال، وتبدأ تاني وقت ما تحب


def _limits(trial, s):
    return (TESTER_SECONDS, TESTER_QUESTIONS) if trial is not None and trial.tester else (s.demo_seconds, s.demo_questions)


def _left(trial, s):
    if trial is None or trial.started_at is None:
        return 0, 0
    seconds, questions = _limits(trial, s)
    secs = max(0, int(seconds - (timezone.now() - trial.started_at).total_seconds()))
    return secs, max(0, questions - trial.questions)


@from_link
def try_page(request):
    s = RobotStoreSettings.load()
    product = RobotProduct.objects.filter(slug=request.GET.get('product') or 'mouss', is_active=True).first()
    did = request.GET.get('design') or ''
    design = RobotDesign.objects.filter(pk=did, is_active=True).first() if did.isdigit() else None
    design = design or RobotDesign.objects.filter(is_active=True).first()
    keys = [k for k in (request.GET.get('addons') or '').split(',') if k]
    addons = list(RobotAddon.objects.filter(key__in=keys, is_active=True))
    trial = _trial(request)
    secs, qs = _left(trial, s)
    back = f"{product.get_absolute_url() if product else '/robots/'}?design={design.pk if design else ''}" \
           f"&addons={','.join(a.key for a in addons)}#build"
    return render(request, 'robot_store/try.html', {
        's': s, 'product': product, 'design': design, 'addons': addons, 'ready': _demo_ready(s),
        'rig': rigs.rig_for(design.rig) if design else None,
        'active': bool(trial and (secs > 0 and qs > 0)), 'secs': secs, 'qs': qs, 'back': back,
        'addon_keys': ','.join(a.key for a in addons),
    })


# 🧾 بيانات اللي بيجرّب قبل التجربة: (الخانة، أقصى طول، لازم؟، الرسالة لو ناقصة)
DETAILS = (
    ('full_name', 120, True, 'اكتب اسمك.'),
    ('phone', 30, True, 'اكتب رقم موبايل صحيح.'),
    ('company', 150, False, ''),
    ('shop', 150, True, 'اكتب اسم محلك أو شركتك.'),
    ('field', 120, True, 'اختار مجالك.'),
    ('city', 80, True, 'اكتب مدينتك.'),
    ('address', 250, True, 'اكتب عنوان المحل.'),
    ('details', 1000, False, ''),
)


def _details(post):
    """(البيانات، رسالة الخطأ أو '')."""
    info = {k: ' '.join((post.get(k) or '').split())[:n] for k, n, _req, _msg in DETAILS}
    if not info['shop'] and info['company']:
        info['shop'] = info['company']                     # شركة من غير محل: اسم الشركة
    for k, _n, req, msg in DETAILS:
        if req and len(info[k]) < 2:
            return info, msg
    digits = ''.join(c for c in info['phone'].translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')) if c.isdigit())
    if not 8 <= len(digits) <= 15:
        return info, 'اكتب رقم موبايل صحيح.'
    info['phone'] = ('+' if info['phone'].lstrip().startswith('+') else '') + digits
    return info, ''


def _tester(request, email, s) -> bool:
    """إيميلات التجربة الداخلية (الإعدادات) أو السوبر أدمن: من غير كود ولا بيانات ولا حد في اليوم."""
    if getattr(getattr(request, 'user', None), 'is_superuser', False):
        return True
    allowed = {line.strip().lower() for line in (s.demo_testers or '').replace(',', '\n').splitlines()}
    return bool(email) and email in allowed


def _begin_trial(request, s, email, info, tester=False):
    did = str(request.POST.get('design') or '')
    product = RobotProduct.objects.filter(slug=request.POST.get('product') or 'mouss').first()
    trial = RobotTrial.objects.create(
        email=email, ip=_ip(request), started_at=timezone.now(), product=product, tester=tester,
        design=RobotDesign.objects.filter(pk=did).first() if did.isdigit() else None,
        **{k: v for k, v in (info or {}).items() if k in {d[0] for d in DETAILS}})
    keys = [a.key for a in RobotAddon.objects.filter(key__in=(request.POST.get('addons') or '').split(','))]
    request.session[SESSION] = {'trial': trial.pk, 'addons': keys}
    seconds, questions = _limits(trial, s)
    return JsonResponse({'ok': True, 'started': True, 'seconds': seconds, 'questions': questions})


@require_POST
def try_code(request):
    s = RobotStoreSettings.load()
    if not _demo_ready(s):
        return JsonResponse({'error': 'التجربة مش متاحة دلوقتي — كلّمنا واتساب.'}, status=503)
    email = (request.POST.get('email') or '').strip().lower()[:254]
    if '@' not in email or '.' not in email.split('@')[-1]:
        return JsonResponse({'error': 'اكتب إيميل صحيح.'}, status=400)
    if _tester(request, email, s):
        return _begin_trial(request, s, email, _details(request.POST)[0], tester=True)
    info, problem = _details(request.POST)
    if problem:
        return JsonResponse({'error': problem}, status=400)
    hour = int(time.time() // 3600)
    if (_hit(f'robot:trial:code:{email}:{hour}', CODES_PER_HOUR, 3700)
            or _hit(f'robot:trial:codeip:{_ip(request) or "none"}:{hour}', CODES_PER_IP_HOUR, 3700)):
        return JsonResponse({'error': 'طلبت كود كتير — استنى ساعة.'}, status=429)
    code = f'{secrets.randbelow(1000000):06d}'
    cache.set(f'robot:trial:otp:{email}', code, 600)
    cache.set(f'robot:trial:info:{email}', info, 900)
    cache.delete(f'robot:trial:tries:{email}')
    try:
        send_mail('🤖 كود تجربة موس', f'كود تجربة موس: {code}\nصالح 10 دقايق.\n\n— Mouss Tec', None, [email])
    except Exception:
        logger.exception('[ROBOTS] trial code email failed')
        return JsonResponse({'error': 'مقدرناش نبعت الإيميل دلوقتي — جرّب تاني.'}, status=502)
    return JsonResponse({'ok': True})


@require_POST
def try_start(request):
    s = RobotStoreSettings.load()
    if not _demo_ready(s):
        return JsonResponse({'error': 'التجربة مش متاحة دلوقتي.'}, status=503)
    email = (request.POST.get('email') or '').strip().lower()[:254]
    code = (request.POST.get('code') or '').strip()
    expected = cache.get(f'robot:trial:otp:{email}')
    if not expected or not secrets.compare_digest(str(expected), code):
        if expected and _hit(f'robot:trial:tries:{email}', CODE_TRIES - 1, 600):
            cache.delete(f'robot:trial:otp:{email}')   # محاولات كتير: الكود ده اتحرق
        return JsonResponse({'error': 'الكود غلط أو خلص — اطلب كود جديد.'}, status=400)
    cache.delete(f'robot:trial:otp:{email}')
    since = timezone.now() - timedelta(hours=24)
    if RobotTrial.objects.filter(email=email, started_at__gte=since, tester=False).exists():
        return JsonResponse({'error': 'جرّبت موس النهارده — احجز روبوتك أو ارجع بكرة.'}, status=429)
    ip = _ip(request)
    if ip and RobotTrial.objects.filter(ip=ip, started_at__gte=since, tester=False).count() >= TRIALS_PER_IP_DAY:
        return JsonResponse({'error': 'تجارب كتير من نفس الجهاز النهارده.'}, status=429)
    return _begin_trial(request, s, email, cache.get(f'robot:trial:info:{email}') or {})


def _brain(schema, text, addons):
    """نفس مخ موس — في المحل التجريبي، بصفة زبون، وبالإضافات اللي اختارها بس."""
    from django_tenants.utils import schema_context

    from robot import entitlements

    with schema_context(schema):
        from inventory.models import Branch
        from robot import views
        from robot.models import RobotDevice

        device = RobotDevice.objects.filter(device_uid=DEVICE_UID).first()
        if device is None:
            branch = Branch.objects.order_by('id').first()
            if branch is None:
                return 'المحل التجريبي لسه مالوش فرع.'
            device = RobotDevice(device_uid=DEVICE_UID, branch=branch, name='🌐 تجربة الموقع')
            device.issue_token()
            device.save()
        request = SimpleNamespace(data={'transcript': text, 'ptt': '1', 'phone': '1'}, robot_employee=None)
        with entitlements.override({k: k in addons for k in entitlements.SKILLS}):
            body, _listen = views._voice_turn(request, device, None, {'t0': time.monotonic()})
        return _for_the_web(str(body.get('reply') or ''), device)


# 🐛 [FIX]: من تجربة الموقع — الزائر بيكلّم موس «بصفة زبون» على محل تجريبي، والردود كانت بتاعة الروبوت
#    اللي في المحل: «قولي الرقم السري بتاعك (بتاع صفحة الكاشير)» (الزائر مالوش رقم، وكان بيعيد السؤال
#    للأبد — وحالة الفاتورة متشاركة بين كل الزوار)، و«التشغيل محتاج مخ موس على الكمبيوتر — البوردة دي
#    مبتشغلش صوت» (كلام فني ملوش معنى للزبون). بيتقالوا بكلام التجربة نفسها.
DEMO_STAFF_ONLY = ('الفواتير والمخزون والمصروفات بالصوت للموظفين بس — كل موظف برقمه السري أو بوشّه. '
                   'في التجربة دي اسألني عن أي قطعة: موجودة؟ بكام؟ تركب على أنهي عربية؟')
DEMO_NO_SOUND = ('في المحل بشغّل قرآن وموسيقى هادية وأغاني بالأمر، وبعلّي وأوطّي الصوت — هنا في الموقع '
                 'مش هقدر أشغّل صوت. جرّب تسألني عن قطعة أو سعر.')


def _for_the_web(reply: str, device) -> str:
    from robot import assistant, wizard

    if 'الرقم السري' in reply:
        wizard._end(device)                  # nobody's PIN on the web: the invoice isn't started
        return DEMO_STAFF_ONLY
    if reply == assistant.NO_SPEAKERS:
        return DEMO_NO_SOUND
    return reply


@require_POST
def try_ask(request):
    s = RobotStoreSettings.load()
    trial = _trial(request)
    secs, qs = _left(trial, s)
    if trial is None:
        return JsonResponse({'error': 'ابدأ التجربة الأول.'}, status=403)
    if secs <= 0 or qs <= 0:
        return JsonResponse({'error': 'التجربة خلصت.', 'done': True}, status=403)
    text = (request.POST.get('text') or '').strip()[:300]
    if not text:
        return JsonResponse({'error': 'قول حاجة الأول.'}, status=400)
    try:
        reply = _brain(s.demo_schema, text, request.session.get(SESSION, {}).get('addons', []))
    except Exception:
        logger.exception('[ROBOTS] demo brain failed')
        return JsonResponse({'reply': 'معلش، المخ مشغول ثانية — قول تاني.', 'seconds': secs, 'questions': qs})
    # 🐛 [FIX]: «questions + 1» من النسخة اللي في الذاكرة — سؤالين في نفس اللحظة كانوا بيتعدّوا واحد.
    RobotTrial.objects.filter(pk=trial.pk).update(questions=F('questions') + 1)
    return JsonResponse({'reply': reply, 'seconds': secs, 'questions': qs - 1})


@require_POST
def try_say(request):
    """صوت موس للرد (WAV) — 204 لو مش متاح، والصفحة بتتكلم بصوت المتصفح."""
    s = RobotStoreSettings.load()
    trial = _trial(request)
    secs, _qs = _left(trial, s)
    text = (request.POST.get('text') or '').strip()[:400]
    if trial is None or secs <= 0 or not text:
        return HttpResponse(status=204)
    try:
        from django_tenants.utils import schema_context

        from robot import audio
        with schema_context(s.demo_schema):
            wav = audio.synthesize_wav(text)
    except Exception:
        logger.warning('[ROBOTS] demo voice failed', exc_info=True)
        wav = None
    return HttpResponse(wav, content_type='audio/wav') if wav else HttpResponse(status=204)
