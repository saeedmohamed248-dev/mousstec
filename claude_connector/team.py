"""🎯 مساحة فريق موس تك — الأهداف الشهرية بتقدّم لايف من البيانات الحقيقية.

* مشتركين جداد دفعوا: شركات أول فاتورة اشتراك مدفوعة ليها اتدفعت الشهر ده.
* أوردرات اتنفّذت: طلبات أسعار الكتالوج اللي حالتها «اتنفّذ» + أوردرات سوق الطباعة اللي اتدفعت
  أو اتسلّمت أو اكتملت — اللي اتعملت الشهر ده.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, time

from django.db.models import Min
from django.utils import timezone

from .models import TEAM_SECTION_GROUPS, TeamGoal

DEFAULT_TARGETS = {'new_paid_subscribers': 10, 'orders': 100}   # أهداف صاحب المنصة (ديسمبر ٢٠٢٦)
MARKET_DONE = ('paid', 'delivered', 'completed')


def month_start(d: date | None = None) -> date:
    d = d or timezone.localdate()
    return d.replace(day=1)


def _bounds(start: date):
    last = calendar.monthrange(start.year, start.month)[1]
    tz = timezone.get_current_timezone()
    lo = timezone.make_aware(datetime.combine(start, time.min), tz)
    hi = timezone.make_aware(datetime.combine(start.replace(day=last), time.max), tz)
    return lo, hi, last


def new_paid_subscribers(start: date) -> list[dict]:
    from clients.models import PlatformInvoice
    lo, hi, _ = _bounds(start)
    firsts = (PlatformInvoice.objects.filter(status='paid', paid_at__isnull=False)
              .values('tenant_id', 'tenant__name').annotate(first_paid=Min('paid_at'))
              .filter(first_paid__gte=lo, first_paid__lte=hi).order_by('first_paid'))
    return [{'customer_id': r['tenant_id'], 'name': r['tenant__name'], 'first_paid_at': r['first_paid']}
            for r in firsts]


def orders_done(start: date) -> dict:
    from clients.models import CatalogQuoteRequest
    lo, hi, _ = _bounds(start)
    catalog = CatalogQuoteRequest.objects.filter(status='done', created_at__gte=lo, created_at__lte=hi).count()
    try:
        from print_market.models import MarketOrder
        market = MarketOrder.objects.filter(status__in=MARKET_DONE, created_at__gte=lo, created_at__lte=hi).count()
    except Exception:
        market = 0
    pipeline = CatalogQuoteRequest.objects.filter(created_at__gte=lo, created_at__lte=hi).exclude(
        status__in=('done', 'cancelled')).count()
    return {'total': catalog + market, 'catalog_quote_requests': catalog, 'print_market_orders': market,
            'still_open_requests_this_month': pipeline}


def goals(start: date | None = None) -> dict:
    start = month_start(start)
    lo, hi, last = _bounds(start)
    today = timezone.localdate()
    days_left = max((start.replace(day=last) - today).days + 1, 0) if today <= start.replace(day=last) else 0
    targets = dict(DEFAULT_TARGETS)
    targets.update({g.metric: g.target for g in TeamGoal.objects.filter(month=start)})
    subs = new_paid_subscribers(start)
    orders = orders_done(start)
    labels = dict(TeamGoal.METRIC_CHOICES)
    rows = []
    for metric, value, detail in (('new_paid_subscribers', len(subs), {'customers': subs}),
                                  ('orders', orders['total'], orders)):
        target = targets.get(metric) or 0
        remaining = max(target - value, 0)
        rows.append({'metric': metric, 'label': str(labels[metric]), 'value': value, 'target': target,
                     'percent': min(round(value * 100 / target), 100) if target else 0,
                     'remaining': remaining,
                     'per_day_needed': round(remaining / days_left, 1) if days_left and remaining else 0,
                     'detail': detail})
    return {'month': start.strftime('%Y-%m'), 'days_left': days_left, 'goals': rows}


def set_target(metric: str, target: int, start: date | None = None) -> TeamGoal:
    if metric not in dict(TeamGoal.METRIC_CHOICES):
        raise ValueError(metric)
    g, _ = TeamGoal.objects.update_or_create(month=month_start(start), metric=metric,
                                             defaults={'target': max(0, min(int(target), 100000))})
    return g


def sections_for(user) -> list[str]:
    """الأقسام اللي الحساب يشوفها: السوبر أدمن كل حاجة، وغيره حسب مجموعاته."""
    if user.is_superuser:
        # 👥 «أعضاء الفريق» و🏷️ «تسعير موس تك» لصاحب المنصة بس — مالهمش مجموعة
        return ['inbox', *TEAM_SECTION_GROUPS, 'pricing', 'members']
    names = set(user.groups.values_list('name', flat=True))
    return ['inbox', *[s for s, g in TEAM_SECTION_GROUPS.items() if g in names]]
