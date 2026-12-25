"""🏷️ وضع Mouss Tec لتسعير المتر: المنصة بتسعّر لعميل من سعر مطبعة على السيستم.

التلات أرقام جنب بعض: تكلفة المطبعة | سعر المطبعة | سعر العميل = سعر المطبعة × نسبة المنصة
(قاعدة المالك ١.٢، مقرّبة لأقرب جنيه — printing.roll_pricing.platform_customer_price).

⚠️ ده للفريق بس (وصلة Claude + مساحة الفريق لصاحب المنصة). مابيظهرش في أي شاشة من شاشات المطبعة،
ومفيش أي حاجة هنا بتكتب في بيانات المطبعة: قراءة إعداداتها وحسبة بس.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

MAX_DESIGNS = 8


class PricingError(Exception):
    """غلط مفهوم (مطبعة مش موجودة، مدخلات غلط…) — بيرجع كرسالة."""


def printing_tenants():
    from .tools import _tenants
    return _tenants().filter(industry='printing').order_by('name')


def _tenant(tenant_id):
    t = printing_tenants().filter(pk=tenant_id).first()
    if t is None:
        raise PricingError(f'مفيش مطبعة رقمها {tenant_id} على السيستم.')
    return t


def list_lines(tenant_id) -> dict:
    """خطوط إنتاج المطبعة (إعدادات تكلفة المتر) ومدى اكتمال كل واحد."""
    from django_tenants.utils import tenant_context
    from printing.roll_pricing import meter_cost, suspicious_lines
    t = _tenant(tenant_id)
    with tenant_context(t):
        from printing.models import RollCostProfile
        rows = []
        for p in RollCostProfile.objects.filter(is_active=True).prefetch_related('tiers').order_by('name'):
            c = meter_cost(p)
            rows.append({
                'profile_id': p.pk, 'name': p.name, 'process': p.process, 'roll_width_cm': p.roll_width_cm,
                'cost_per_meter': _r(c.per_meter), 'cost_complete': c.complete, 'missing': c.missing_lines,
                'shop_price_per_meter': p.sell_price_per_m,
                # البنود بالتفصيل عشان نعرف أنهي خانة طالعة غلط (رقم البند ومعادلته، أو سبب إنه مش محسوب)
                'cost_lines': [{'item': ln.label, 'per_meter': _r(ln.value), 'formula': ln.formula,
                                'not_counted_because': ln.reason or None} for ln in c.lines],
                'suspicious': [f'{ln.label}: {_r(ln.value)} للمتر ({ln.formula}) أكبر من سعر بيع المتر لوحده'
                               for ln in suspicious_lines(p, c)],
                'tiers': [{'from_meters': x.min_meters, 'price_per_meter': x.price_per_m} for x in p.tiers.all()],
            })
    return {'customer_id': t.pk, 'shop': t.name, 'lines': rows}


def _r(v):
    return None if v is None else Decimal(v).quantize(Decimal('0.01'))


def _designs(raw):
    from printing.roll_pricing import Design, parse_decimal
    out = []
    for i, d in enumerate((raw or [])[:MAX_DESIGNS], start=1):
        label = str(d.get('label') or '')[:40]
        name = label or f'تصميم {i}'
        try:
            w = parse_decimal(d.get('width_cm'), label=f'عرض {name}', allow_blank=False, positive=True)
            h = parse_decimal(d.get('height_cm'), label=f'ارتفاع {name}', allow_blank=False, positive=True)
            n = parse_decimal(d.get('per_piece') or 1, label=f'عدد {name} في القطعة', allow_blank=False, positive=True)
        except ValidationError as exc:
            raise PricingError(' '.join(exc.messages))
        if n != int(n):
            raise PricingError(f'عدد {name} في القطعة لازم يبقى رقم صحيح.')
        out.append(Design(w, h, int(n), label))
    return out


def quote(tenant_id, profile_id, *, meters=None, designs=None, pieces=None, pressing=False, white_percent=None):
    """تسعير Mouss Tec لشغلانة على خط إنتاج مطبعة: التكلفة | سعر المطبعة | سعر العميل."""
    from django_tenants.utils import tenant_context
    from printing.roll_pricing import platform_customer_price, platform_markup, quote_job
    t = _tenant(tenant_id)
    job = {'white_percent': Decimal(str(white_percent)) if white_percent not in (None, '') else None}
    if designs:
        job.update(designs=_designs(designs), pieces=int(pieces or 0), pressing=bool(pressing))
    elif meters not in (None, ''):
        job['meters'] = Decimal(str(meters))
    else:
        raise PricingError('اكتب الأمتار، أو مقاسات التصميمات وعدد القطع.')
    with tenant_context(t):
        from printing.models import RollCostProfile
        p = RollCostProfile.objects.filter(pk=profile_id, is_active=True).prefetch_related('tiers').first()
        if p is None:
            raise PricingError(f'مفيش خط إنتاج رقمه {profile_id} عند «{t.name}».')
        try:
            q = quote_job(p, **job)
        except ValidationError as exc:
            raise PricingError(' '.join(exc.messages))
        process = p.get_process_display()
        width = p.roll_width_cm
    out = {
        'shop': t.name, 'line': p.name, 'process': process, 'roll_width_cm': width,
        'meters': q.meters, 'billable_meters': q.billable_m, 'pieces': q.pieces,
        'pieces_per_meter': q.pieces_per_meter, 'presses': q.presses,
        'cost': {'per_meter': _r(q.cost.per_meter), 'direct_per_meter': _r(q.cost.direct),
                 'fixed_share_per_meter': _r(q.cost.fixed), 'total': q.cost_total,
                 'complete': q.cost_complete, 'missing': q.cost.missing_lines},
        'shop_price': {'per_meter': q.price_per_m, 'source': q.price_source, 'total': q.price_total,
                       'per_piece': q.price_per_piece, 'pressing_excluded': q.press_excluded},
        'run_waste': {'cm': q.run_waste_cm, 'percent': q.run_waste_percent,
                      'meters_before_waste': q.base_meters, 'not_set': q.run_waste_missing},
        'loss_floor_per_meter': _r(q.cost.direct), 'below_loss_floor': q.below_direct,
        'fixed_spread_over': {'basis': q.cost.basis, 'meters_per_month': q.cost.basis_meters},
        'blocking': q.blocking, 'below_cost': q.below_cost,
        'markup': platform_markup(),
    }
    if q.complete:
        out['customer_price'] = {
            'per_meter': platform_customer_price(q.price_per_m),
            'total': platform_customer_price(q.price_total),
            'per_piece': platform_customer_price(q.price_per_piece) if q.price_per_piece is not None else None,
        }
    else:
        out['customer_price'] = None
    return out


def customer_text(r) -> str:
    """رسالة للعميل بسعر Mouss Tec بس — مافيهاش تكلفة المطبعة ولا سعرها ولا اسمها."""
    cp = r.get('customer_price')
    if not cp:
        return ''
    lines = [f"عرض سعر — {r['process']}", '']
    if r.get('pieces'):
        lines.append(f"• عدد القطع: {r['pieces']}")
    lines.append(f"• الطول: {r['billable_meters']} متر")
    lines.append(f"• سعر المتر: {cp['per_meter']} ج.م")
    if r.get('presses') and not r['shop_price']['pressing_excluded']:
        lines.append('• شامل الكبس والقص')
    if cp.get('per_piece') is not None:
        lines.append(f"• سعر القطعة: {cp['per_piece']} ج.م")
    lines += ['', f"الإجمالي: {cp['total']} ج.م"]
    return '\n'.join(lines)
