"""🤖 صفحات متجر الروبوتات."""
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from .models import RobotOrder, RobotProduct
from .services import amount_for, confirm_to_customer, notify_new_order, start_payment


def index(request):
    products = list(RobotProduct.objects.filter(is_active=True).prefetch_related('images'))
    featured = next((p for p in products if p.is_featured), products[0] if products else None)
    cat = request.GET.get('cat', '')
    grid = [p for p in products if not cat or p.category == cat]
    cats = [(k, v) for k, v in RobotProduct.CATEGORY_CHOICES if any(p.category == k for p in products)]
    return render(request, 'robot_store/index.html', {
        'featured': featured, 'products': grid, 'cats': cats, 'cat': cat,
    })


def product(request, slug):
    p = get_object_or_404(RobotProduct.objects.prefetch_related('images'), slug=slug, is_active=True)
    others = RobotProduct.objects.filter(is_active=True).exclude(pk=p.pk)[:3]
    return render(request, 'robot_store/product.html', {
        'p': p, 'others': others, 'mode': request.GET.get('mode', ''),
    })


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
        return render(request, 'robot_store/product.html', {
            'p': p, 'others': RobotProduct.objects.filter(is_active=True).exclude(pk=p.pk)[:3],
            'mode': kind, 'errors': errors, 'form': f, 'qty': qty,
        }, status=400)
    with transaction.atomic():
        o = RobotOrder.objects.create(
            product=p, kind=kind, quantity=qty, amount_egp=amount_for(p, kind, qty),
            **{k: v[:RobotOrder._meta.get_field(k).max_length or 2000] if k != 'notes' else v[:2000]
               for k, v in f.items()},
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
    o = get_object_or_404(RobotOrder.objects.select_related('product'), code=code)
    return render(request, 'robot_store/thanks.html', {'o': o, 'failed': request.GET.get('payment') == 'failed'})
