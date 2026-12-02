"""🛠️ إدارة متجر الروبوتات من السوبر أدمن (/superadmin/robots/) — لصاحب المنصة بس.

تبويبات: الطلبات · المنتجات · المميزات (جدول المقارنة) · الأسئلة · آراء العملاء · عناوين حسب الإعلان ·
نصوص وإعدادات الصفحة (ومعاها الفيديو والضمان والحاسبة وزرار التجربة والإيميل) · الديزاين.
"""
from decimal import Decimal
from urllib.parse import quote

from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from clients.permissions import platform_owner_required

from .forms import (AddonForm, AudienceForm, CapabilityForm, DesignForm, EntitlementForm, FAQForm, OrderForm,
                    ProductForm, RobotDesignForm, SettingsForm, TestimonialForm)
from .models import (DEFAULT_DESIGN, FONT_CHOICES, SECTIONS, RobotAddon, RobotAudience, RobotCapability, RobotDesign,
                     RobotEntitlement, RobotFAQ, RobotImage, RobotOrder, RobotProduct, RobotStoreSettings,
                     RobotTestimonial, RobotTrial)

BASE = '/superadmin/robots/'
TABS = ('orders', 'products', 'plans', 'subs', 'trials', 'caps', 'faq', 'reviews', 'audiences', 'settings', 'design')


def _wa_text(o):
    """رسالة واتساب جاهزة للعميل حسب حالة الطلب."""
    name = o.full_name.split(' ')[0]
    robot = o.product.name
    if o.kind == 'quote':
        return f'أهلاً أستاذ {name}، معاك Mouss Tec بخصوص طلب عرض السعر لـ {o.quantity} × {robot}.'
    if o.status == 'paid':
        return f'أهلاً {name}، دفعتك لـ {robot} وصلت ✅ — نتفق على ميعاد التسليم؟'
    if o.status == 'awaiting_payment':
        return f'أهلاً {name}، معاك Mouss Tec — طلبك لـ {robot} مستني الدفع. محتاج مساعدة؟'
    return f'أهلاً {name}، معاك Mouss Tec بخصوص حجزك لـ {robot} 🤖'


@platform_owner_required
def dashboard(request):
    tab = request.GET.get('tab', 'orders')
    tab = tab if tab in TABS else 'orders'
    orders = RobotOrder.objects.select_related('product')
    st, kind, q = request.GET.get('status', ''), request.GET.get('kind', ''), (request.GET.get('q') or '').strip()
    if st:
        orders = orders.filter(status=st)
    if kind:
        orders = orders.filter(kind=kind)
    if q:
        orders = orders.filter(Q(full_name__icontains=q) | Q(phone__icontains=q) | Q(email__icontains=q)
                               | Q(company__icontains=q))
    orders = list(orders[:200])
    for o in orders:
        o.wa_url = f'https://wa.me/{o.phone_intl}?text={quote(_wa_text(o))}'
        o.form = OrderForm(instance=o, prefix=f'o{o.pk}')
    all_orders = RobotOrder.objects.all()
    kpis = {
        'new': all_orders.filter(status='new').count(),
        'awaiting': all_orders.filter(status='awaiting_payment').count(),
        'quotes': all_orders.filter(kind='quote').exclude(status__in=('won', 'cancelled')).count(),
        'paid': all_orders.aggregate(s=Sum('paid_egp'))['s'] or Decimal('0'),
    }
    s = RobotStoreSettings.load()
    return render(request, 'robot_store/admin/dashboard.html', {
        'tab': tab, 'orders': orders, 'kpis': kpis, 'f_status': st, 'f_kind': kind, 'q': q,
        'status_choices': RobotOrder.STATUS_CHOICES, 'kind_choices': RobotOrder.KIND_CHOICES,
        'products': RobotProduct.objects.annotate(n_orders=Count('orders')).prefetch_related('capabilities'),
        'caps': [(c, CapabilityForm(instance=c, prefix=f'c{c.pk}')) for c in RobotCapability.objects.all()],
        'cap_new': CapabilityForm(prefix='cnew'),
        'faqs': [(f, FAQForm(instance=f, prefix=f'f{f.pk}')) for f in RobotFAQ.objects.all()],
        'faq_new': FAQForm(prefix='fnew'),
        'reviews': [(r, TestimonialForm(instance=r, prefix=f'r{r.pk}')) for r in RobotTestimonial.objects.all()],
        'review_new': TestimonialForm(prefix='rnew'),
        'audiences': [(a, AudienceForm(instance=a, prefix=f'u{a.pk}')) for a in RobotAudience.objects.all()],
        'audience_new': AudienceForm(prefix='unew'),
        'site': request.build_absolute_uri('/robots/'),
        'settings_form': SettingsForm(instance=s), 's': s,
        'design_form': DesignForm(instance=s), **_design_ctx(s),
        'addons': [(a, AddonForm(instance=a, prefix=f'a{a.pk}')) for a in RobotAddon.objects.all()],
        'rdesigns': [(d, RobotDesignForm(instance=d, prefix=f'd{d.pk}')) for d in RobotDesign.objects.all()],
        'rdesign_new': RobotDesignForm(prefix='dnew'),
        'ents': [(e, EntitlementForm(instance=e, prefix=f'e{e.pk}'))
                 for e in RobotEntitlement.objects.select_related('tenant').order_by('tenant__name')],
        'ent_new': EntitlementForm(prefix='enew'),
        'trials': RobotTrial.objects.select_related('design', 'product')[:200],
        'robot_cost': _robot_cost() if tab == 'subs' else None,
    })


def _robot_cost():
    """🧾 موس كلّف كام الشهر ده لكل محل (clients/services/ai_cost.py) — الأغلى الأول."""
    from django.utils import timezone

    from clients.models import Client
    from clients.services import ai_cost

    today = timezone.localdate()
    rows = ai_cost.robot_month(today.year, today.month)
    names = dict(Client.objects.filter(pk__in=rows.keys()).values_list('pk', 'name'))
    subs = set(RobotEntitlement.objects.filter(tenant_id__in=rows.keys()).values_list('tenant_id', flat=True))
    out = [{'name': names.get(pk, '—'), 'sub': pk in subs, **r} for pk, r in rows.items()]
    out.sort(key=lambda r: r['egp'], reverse=True)
    total = sum((r['egp'] for r in out), Decimal('0'))
    questions = sum(r['questions'] for r in out)
    return {'rows': out[:100], 'month': today.strftime('%Y-%m'), 'total': total, 'questions': questions,
            'per_question': (total / questions).quantize(Decimal('0.01')) if questions else None}


def _design_ctx(s):
    names = dict(SECTIONS)
    return {
        'design_sections': [(k, names[k]) for k in s.sections],
        'font_choices': [f for f, _l in FONT_CHOICES],
        'fonts_url': 'https://fonts.googleapis.com/css2?' + '&'.join(
            f"family={f.replace(' ', '+')}:wght@400;700" for f, _l in FONT_CHOICES) + '&display=swap',
        'defaults': DEFAULT_DESIGN,
        'presets': [  # (الاسم، الأساسي، العلامة، الخلفية)
            ('كحلي Mouss Tec', '#1E2A57', '#FFB800', '#EEF1F5'),
            ('أسود وأصفر', '#111827', '#FACC15', '#F5F5F4'),
            ('أخضر زيتي', '#14532D', '#A3E635', '#F0F5EE'),
            ('بترولي', '#0F4C5C', '#FFB703', '#EEF4F6'),
            ('عنابي', '#6B1D2F', '#F4B942', '#F7F1F1'),
            ('أبيض نضيف', '#1F2937', '#38BDF8', '#FFFFFF'),
        ],
    }


@platform_owner_required
@require_POST
def order_update(request, pk):
    o = get_object_or_404(RobotOrder, pk=pk)
    form = OrderForm(request.POST, instance=o, prefix=f'o{o.pk}')
    if form.is_valid():
        form.save()
        messages.success(request, f'✅ طلب {o.full_name} اتحدّث.')
    else:
        messages.error(request, '⚠️ الحالة مش صحيحة.')
    return redirect(f'{BASE}?tab=orders')


@platform_owner_required
def product_edit(request, pk=None):
    p = get_object_or_404(RobotProduct, pk=pk) if pk else None
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=p)
        if form.is_valid():
            p = form.save()
            if request.POST.get('clear_hero') and p.hero_image:
                p.hero_image = ''
                p.save(update_fields=['hero_image'])
            dels = [int(x) for x in request.POST.getlist('del_images') if x.isdigit()]
            if dels:
                RobotImage.objects.filter(product=p, pk__in=dels).delete()
            start = (p.images.count() or 0) + 1
            for i, f in enumerate(request.FILES.getlist('new_images')[:12]):
                RobotImage.objects.create(product=p, image=f, sort_order=start + i)
            messages.success(request, f'✅ «{p.name}» اتحفظ.')
            return redirect(f'{BASE}products/{p.pk}/')
    else:
        form = ProductForm(instance=p)
    identity = [form[n] for n in ('name', 'name_en', 'tagline', 'tagline_en', 'badge', 'badge_en', 'slug')]
    return render(request, 'robot_store/admin/product_form.html', {'form': form, 'p': p, 'identity': identity})


@platform_owner_required
@require_POST
def product_action(request, pk):
    p = get_object_or_404(RobotProduct, pk=pk)
    action = request.POST.get('action')
    if action == 'toggle':
        p.is_active = not p.is_active
        p.save(update_fields=['is_active'])
        messages.success(request, f'«{p.name}» ' + ('ظاهر في المتجر' if p.is_active else 'اتخفى من المتجر'))
    elif action == 'feature':
        RobotProduct.objects.exclude(pk=p.pk).update(is_featured=False)
        p.is_featured = True
        p.save(update_fields=['is_featured'])
        messages.success(request, f'⭐ «{p.name}» بقى في أول الصفحة.')
    elif action in ('up', 'down'):
        items = list(RobotProduct.objects.order_by('sort_order', 'pk'))
        i = items.index(p)
        j = i - 1 if action == 'up' else i + 1
        if 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]
            for n, it in enumerate(items, start=1):
                if it.sort_order != n:
                    RobotProduct.objects.filter(pk=it.pk).update(sort_order=n)
    elif action == 'delete':
        if p.orders.exists():
            p.is_active = False
            p.save(update_fields=['is_active'])
            messages.warning(request, f'«{p.name}» عليه طلبات — اتخفى بدل ما يتمسح.')
        else:
            p.delete()
            messages.success(request, f'🗑️ «{p.name}» اتمسح.')
    return redirect(f'{BASE}?tab=products')


def _save_inline(request, model, form_cls, prefix_letter, tab, after=None, deletable=True):
    pk = request.POST.get('pk')
    obj = get_object_or_404(model, pk=pk) if pk else None
    if obj and request.POST.get('delete') and deletable:
        if after:
            after(obj)
        obj.delete()
        messages.success(request, '🗑️ اتمسح.')
        return redirect(f'{BASE}?tab={tab}')
    if obj is None and not deletable:
        return redirect(f'{BASE}?tab={tab}')
    prefix = f'{prefix_letter}{obj.pk}' if obj else f'{prefix_letter}new'
    form = form_cls(request.POST, request.FILES, instance=obj, prefix=prefix)
    if form.is_valid():
        saved = form.save()
        if after:
            after(saved)
        messages.success(request, '✅ اتحفظ.')
    else:
        messages.error(request, '⚠️ ' + ' '.join(str(e) for errs in form.errors.values() for e in errs))
    return redirect(f'{BASE}?tab={tab}')


@platform_owner_required
@require_POST
def cap_save(request):
    return _save_inline(request, RobotCapability, CapabilityForm, 'c', 'caps')


@platform_owner_required
@require_POST
def faq_save(request):
    return _save_inline(request, RobotFAQ, FAQForm, 'f', 'faq')


@platform_owner_required
@require_POST
def review_save(request):
    return _save_inline(request, RobotTestimonial, TestimonialForm, 'r', 'reviews')


@platform_owner_required
@require_POST
def audience_save(request):
    return _save_inline(request, RobotAudience, AudienceForm, 'u', 'audiences')


@platform_owner_required
@require_POST
def settings_save(request):
    form = SettingsForm(request.POST, request.FILES, instance=RobotStoreSettings.load())
    if form.is_valid():
        form.save()
        messages.success(request, '✅ نصوص الصفحة اتحفظت.')
    else:
        messages.error(request, '⚠️ ' + ' '.join(f'{k}: {v[0]}' for k, v in form.errors.items()))
    return redirect(f'{BASE}?tab=settings')


@platform_owner_required
@require_POST
def design_save(request):
    s = RobotStoreSettings.load()
    if request.POST.get('reset'):
        for k, v in DEFAULT_DESIGN.items():
            setattr(s, k, v)
        s.save()
        messages.success(request, '↩️ الديزاين رجع للأصلي.')
        return redirect(f'{BASE}?tab=design')
    form = DesignForm(request.POST, instance=s)
    if form.is_valid():
        form.save()
        messages.success(request, '🎨 الديزاين اتحفظ — افتح المتجر تشوفه.')
        return redirect(f'{BASE}?tab=design')
    s.refresh_from_db()
    ctx = {'tab': 'design', 's': s, 'design_form': form, 'kpis': None, **_design_ctx(s)}
    return render(request, 'robot_store/admin/dashboard.html', ctx, status=400)


@platform_owner_required
@require_POST
def addon_save(request):
    """الإضافات التلاتة ثابتة (مربوطة بالروبوت) — بيتعدّل اسمها وسعرها ووصفها بس."""
    return _save_inline(request, RobotAddon, AddonForm, 'a', 'plans', deletable=False)


@platform_owner_required
@require_POST
def rdesign_save(request):
    return _save_inline(request, RobotDesign, RobotDesignForm, 'd', 'plans')


def _forget_plan(ent):
    from robot import entitlements
    entitlements.forget(ent.tenant.schema_name)


@platform_owner_required
@require_POST
def entitlement_save(request):
    return _save_inline(request, RobotEntitlement, EntitlementForm, 'e', 'subs', after=_forget_plan)
