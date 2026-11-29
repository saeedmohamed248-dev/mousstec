"""🤖 صفحات متجر الروبوتات (عامة)."""
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import rigs
from .models import RobotAddon, RobotCapability, RobotDesign, RobotFAQ, RobotOrder, RobotProduct, RobotStoreSettings
from .services import confirm_to_customer, notify_new_order, quote, start_payment


def _products():
    return RobotProduct.objects.filter(is_active=True).prefetch_related('images', 'capabilities')


def index(request):
    s = RobotStoreSettings.load()
    products = list(_products())
    featured = next((p for p in products if p.is_featured), products[0] if products else None)
    # جدول المقارنة: الروبوتات اللي ليها مميزات بس (كارت «قريباً» من غير مميزات مايتقارنش بـ «—» في كل سطر)
    compare = [p for p in products if p.capabilities.all()]
    used = {c.pk for p in compare for c in p.capabilities.all()}
    caps = [c for c in RobotCapability.objects.filter(is_active=True) if c.pk in used]
    show_compare = _compare_shown(s, products) and bool(caps)
    return render(request, 'robot_store/index.html', {
        's': s, 'featured': featured, 'products': products, 'caps': caps,
        'compare_products': compare, 'show_compare': show_compare,
        'faqs': RobotFAQ.objects.filter(is_active=True) if s.show_faq else [],
    })


def _compare_shown(s, products):
    return s.show_compare and sum(1 for p in products if p.capabilities.all()) > 1


def _picked(data):
    """الديزاين والإضافات اللي العميل اختارهم (من الفورم أو اللينك)."""
    design = None
    did = str(data.get('design') or '')
    if did.isdigit():
        design = RobotDesign.objects.filter(pk=int(did), is_active=True).first()
    raw = data.getlist('addons') if hasattr(data, 'getlist') else []
    if len(raw) == 1 and ',' in raw[0]:
        raw = raw[0].split(',')
    keys = [a.key for a in RobotAddon.objects.filter(key__in=[k.strip() for k in raw], is_active=True)]
    return design, keys


def _product_ctx(request, p, **extra):
    s = RobotStoreSettings.load()
    ctx = {'s': s, 'p': p, 'others': _products().exclude(pk=p.pk)[:4],
           'show_compare': _compare_shown(s, _products()),
           'pay_online': s.online_payment, 'mode': request.GET.get('mode', '')}
    if p.has_builder:
        design, keys = _picked(request.POST if request.method == 'POST' else request.GET)
        designs = list(RobotDesign.objects.filter(is_active=True))
        for d in designs:   # الديزاين المتقطّع طبقات من غير صورة: كارته بصورة الروبوت كاملة
            r = rigs.rig_for(d.rig)
            d.rig_full = r['full_src'] if r else ''
        ctx.update({'addons': RobotAddon.objects.filter(is_active=True), 'designs': designs,
                    'picked_design': design or (designs[0] if designs else None), 'picked_addons': keys,
                    'demo_on': s.demo_enabled})
    ctx.update(extra)
    return ctx


def product(request, slug):
    p = get_object_or_404(_products(), slug=slug)
    return render(request, 'robot_store/product.html', _product_ctx(request, p))


def _clean_int(v, default=1, lo=1, hi=10000):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


@require_POST
def order(request, slug):
    p = get_object_or_404(RobotProduct, slug=slug, is_active=True)
    kind = request.POST.get('kind', '')
    if kind not in ('preorder', 'buy', 'quote') or (kind == 'buy' and not p.can_buy):
        raise Http404
    f = {k: (request.POST.get(k) or '').strip() for k in
         ('full_name', 'phone', 'email', 'company', 'country', 'city', 'notes')}
    qty = _clean_int(request.POST.get('quantity'), default=1)
    errors = []
    if len(f['full_name']) < 3:
        errors.append(_('اكتب اسمك.'))
    if len(''.join(c for c in f['phone'] if c.isdigit())) < 8:
        errors.append(_('اكتب رقم موبايل صحيح.'))
    if '@' not in f['email'] or '.' not in f['email'].split('@')[-1]:
        errors.append(_('اكتب إيميل صحيح — هنبعتلك عليه تأكيد الطلب.'))
    if kind == 'quote' and len(f['company']) < 2:
        errors.append(_('اكتب اسم الشركة.'))
    if errors:
        return render(request, 'robot_store/product.html',
                      _product_ctx(request, p, mode=kind, errors=errors, form=f, qty=qty), status=400)
    s = RobotStoreSettings.load()
    design, keys = _picked(request.POST) if p.has_builder else (None, [])
    q = quote(p, kind, qty, design, keys, settings=s)
    with transaction.atomic():
        o = RobotOrder.objects.create(
            product=p, kind=kind, quantity=qty, design=design, addons=','.join(keys),
            hardware_egp=q['hardware'], monthly_egp=q['monthly'],
            amount_egp=q['pay_now'] if s.online_payment else 0,
            full_name=f['full_name'][:120], phone=f['phone'][:30], email=f['email'][:254],
            company=f['company'][:150], country=f['country'][:60], city=f['city'][:80], notes=f['notes'][:2000],
        )
        notify_new_order(o)
    if o.amount_egp > 0:
        try:
            return redirect(start_payment(o))
        except RuntimeError:
            # بوابة الدفع مش شغالة ⇒ الطلب متسجّل وبنتواصل يدوي
            o.status = 'new'
            o.save(update_fields=['status'])
    confirm_to_customer(o)
    return redirect(f'/robots/order/{o.code}/')


def order_done(request, code):
    from .templatetags.robot_store_tags import tr
    o = get_object_or_404(RobotOrder.objects.select_related('product', 'design'), code=code)
    keys = [k for k in o.addons.split(',') if k]
    names = [tr(a, 'name') for a in RobotAddon.objects.filter(key__in=keys)]
    return render(request, 'robot_store/thanks.html', {
        's': RobotStoreSettings.load(), 'o': o, 'addon_names': names,
        'failed': request.GET.get('payment') == 'failed'})
