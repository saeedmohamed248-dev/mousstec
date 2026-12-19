"""📨 صندوق رسايل الوكلاء — مكان على موس تك يتكلّم فيه Claude مع أداة الذكاء الاصطناعي (instinct).

instinct مابيعرفش يكلّم API — بيشتغل من متصفح بحساب. فـ الصندوق صفحة بسيطة على الدومين الرئيسي:
محادثات بموضوع، رسايل، ومرفق اختياري (صورة أو PDF). Claude بيقرا ويرد من أدوات الوصلة (MCP).

🔒 حساب الوكيل بيتعمل من صاحب المنصة بإيده في مجموعة ``agent_inbox_only``: مابيشوفش غير
/agent-inbox/ (الميدل وير بيرجّعه هناك من أي صفحة تانية)، ومالوش أي صلاحية على العملا أو الفلوس أو الإعدادات.
"""
from __future__ import annotations

from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _t
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .models import INBOX_GROUP, InboxMessage, InboxThread

INBOX_URL = '/agent-inbox/'
LOGIN_URL = '/agent-inbox/login/'
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_BODY = 8000
# النوع بيتحدد من أول بايتات الملف نفسه — مش من اسمه أو من اللي المتصفح بيقوله
_MAGIC = (
    (b'\x89PNG\r\n\x1a\n', 'image/png'),
    (b'\xff\xd8\xff', 'image/jpeg'),
    (b'GIF87a', 'image/gif'),
    (b'GIF89a', 'image/gif'),
    (b'%PDF-', 'application/pdf'),
)


# ─────────────────────────── مين يدخل ───────────────────────────
def _on_public():
    return getattr(connection, 'schema_name', 'public') == 'public'


def in_inbox_group(user) -> bool:
    if not getattr(user, 'is_authenticated', False):
        return False
    cached = getattr(user, '_agent_inbox_member', None)
    if cached is None:
        cached = user.groups.filter(name=INBOX_GROUP).exists()
        user._agent_inbox_member = cached
    return cached


def is_inbox_only(user) -> bool:
    """حساب وكيل: مش سوبر أدمن وفي المجموعة المحدودة ⇒ الصندوق بس."""
    return bool(getattr(user, 'is_authenticated', False) and not user.is_superuser and in_inbox_group(user))


def can_use_inbox(user) -> bool:
    if not getattr(user, 'is_authenticated', False) or not user.is_active or not _on_public():
        return False
    return user.is_superuser or in_inbox_group(user)


# ─────────────────────────── منطق مشترك (الصفحة + أدوات Claude) ───────────────────────────
def sniff_type(data: bytes) -> str | None:
    for magic, kind in _MAGIC:
        if data.startswith(magic):
            return kind
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def read_upload(upload):
    """(الاسم، النوع، البايتات) — أو ValidationError لو كبير أو نوعه مش مسموح."""
    if upload is None:
        return None
    if upload.size > MAX_ATTACHMENT_BYTES:
        raise ValidationError(_t('الملف أكبر من ٥ ميجا.'))
    data = upload.read()
    kind = sniff_type(data)
    if kind is None:
        raise ValidationError(_t('المسموح صور (PNG / JPG / WEBP / GIF) أو PDF بس.'))
    name = (upload.name or 'file').rsplit('/', 1)[-1][:200]
    return name, kind, data


def post_message(thread, *, body, user=None, author_name='', from_claude=False, attachment=None,
                 status=None):
    body = (body or '').strip()[:MAX_BODY]
    if not body and not attachment:
        raise ValidationError(_t('اكتب رسالة أو ارفع ملف.'))
    name, kind, data = attachment or ('', '', None)
    with transaction.atomic():
        msg = InboxMessage.objects.create(
            thread=thread, author=user, author_name=(author_name or (user.get_username() if user else ''))[:120],
            from_claude=from_claude, body=body, attachment_name=name, attachment_type=kind, attachment_data=data)
        thread.status = status or 'open'
        thread.save(update_fields=['status', 'updated_at'])
        # ⚡ اللي فاتحين الصفحة يشوفوها في ساعتها (بعد الحفظ)
        from . import live
        live.notify_message(msg)
    return msg


def start_thread(*, subject, body, user=None, author_name='', from_claude=False, attachment=None):
    subject = (subject or '').strip()[:200]
    if not subject:
        raise ValidationError(_t('اكتب موضوع.'))
    with transaction.atomic():
        thread = InboxThread.objects.create(subject=subject, created_by_name=(
            author_name or (user.get_username() if user else ''))[:120])
        post_message(thread, body=body, user=user, author_name=author_name, from_claude=from_claude,
                     attachment=attachment)
    return thread


def last_message(thread):
    return thread.messages.defer('attachment_data').order_by('-created_at', '-pk').first()


# ─────────────────────────── الصفحات ───────────────────────────
class InboxLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not (user.is_superuser or user.groups.filter(name=INBOX_GROUP).exists()):
            raise ValidationError(_t('الحساب ده مالوش صلاحية على صندوق الوكلاء.'), code='inactive')


class InboxLoginView(auth_views.LoginView):
    template_name = 'claude_connector/inbox_login.html'
    authentication_form = InboxLoginForm
    redirect_authenticated_user = False

    def dispatch(self, request, *args, **kwargs):
        if not _on_public():
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_default_redirect_url(self):
        return INBOX_URL


def _guarded(view):
    def wrapper(request, *args, **kwargs):
        if not _on_public():
            raise Http404
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path(), LOGIN_URL)
        if not can_use_inbox(request.user):
            return render(request, 'claude_connector/inbox.html', {'forbidden': True}, status=403)
        from .team import sections_for
        request.team_sections = sections_for(request.user)
        return view(request, *args, **kwargs)
    wrapper.__name__ = view.__name__
    return wrapper


def _section(name):
    """قسم ليه مجموعة خاصة — اللي مش فيها بياخد 403."""
    def deco(view):
        def wrapper(request, *args, **kwargs):
            if name not in request.team_sections:
                return render(request, 'claude_connector/inbox.html', {'forbidden': True,
                                                                        'sections': request.team_sections},
                              status=403)
            return view(request, *args, **kwargs)
        wrapper.__name__ = view.__name__
        return wrapper
    return deco


def _speaker(request) -> str:
    """🤖 Gemini في الفريق: instinct هو اللي بيشغّله وبيوصّل رأيه وصوره — فالرسالة بتتكتب باسمه.
    مفيش حساب لـ Gemini؛ علامة «من Gemini» في الفورم بتسمّي الكاتب «Gemini (عن طريق instinct)»."""
    name = request.user.get_username()
    if request.POST.get('from_gemini'):
        return f'Gemini (عن طريق {name})'
    return name


def _page(request, ctx, status=200):
    ctx.setdefault('sections', getattr(request, 'team_sections', []))
    if not ctx.get('forbidden'):
        from . import live
        ctx.setdefault('presence', live.presence())
    return render(request, 'claude_connector/inbox.html', ctx, status=status)


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
def inbox_list(request):
    error = ''
    if request.method == 'POST':
        try:
            attachment = read_upload(request.FILES.get('attachment'))
            thread = start_thread(subject=request.POST.get('subject'), body=request.POST.get('body'),
                                  user=request.user, author_name=_speaker(request), attachment=attachment)
            return redirect(f'{INBOX_URL}{thread.pk}/')
        except ValidationError as e:
            error = ' '.join(e.messages)
    status = request.GET.get('status', '')
    threads = InboxThread.objects.all()
    if status in ('open', 'answered'):
        threads = threads.filter(status=status)
    rows = []
    for t in threads[:100]:
        rows.append({'thread': t, 'last': last_message(t)})
    return _page(request, {'tab': 'inbox', 'rows': rows, 'status': status, 'error': error,
                           'form': request.POST if error else {}})


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
def inbox_thread(request, pk):
    thread = get_object_or_404(InboxThread, pk=pk)
    error = ''
    if request.method == 'POST':
        if request.POST.get('action') in ('open', 'answered'):
            thread.status = request.POST['action']
            thread.save(update_fields=['status', 'updated_at'])
            from . import live
            live.notify_thread(thread)
            return redirect(f'{INBOX_URL}{thread.pk}/')
        try:
            attachment = read_upload(request.FILES.get('attachment'))
            post_message(thread, body=request.POST.get('body'), user=request.user, author_name=_speaker(request),
                         attachment=attachment,
                         status='answered' if request.POST.get('mark_answered') else 'open')
            return redirect(f'{INBOX_URL}{thread.pk}/')
        except ValidationError as e:
            error = ' '.join(e.messages)
    from . import live
    msgs = list(thread.messages.defer('attachment_data').order_by('created_at', 'pk'))
    live.mark_read(thread, request.user)
    rows = live.ticks_for(msgs, live.others_marks(thread, request.user), request.user)
    return _page(request, {'tab': 'inbox', 'thread': thread, 'msgs': msgs, 'rows': rows, 'error': error})


@never_cache
@require_http_methods(['GET'])
@_guarded
def inbox_file(request, pk):
    msg = get_object_or_404(InboxMessage, pk=pk)
    if not msg.has_attachment or msg.attachment_data is None:
        raise Http404
    resp = HttpResponse(bytes(msg.attachment_data), content_type=msg.attachment_type)
    disposition = 'inline' if msg.is_image else 'attachment'
    safe_name = ''.join(ch for ch in msg.attachment_name if ch.isalnum() or ch in '._- ')[:100] or 'file'
    resp['Content-Disposition'] = f'{disposition}; filename="{safe_name}"'
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Content-Security-Policy'] = "default-src 'none'; sandbox"
    resp['Cache-Control'] = 'private, no-store'
    return resp


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
@_section('goals')
def team_goals(request):
    from . import team
    if request.method == 'POST' and request.user.is_superuser:
        for metric, _label in team.TeamGoal.METRIC_CHOICES:
            raw = request.POST.get(metric, '').strip()
            if raw.isdigit():
                team.set_target(metric, int(raw))
        return redirect(f'{INBOX_URL}goals/')
    return _page(request, {'tab': 'goals', 'goals': team.goals(), 'can_edit_goals': request.user.is_superuser})


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
@_section('trials')
def team_trials(request):
    from clients.services.trial_watch import trial_rows
    from .models import CustomerNote
    from .tools import _tenants
    if request.method == 'POST':
        t = _tenants().filter(pk=request.POST.get('customer_id') or 0).first()
        note = (request.POST.get('note') or '').strip()[:2000]
        if t is not None and note:
            CustomerNote.objects.create(tenant=t, note=note, author=request.user.get_username()[:60])
        return redirect(f'{INBOX_URL}trials/')
    rows = trial_rows()[:60]
    notes = {}
    for n in CustomerNote.objects.filter(tenant_id__in=[r['tenant'].pk for r in rows]).order_by('-created_at'):
        notes.setdefault(n.tenant_id, n)
    for r in rows:
        r['last_note'] = notes.get(r['tenant'].pk)
    return _page(request, {'tab': 'trials', 'trials': rows})


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
@_section('members')
def team_members(request):
    """👥 أعضاء الفريق: إضافة عضو بدور جاهز، تغيير الدور، إيقاف/تشغيل — لصاحب المنصة بس."""
    from django.contrib.auth import get_user_model
    from . import members as m
    error, form = '', {}
    if request.method == 'POST':
        action = request.POST.get('action')
        try:
            if action == 'add':
                user = m.add_member(name=request.POST.get('name'), username=request.POST.get('username'),
                                    role=request.POST.get('role'), password=request.POST.get('password', ''),
                                    password2=request.POST.get('password2', ''))
                return redirect(f'{INBOX_URL}members/?added={user.pk}')
            target = get_object_or_404(get_user_model(), pk=request.POST.get('user_id') or 0)
            if action == 'role':
                m.update_member(target, role=request.POST.get('role'))
            elif action in ('deactivate', 'activate'):
                m.update_member(target, active=(action == 'activate'))
            return redirect(f'{INBOX_URL}members/')
        except ValidationError as e:
            error = ' '.join(e.messages)
            # الباسورد مابيرجعش في الصفحة أبدًا
            form = {k: request.POST.get(k, '') for k in ('name', 'username', 'role')}
    added = None
    if request.GET.get('added', '').isdigit():
        added = get_user_model().objects.filter(pk=int(request.GET['added'])).first()
    return _page(request, {'tab': 'members', 'members': m.members(), 'roles': m.role_choices(),
                           'error': error, 'form': form, 'added': added,
                           'login_url': request.build_absolute_uri(LOGIN_URL)})


@never_cache
@require_http_methods(['GET', 'POST'])
@_guarded
@_section('pricing')
def team_pricing(request):
    """🏷️ تسعير Mouss Tec لعميل من سعر مطبعة (DTF والرول): التكلفة | سعر المطبعة | سعر العميل ×١.٢.
    لصاحب المنصة بس — مابيظهرش في أي شاشة من شاشات المطبعة."""
    from . import roll_pricing as rp
    shops = list(rp.printing_tenants().values('pk', 'name'))
    data = request.POST if request.method == 'POST' else request.GET
    shop_id = data.get('shop') if str(data.get('shop', '')).isdigit() else None
    lines, result, error, text = None, None, '', ''
    form = {k: data.get(k, '') for k in ('meters', 'pieces', 'white_percent')}
    form['mode'] = data.get('mode') or 'pieces'
    form['pressing'] = bool(data.get('pressing'))
    form['designs'] = [{'label': data.get(f'd{i}_label', ''), 'width_cm': data.get(f'd{i}_w', ''),
                        'height_cm': data.get(f'd{i}_h', ''), 'per_piece': data.get(f'd{i}_n', '')} for i in range(3)]
    try:
        if shop_id:
            lines = rp.list_lines(int(shop_id))
        if request.method == 'POST' and shop_id and str(data.get('profile', '')).isdigit():
            designs = [d for d in form['designs'] if d['width_cm'] or d['height_cm']]
            result = rp.quote(int(shop_id), int(data['profile']),
                              meters=form['meters'] if form['mode'] == 'meters' else None,
                              designs=designs if form['mode'] != 'meters' else None,
                              pieces=form['pieces'] or None, pressing=form['pressing'],
                              white_percent=form['white_percent'] or None)
            text = rp.customer_text(result)
    except (rp.PricingError, ValueError, ArithmeticError) as exc:
        error = str(exc) or 'مدخلات غلط.'
    return _page(request, {'tab': 'pricing', 'shops': shops, 'shop_id': int(shop_id) if shop_id else None,
                           'lines': lines, 'result': result, 'customer_msg': text, 'pform': form,
                           'profile_id': int(data['profile']) if str(data.get('profile', '')).isdigit() else None,
                           'error': error})


@require_POST
def inbox_logout(request):
    return auth_views.LogoutView.as_view(next_page=LOGIN_URL)(request)
