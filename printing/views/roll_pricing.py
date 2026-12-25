"""📏 حاسبة المتر (DTF والرول): المطبعة تدخل مقاسات شغل العميل ⇒ الأمتار، سعر المتر والقطعة، وعرض سعر للواتساب.

* الصفحة للي عنده صلاحية يشوف إعدادات تكلفة المتر (التكلفة وربح المطبعة بيظهروا هنا بس).
* عرض السعر للعميل مافيهوش أي بند تكلفة.
* مفيش سعر بيطلع من غير مدخلات المطبعة نفسها (printing/roll_pricing.py).
* المرحلة ٢: شرايح الكمية، سجل أسعار العميل (وتنبيه لو السعر الجديد أقل من آخر مرة)، حفظ إعدادات
  الطباعة لإعادة الطلب، ومقارنة خطوط الإنتاج لنفس الشغلانة.
"""
from decimal import Decimal
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from erp_core.decorators import tenant_or_404

from .quick import _ctx

__all__ = ['meter_calculator', 'break_even_report']

MAX_ROWS = 8
SETTINGS_FIELDS = ('film_type', 'white_percent', 'press_temp_c', 'press_seconds', 'file_link')
# 🏭 بيانات الماكينة والورشة: بتتسجل مرة واحدة من الحاسبة نفسها، ومنها إهلاك الماكينة ومصاريف التشغيل للمتر
WORKSHOP_FIELDS = ('machine_price', 'machine_life_years', 'head_price', 'head_life_months', 'capacity_meters_month',
                   'rolls_per_month', 'monthly_rent', 'monthly_electricity', 'monthly_labor', 'monthly_other',
                   'monthly_cleaning', 'waste_cm_per_run')
# افتراضيات بتظهر مكتوبة في الخانة والمطبعة تعدّلها (تقدير سعيد ٢٥ ديسمبر) — مش أرقام مستخبية في الحسبة
WORKSHOP_DEFAULTS = {'machine_life_years': '3'}


def _save_workshop(profile, post):
    """حفظ بيانات الماكينة والورشة على خط الإنتاج. الخانة الفاضية بتتحفظ فاضية («مش متسجل»)، مش صفر."""
    from printing.roll_pricing import parse_decimal
    values = {}
    for name in WORKSHOP_FIELDS:
        field = profile._meta.get_field(name)
        v = parse_decimal(post.get(name), label=str(field.verbose_name))
        if v is not None:
            v = v.quantize(Decimal(1).scaleb(-field.decimal_places))
            try:
                field.run_validators(v)
            except ValidationError:
                raise ValidationError(_("«%(f)s» رقم كبير قوي — راجعه.") % {'f': field.verbose_name})
        values[name] = v
    for name in ('machine_life_years', 'head_life_months', 'capacity_meters_month', 'rolls_per_month'):
        if values[name] == 0:
            raise ValidationError(_("«%(f)s» لازم يبقى أكبر من صفر.")
                                  % {'f': profile._meta.get_field(name).verbose_name})
    for name, v in values.items():
        setattr(profile, name, v)
    fields = [*WORKSHOP_FIELDS, 'updated_at']
    # بنسأل عن الرولات مش الأمتار: أمتار الشهر = الرولات × طول الرول
    if profile.rolls_per_month is not None and profile.film_roll_length_m:
        profile.monthly_meters = (Decimal(profile.rolls_per_month) * Decimal(profile.film_roll_length_m)).quantize(
            Decimal('1'))
        fields.append('monthly_meters')
    profile.save(update_fields=fields)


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


def _job_settings(P, parse):
    """إعدادات الطباعة الاختيارية اللي بتتحفظ مع العرض (نوع الفيلم، الأبيض، الكبس، رابط الملف)."""
    out = {'film_type': P.get('film_type', '').strip()[:80], 'file_link': P.get('file_link', '').strip()[:500]}
    white = parse(P.get('white_percent'), label=_("نسبة الأبيض"))
    if white is not None and white > 100:
        raise ValidationError(_("نسبة الأبيض مابتزيدش عن 100%."))
    out['white_percent'] = white
    for name, label in (('press_temp_c', _("حرارة الكبس")), ('press_seconds', _("ثواني الكبس"))):
        v = parse(P.get(name), label=label)
        if v is not None and (v != int(v) or v > 999):
            raise ValidationError(_("«%(f)s» لازم يبقى رقم صحيح.") % {'f': label})
        out[name] = int(v) if v is not None else None
    if out['file_link']:
        try:
            URLValidator(schemes=['http', 'https'])(out['file_link'])
        except ValidationError:
            raise ValidationError(_("رابط الملف لازم يبدأ بـ https://"))
    return out


def _customer(name):
    from printing.models import PrintCustomer
    name = (name or '').strip()
    if not name:
        return None
    return PrintCustomer.objects.filter(name__iexact=name).order_by('pk').first()


def _prefill(saved):
    """فورم الحاسبة من عرض سعر متحفظ (إعادة الطلب)."""
    form = {'mode': saved.mode, 'pieces': saved.pieces or '', 'meters': saved.meters if saved.mode == 'meters' else '',
            'pressing': saved.pressing, 'design': False, 'customer': saved.customer.name if saved.customer_id else saved.customer_name,
            'lead_time': saved.lead_time, 'from_quote': saved}
    rows = [{'label': d.get('label', ''), 'w': d.get('w', ''), 'h': d.get('h', ''), 'n': d.get('n', 1)}
            for d in (saved.designs or [])][:MAX_ROWS]
    form['designs'] = rows + [{} for _i in range(max(0, 3 - len(rows)))]
    for f in SETTINGS_FIELDS:
        v = getattr(saved, f)
        form[f] = '' if v is None else v
    return form


@login_required
@tenant_or_404
def meter_calculator(request):
    from printing.models import PrintCustomer, RollCostProfile, RollQuote
    from printing.roll_pricing import (
        compare_lines, last_customer_quote, margin_percent, meter_cost, parse_decimal, quote_job, whatsapp_quote,
    )
    from printing.roll_stock import machine_alerts, stock_gaps

    if not request.user.has_perm('printing.view_rollcostprofile'):
        return HttpResponseForbidden(_("لا تملك صلاحية تسعير المتر."))
    can_edit = request.user.has_perm('printing.change_rollcostprofile')
    can_save = request.user.has_perm('printing.add_rollquote')
    profiles = list(RollCostProfile.objects.filter(is_active=True).select_related('machine').prefetch_related('tiers'))
    data = request.POST if request.method == 'POST' else request.GET

    form = {'mode': data.get('mode') or 'pieces', 'designs': [{} for _i in range(3)]}
    saved_from = None
    if request.method == 'GET' and data.get('from', '').isdigit():
        saved_from = RollQuote.objects.select_related('customer', 'profile').filter(pk=data['from']).first()
        if saved_from:
            form = _prefill(saved_from)
    wanted = data.get('profile') or (saved_from.profile_id if saved_from else '')
    profile = next((p for p in profiles if str(p.pk) == str(wanted)), profiles[0] if profiles else None)
    if 'design' not in form:
        # شغلانة جديدة غالباً فيها تصميم جديد؛ إعادة الطلب («نفس الشغل تاني») مافيهاش
        form['design'] = bool(profile and profile.design_fee_per_job is not None)

    errors, q, wa_text, saved, last, alternatives = [], None, '', None, None, []
    # 🔗 عرض متر متحفظ ⇒ عرض سعر رسمي / أوردر (من غير ما حد يكتب الرقم تاني)
    act = request.POST.get('act') if request.method == 'POST' else None
    workshop_errors, workshop_form = [], None
    if act == 'workshop' and profile:
        if not can_edit:
            return HttpResponseForbidden(_("لا تملك صلاحية تعديل تكلفة المتر."))
        try:
            _save_workshop(profile, request.POST)
            return redirect(f"{reverse('printing:meter_calculator')}?profile={profile.pk}&ws=1")
        except ValidationError as exc:
            workshop_errors = exc.messages
            workshop_form = {k: request.POST.get(k, '') for k in WORKSHOP_FIELDS}
    elif act == 'new_roll' and profile:
        if not can_edit:
            return HttpResponseForbidden(_("لا تملك صلاحية تعديل تكلفة المتر."))
        from printing.roll_stock import mark_new_roll
        mark_new_roll(profile)
        return redirect(f"{reverse('printing:meter_calculator')}?profile={profile.pk}&roll=1#mcWorkshop")
    elif act in ('to_quote', 'to_order') and str(request.POST.get('quote_id', '')).isdigit():
        from printing.roll_pricing import to_price_quotation, to_print_order
        from printing.views.finance import _can_see_money
        rq = RollQuote.objects.select_related('profile', 'customer').filter(pk=request.POST['quote_id']).first()
        if rq is None:
            errors = [_("عرض السعر ده مش موجود.")]
        elif act == 'to_quote' and not request.user.has_perm('printing.add_pricequotation'):
            errors = [_("لا تملك صلاحية عمل عروض أسعار.")]
        elif act == 'to_order' and not _can_see_money(request.user, 'can_create_orders'):
            errors = [_("لا تملك صلاحية إنشاء طلبات.")]
        elif act == 'to_order' and not (rq.customer_id or rq.customer_name.strip()
                                        or request.POST.get('customer', '').strip()):
            errors = [_("اكتب اسم العميل جنب زرار «حوّل لأوردر» — الأوردر لازم يتعمل باسم حد.")]
        else:
            try:
                name = request.POST.get('customer', '').strip()[:150]
                if name and not (rq.customer_id or rq.customer_name.strip()):
                    # اسم اتكتب في سطر التحويل: يتسجّل على الشغلانة (ومنها على العرض والأوردر)
                    rq.customer = _customer(name)
                    rq.customer_name = '' if rq.customer else name
                    rq.save(update_fields=['customer', 'customer_name'])
                if act == 'to_quote':
                    pq = to_price_quotation(rq, user=request.user)
                    return redirect(reverse('admin:printing_pricequotation_change', args=[pq.pk]))
                order = to_print_order(rq, user=request.user, confirm_below=bool(request.POST.get('confirm_below')))
                return redirect(reverse('admin:printing_printorder_change', args=[order.pk]))
            except ValidationError as exc:
                errors = exc.messages
        saved_from = rq
        if rq is not None:
            form = _prefill(rq)
            profile = next((p for p in profiles if p.pk == rq.profile_id), profile)
    elif request.method == 'POST' and profile:
        P = request.POST
        form.update({k: P.get(k, '') for k in ('mode', 'meters', 'pieces', 'price_per_m', 'customer', 'lead_time',
                                               'film_type', 'white_percent', 'press_temp_c', 'press_seconds',
                                               'file_link', 'notes')})
        form['pressing'] = bool(P.get('pressing'))
        form['design'] = bool(P.get('design'))
        form['confirm_below'] = bool(P.get('confirm_below'))
        job = {}
        try:
            designs, rows = _designs_from(P, parse_decimal)
            form['designs'] = rows + [{} for _i in range(max(0, 3 - len(rows)))]
            settings_ = _job_settings(P, parse_decimal)
            price = parse_decimal(form['price_per_m'], label=_("سعر المتر للشغلانة دي"))
            if form['mode'] == 'meters':
                job = {'meters': parse_decimal(form['meters'], label=_("عدد الأمتار"), allow_blank=False,
                                               positive=True)}
            else:
                pieces = parse_decimal(form['pieces'], label=_("عدد القطع"), allow_blank=False, positive=True)
                if pieces != int(pieces):
                    raise ValidationError(_("عدد القطع لازم يبقى رقم صحيح."))
                if not designs:
                    raise ValidationError(_("اكتب مقاس تصميم واحد على الأقل (العرض × الارتفاع بالسنتيمتر)."))
                job = {'designs': designs, 'pieces': int(pieces), 'pressing': form['pressing']}
            job['white_percent'] = settings_['white_percent']
            q = quote_job(profile, price_per_m=price, design=form['design'], **job)
        except ValidationError as exc:
            errors, q = exc.messages, None

        customer = _customer(form.get('customer'))
        if q and q.complete:
            last = last_customer_quote(profile, customer=customer, customer_name=form.get('customer', ''))
            if not q.below_cost or form['confirm_below']:
                wa_text = whatsapp_quote(profile, q, customer_name=form.get('customer', ''),
                                         lead_time=form.get('lead_time', ''),
                                         currency=getattr(request, 'tenant_currency_symbol', None) or 'ج.م')
            # نفس الشغلانة على باقي خطوط نفس النوع (من غير سعر خاص — كل خط بسعره وشرايحه)
            same = [p for p in profiles if p.process == profile.process and p.pk != profile.pk]
            if same and not errors:
                alternatives = compare_lines([profile] + same, **job)
                if len(alternatives) < 2:
                    alternatives = []

        if P.get('save') and q and not errors:
            if P.get('save') == 'order' and not form.get('customer', '').strip():
                errors = [_("اكتب اسم العميل فوق الأول — الأوردر لازم يتعمل باسم حد.")]
                form['customer_missing'] = True
            elif not can_save:
                errors = [_("لا تملك صلاحية حفظ عروض الأسعار.")]
            elif not q.complete:
                errors = [_("مش هيتحفظ عرض سعر من غير سعر كامل.")]
            elif q.below_cost and not form['confirm_below']:
                errors = [_("علّم «عارف إني بخسر» الأول عشان تحفظ عرض سعر أقل من التكلفة.")]
            else:
                saved = RollQuote.objects.create(
                    profile=profile, customer=customer, customer_name=form.get('customer', '').strip()[:150],
                    mode='meters' if form['mode'] == 'meters' else 'pieces',
                    designs=[{'label': r['label'], 'w': r['w'], 'h': r['h'], 'n': r['n'] or '1'} for r in rows]
                    if form['mode'] != 'meters' else [],
                    pieces=q.pieces, pressing=q.pressing, meters=q.billable_m, price_per_m=q.price_per_m,
                    price_total=q.price_total, cost_total=q.cost_total, lead_time=form.get('lead_time', '')[:60],
                    presses=q.presses if q.pressing and not q.press_excluded else None,
                    press_price_per_press=profile.press_price_per_press if q.pressing and not q.press_excluded else None,
                    below_cost=q.below_cost, design_fee=q.design_fee,
                    notes=form.get('notes', '').strip()[:300], created_by=request.user, **settings_)
                then = P.get('save')
                if then in ('quote', 'order'):
                    from printing.roll_pricing import to_price_quotation, to_print_order
                    from printing.views.finance import _can_see_money
                    try:
                        if then == 'quote' and request.user.has_perm('printing.add_pricequotation'):
                            pq = to_price_quotation(saved, user=request.user)
                            return redirect(reverse('admin:printing_pricequotation_change', args=[pq.pk]))
                        if then == 'order' and _can_see_money(request.user, 'can_create_orders'):
                            order = to_print_order(saved, user=request.user, confirm_below=form['confirm_below'])
                            return redirect(reverse('admin:printing_printorder_change', args=[order.pk]))
                    except ValidationError:
                        pass   # العرض اتحفظ؛ صفحة العرض المتحفظ بتوري الأزرار والسبب
                return redirect(f"{reverse('printing:meter_calculator')}?from={saved.pk}&saved=1")

    history = []
    cust_for_history = (saved_from.customer if saved_from and saved_from.customer_id else
                        _customer(form.get('customer')) if form.get('customer') else None)
    if profile and (cust_for_history or (saved_from and saved_from.customer_name)):
        hq = RollQuote.objects.filter(profile__in=profiles).select_related('profile')
        hq = (hq.filter(customer=cust_for_history) if cust_for_history
              else hq.filter(customer__isnull=True, customer_name__iexact=saved_from.customer_name))
        history = list(hq.order_by('-created_at')[:8])

    cost = (q.cost if q else meter_cost(profile)) if profile else None
    from printing.roll_pricing import break_even, suspicious_lines, workshop_summary
    from printing.roll_stock import planned_waste_percent
    if profile and workshop_form is None:
        workshop_form = {k: WORKSHOP_DEFAULTS.get(k, '') if getattr(profile, k) is None else getattr(profile, k)
                         for k in WORKSHOP_FIELDS}
    lower_than_last = bool(q and q.complete and last and q.price_per_m < last.price_per_m)
    return render(request, 'printing/meter_calculator.html', _ctx(
        request, title=_("📏 حاسبة المتر"), profiles=profiles, profile=profile, cost=cost,
        margin=margin_percent(cost.per_meter, profile.sell_price_per_m) if cost and cost.per_meter is not None else None,
        tiers=list(profile.tiers.all()) if profile else [],
        machine_alerts=machine_alerts(profile) if profile else [],
        stock_gaps=stock_gaps(profile) if profile else [],
        can_order=_can_order(request.user),
        can_edit=can_edit, can_save=can_save, form=form, errors=errors, q=q, wa_text=wa_text,
        wa_link=('https://wa.me/?text=' + quote(wa_text)) if wa_text else '',
        workshop=workshop_summary(profile, cost) if profile else None, workshop_form=workshop_form,
        workshop_errors=workshop_errors, workshop_saved=bool(request.GET.get('ws')),
        be=break_even(profile) if profile else None,
        planned_waste=planned_waste_percent(profile) if profile else None,
        roll_marked=bool(request.GET.get('roll')),
        suspicious=suspicious_lines(profile, cost) if profile else [],
        last=last, lower_than_last=lower_than_last, alternatives=alternatives, history=history,
        just_saved=bool(saved_from and request.GET.get('saved')),
        customers=list(PrintCustomer.objects.order_by('name').values_list('name', flat=True)[:500])))


def _can_order(user):
    from printing.views.finance import _can_see_money
    return _can_see_money(user, 'can_create_orders')


@login_required
@tenant_or_404
def break_even_report(request):
    """📊 نقطة التعادل لكل خط: كام متر في الشهر يغطّوا المصاريف الثابتة، ومكسبك على أمتارك المعتادة."""
    from printing.models import RollCostProfile
    from printing.roll_pricing import break_even, parse_decimal

    if not request.user.has_perm('printing.view_rollcostprofile'):
        return HttpResponseForbidden(_("لا تملك صلاحية تسعير المتر."))
    profiles = list(RollCostProfile.objects.filter(is_active=True).select_related('machine'))
    try_price = None
    raw = request.GET.get('price', '').strip()
    if raw:
        try:
            try_price = parse_decimal(raw, label=_("سعر المتر"), positive=True)
        except ValidationError:
            try_price = None
    rows = [(p, break_even(p, try_price)) for p in profiles]
    return render(request, 'printing/break_even.html', _ctx(
        request, title=_("📊 نقطة التعادل"), rows=rows, try_price=try_price, raw_price=raw))
