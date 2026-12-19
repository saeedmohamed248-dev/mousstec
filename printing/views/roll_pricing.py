"""📏 حاسبة المتر (DTF والرول): المطبعة تدخل مقاسات شغل العميل ⇒ الأمتار، سعر المتر والقطعة، وعرض سعر للواتساب.

* التكلفة وربح المطبعة بيظهروا للي عنده صلاحية يشوف إعدادات تكلفة المتر بس.
* عرض السعر للعميل مافيهوش أي بند تكلفة.
* مفيش سعر بيطلع من غير مدخلات المطبعة نفسها (printing/roll_pricing.py).
"""
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponseForbidden
from django.shortcuts import render
from django.utils.translation import gettext as _

from erp_core.decorators import tenant_or_404

from .quick import _ctx

__all__ = ['meter_calculator']

MAX_ROWS = 8


def _designs_from(post, parse):
    from printing.roll_pricing import Design
    designs, rows = [], []
    for i in range(MAX_ROWS):
        w, h, n, label = (post.get(f'd{i}_w', ''), post.get(f'd{i}_h', ''), post.get(f'd{i}_n', ''),
                          post.get(f'd{i}_label', '').strip()[:40])
        if not (w or h):
            continue
        rows.append({'w': w, 'h': h, 'n': n, 'label': label})
        name = label or _("تصميم %(i)s") % {'i': len(rows)}
        wv = parse(w, label=_("عرض «%(n)s»") % {'n': name}, allow_blank=False, positive=True)
        hv = parse(h, label=_("ارتفاع «%(n)s»") % {'n': name}, allow_blank=False, positive=True)
        nv = parse(n or '1', label=_("عدد «%(n)s» في القطعة") % {'n': name}, allow_blank=False, positive=True)
        if nv != int(nv):
            raise ValidationError(_("عدد «%(n)s» في القطعة لازم يبقى رقم صحيح.") % {'n': name})
        designs.append(Design(wv, hv, int(nv), label))
    return designs, rows


@login_required
@tenant_or_404
def meter_calculator(request):
    from printing.models import RollCostProfile
    from printing.roll_pricing import parse_decimal, quote_job, whatsapp_quote

    if not request.user.has_perm('printing.view_rollcostprofile'):
        return HttpResponseForbidden(_("لا تملك صلاحية تسعير المتر."))
    can_edit = request.user.has_perm('printing.change_rollcostprofile')
    profiles = list(RollCostProfile.objects.filter(is_active=True).select_related('machine'))
    data = request.POST if request.method == 'POST' else request.GET
    profile = next((p for p in profiles if str(p.pk) == str(data.get('profile', ''))), profiles[0] if profiles else None)

    form = {'mode': data.get('mode') or 'pieces', 'designs': [{} for _i in range(3)]}
    errors, q, wa_text = [], None, ''
    if request.method == 'POST' and profile:
        P = request.POST
        form.update({k: P.get(k, '') for k in ('mode', 'meters', 'pieces', 'price_per_m', 'customer', 'lead_time')})
        form['pressing'] = bool(P.get('pressing'))
        form['confirm_below'] = bool(P.get('confirm_below'))
        try:
            designs, rows = _designs_from(P, parse_decimal)
            form['designs'] = rows + [{} for _i in range(max(0, 3 - len(rows)))]
            price = parse_decimal(form['price_per_m'], label=_("سعر المتر للشغلانة دي"))
            if form['mode'] == 'meters':
                q = quote_job(profile, meters=parse_decimal(form['meters'], label=_("عدد الأمتار"),
                                                            allow_blank=False, positive=True),
                              price_per_m=price)
            else:
                pieces = parse_decimal(form['pieces'], label=_("عدد القطع"), allow_blank=False, positive=True)
                if pieces != int(pieces):
                    raise ValidationError(_("عدد القطع لازم يبقى رقم صحيح."))
                if not designs:
                    raise ValidationError(_("اكتب مقاس تصميم واحد على الأقل (العرض × الارتفاع بالسنتيمتر)."))
                q = quote_job(profile, designs=designs, pieces=int(pieces), pressing=form['pressing'],
                              price_per_m=price)
        except ValidationError as exc:
            errors = exc.messages
            q = None
        if q and q.complete and (not q.below_cost or form['confirm_below']):
            wa_text = whatsapp_quote(profile, q, customer_name=form.get('customer', ''),
                                     lead_time=form.get('lead_time', ''),
                                     currency=getattr(request, 'tenant_currency_symbol', None) or 'ج.م')

    from printing.roll_pricing import meter_cost, margin_percent
    cost = meter_cost(profile) if profile else None
    return render(request, 'printing/meter_calculator.html', _ctx(
        request, title=_("📏 حاسبة المتر"), profiles=profiles, profile=profile, cost=cost,
        margin=margin_percent(cost.per_meter, profile.sell_price_per_m) if cost and cost.complete else None,
        can_edit=can_edit, form=form, errors=errors, q=q, wa_text=wa_text,
        wa_link=('https://wa.me/?text=' + quote(wa_text)) if wa_text else ''))
