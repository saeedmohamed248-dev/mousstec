"""🤖 صفحات متجر الروبوتات (عامة)."""
from datetime import timedelta

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import rigs
from .lang import from_link
from .models import (RobotAddon, RobotAudience, RobotCapability, RobotDesign, RobotFAQ, RobotOrder, RobotProduct,
                     RobotStoreSettings, RobotTestimonial)
from .services import confirm_to_customer, notify_new_order, quote, start_payment

# 🐛 [FIX — أمان]: فورم الطلب عام ومن غير أي حد — أي حد يقدر يبعت مئات الطلبات بإيميلات ناس
# تانية: الموقع يبعتلهم «طلبك وصل» (إزعاج باسم Mouss Tec يبوّظ سمعة الإيميل) وصاحب المنصة
# يغرق إشعارات. دلوقتي: حد لكل IP في الساعة + خانة مخفية للبوتات.
ORDERS_PER_IP_HOUR = 10
HONEYPOT = 'website'
# 🐛 [FIX]: دبل كليك على «ادفع واحجز» (أو رجوع من صفحة الدفع وإعادة الإرسال) كان بيعمل طلبين
# وإشعارين وإيميلين. نفس الطلب بنفس البيانات في الدقايق دي = نفس الطلب.
SAME_ORDER_WINDOW = timedelta(minutes=10)


def _products():
    return RobotProduct.objects.filter(is_active=True).prefetch_related('images', 'capabilities')


@from_link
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
        'demo_on': s.demo_enabled,
        # 🎯 ?for=parts ⇒ عنوان القطاع اللي جه منه الإعلان (من تبويب «عناوين حسب الإعلان»)
        'aud': RobotAudience.objects.filter(key=(request.GET.get('for') or '').lower()[:50], is_active=True).first(),
        'reviews': list(RobotTestimonial.objects.filter(is_active=True)) if s.show_reviews else [],
        'calc_cost': _calc_cost(s, featured) if s.show_calc else 0,
    })


def _calc_cost(s, featured):
    """💰 موس بيكلّف كام في الشهر في حاسبة التوفير: الرقم اللي في الإعدادات، وإلا اشتراكه + سعره ÷ الشهور."""
    if s.calc_robot_monthly:
        return int(s.calc_robot_monthly)
    if featured is None:
        return 0
    monthly = featured.monthly_egp or 0
    hardware = (featured.price_egp or 0) / max(1, s.calc_months or 1)
    return int(round(monthly + hardware))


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
    # 🐛 [FIX — فلوس]: الصفحة كانت بتكتب «عربون {deposit_egp} ج.م»، والحساب الفعلي (quote) بياخد
    # نسبة العربون من السعر لما يكون فيه سعر — العميل يشوف رقم ويدفع رقم تاني. دلوقتي الرقم
    # المعروض هو نفس اللي هيتدفع لروبوت واحد بالديزاين المختار.
    ctx['deposit_now'] = quote(p, 'preorder', 1, ctx.get('picked_design'), ctx.get('picked_addons') or (),
                               settings=s)['pay_now']
    ctx.update(extra)
    return ctx


@from_link
def product(request, slug):
    p = get_object_or_404(_products(), slug=slug)
    return render(request, 'robot_store/product.html', _product_ctx(request, p))


def _clean_int(v, default=1, lo=1, hi=10000):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _too_many(request):
    from erp_core.client_ip import client_ip

    from .demo import _hit
    ip = client_ip(request) or 'none'
    return _hit(f'robot:order:ip:{ip}:{int(timezone.now().timestamp() // 3600)}', ORDERS_PER_IP_HOUR, 3700)


@require_POST
def order(request, slug):
    p = get_object_or_404(RobotProduct, slug=slug, is_active=True)
    kind = request.POST.get('kind', '')
    if kind not in ('preorder', 'buy', 'quote') or (kind == 'buy' and not p.can_buy):
        raise Http404
    if request.POST.get(HONEYPOT):
        # بوت ملا الخانة المخفية: نرد زي العادي من غير ما نسجّل أو نبعت حاجة
        return redirect(p.get_absolute_url())
    f = {k: (request.POST.get(k) or '').strip() for k in
         ('full_name', 'phone', 'email', 'company', 'country', 'city', 'notes')}
    qty = _clean_int(request.POST.get('quantity'), default=1)
    errors = []
    if len(f['full_name']) < 3:
        errors.append(_('اكتب اسمك.'))
    if len(''.join(c for c in f['phone'] if c.isdigit())) < 8:
        errors.append(_('اكتب رقم موبايل صحيح.'))
    # الإيميل اختياري: عميل الإعلانات في مصر بيكتب رقمه بس، وإجبار الإيميل كان بيوقّف طلبات كتير.
    # لو اتكتب لازم يبقى سليم (عليه بيوصل التأكيد).
    s = RobotStoreSettings.load()
    if s.require_email and not f['email']:
        errors.append(_('اكتب إيميلك — هنبعتلك عليه تأكيد الطلب.'))
    elif f['email'] and ('@' not in f['email'] or '.' not in f['email'].split('@')[-1]):
        errors.append(_('الإيميل مكتوب غلط — صلّحه أو سيبه فاضي.'))
    if kind == 'quote' and len(f['company']) < 2:
        errors.append(_('اكتب اسم الشركة.'))
    if errors:
        return render(request, 'robot_store/product.html',
                      _product_ctx(request, p, mode=kind, errors=errors, form=f, qty=qty), status=400)
    design, keys = _picked(request.POST) if p.has_builder else (None, [])
    q = quote(p, kind, qty, design, keys, settings=s)
    amount = q['pay_now'] if s.online_payment else 0
    same = (RobotOrder.objects
            .filter(product=p, kind=kind, quantity=qty, design=design, addons=','.join(keys),
                    phone=f['phone'][:30], email=f['email'][:254], amount_egp=amount,
                    created_at__gte=timezone.now() - SAME_ORDER_WINDOW)
            .exclude(status__in=('paid', 'won', 'cancelled')).order_by('-created_at').first())
    if same is not None:
        # نفس الطلب اتبعت تاني (دبل كليك / رجوع من صفحة الدفع): نكمّله بدل ما نعمل واحد جديد
        return _pay_or_thanks(same, first_time=False)
    if _too_many(request):
        return render(request, 'robot_store/product.html',
                      _product_ctx(request, p, mode=kind, form=f, qty=qty,
                                   errors=[_('طلبات كتير من نفس الجهاز — استنى شوية أو كلّمنا واتساب.')]),
                      status=429)
    with transaction.atomic():
        o = RobotOrder.objects.create(
            product=p, kind=kind, quantity=qty, design=design, addons=','.join(keys),
            hardware_egp=q['hardware'], monthly_egp=q['monthly'], amount_egp=amount,
            full_name=f['full_name'][:120], phone=f['phone'][:30], email=f['email'][:254],
            company=f['company'][:150], country=f['country'][:60], city=f['city'][:80], notes=f['notes'][:2000],
        )
        notify_new_order(o)
        _ad_lead(request, o)
    return _pay_or_thanks(o, first_time=True)


def _ad_lead(request, o):
    """📣 طلب روبوت جديد ⇒ «Lead» لفيسبوك من السيرفر (مانعات الإعلانات و iOS مابيوقفوهوش)،
    عشان حملات الروبوت تتحسّن على ناس بتطلب فعلاً مش مجرد زيارات."""
    try:
        from clients.services import meta_capi
        meta_capi.send_contact('Lead', event_id=f'rob-{o.code}', email=o.email, phone=o.phone,
                               external_id=f'robot-order-{o.pk}', request=request,
                               source_url=request.build_absolute_uri(o.product.get_absolute_url()))
    except Exception:
        import logging
        logging.getLogger('mouss_tec_core').exception('[META_CAPI] robot Lead failed for %s', o.pk)


def _pay_or_thanks(o, *, first_time):
    """الطلب عليه دفع ⇒ صفحة Paymob؛ البوابة واقفة أو مفيش دفع ⇒ صفحة الشكر (والإيميل أول مرة بس)."""
    if o.amount_egp > 0 and o.status != 'paid' and RobotStoreSettings.load().online_payment:
        try:
            return redirect(start_payment(o))
        except RuntimeError:
            # بوابة الدفع مش شغالة ⇒ الطلب متسجّل وبنتواصل يدوي
            o.status = 'new'
            o.save(update_fields=['status'])
    if first_time:
        confirm_to_customer(o)
    return redirect(f'/robots/order/{o.code}/')


@require_POST
def order_pay(request, code):
    """💳 «ادفع تاني» من صفحة الطلب.

    🐛 [FIX — دورة ناقصة]: لما الدفع يفشل أو العميل يقفل صفحة Paymob، صفحة الطلب كانت بتقول
    «جرّب تاني» ومفيش أي زرار يجرّب بيه — الطلب يفضل «مستني الدفع» للأبد.
    """
    o = get_object_or_404(RobotOrder.objects.select_related('product'), code=code)
    if o.status not in ('new', 'awaiting_payment') or o.amount_egp <= 0:
        return redirect(f'/robots/order/{o.code}/')
    return _pay_or_thanks(o, first_time=False)


@from_link
def order_done(request, code):
    from .templatetags.robot_store_tags import tr
    o = get_object_or_404(RobotOrder.objects.select_related('product', 'design'), code=code)
    keys = [k for k in o.addons.split(',') if k]
    names = [tr(a, 'name') for a in RobotAddon.objects.filter(key__in=keys)]
    s = RobotStoreSettings.load()
    wa_text = _('أهلاً، طلبت %(robot)s من موقع Mouss Tec — رقم الطلب %(code)s') % {
        'robot': tr(o.product, 'name'), 'code': str(o.code)[:8]}
    return render(request, 'robot_store/thanks.html', {
        's': s, 'o': o, 'addon_names': names, 'wa_text': wa_text,
        'failed': request.GET.get('payment') == 'failed',
        # 📣 «Lead» في المتصفح بنفس الـ id اللي السيرفر بعته وقت الطلب ⇒ فيسبوك بيحسبه مرة واحدة
        'pixel_event': 'Lead', 'pixel_event_id': f'rob-{o.code}',
        'can_pay': (s.online_payment and o.amount_egp > 0 and o.status in ('new', 'awaiting_payment'))})
