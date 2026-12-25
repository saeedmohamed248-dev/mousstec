"""📦 شغل المتر بعد البيع: الخصم من المخزون، عداد الماكينة، وتنبيهات الهيد والصيانة.

لحظة ما مهمة الطباعة اللي جاية من حاسبة المتر تدخل مرحلة «طباعة» (أو أي مرحلة بعدها)، بيتخصم مرة واحدة:
فيلم بالمتر (الأمتار + هالك التشغيلة)، وحبر ملون وأبيض بالمل، وبودر بالجرام — من الأصناف اللي المطبعة
ربطتها بخط الإنتاج. الخصم بيعدّي على PrintJobMaterial، فالتكلفة الحقيقية للمهمة بتتحدّث كمان.
الصنف اللي رصيده مش كفاية أو مش مربوط بيتسجّل في «ماتخصمش» ومابيوقفش الشغل.
"""
import logging
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)

PRINTED_STAGES = ('printing', 'finishing', 'done')
CENT = Decimal('0.01')


def _q(v):
    return None if v is None else Decimal(v).quantize(CENT)


def planned_usage(quote):
    """الكميات المتوقعة للشغلانة من إعدادات الخط: (أمتار على الماكينة، {خانة: كمية})."""
    p = quote.profile
    meters = Decimal(quote.meters)
    run = meters
    if p.film_waste_m_per_run is not None and p.run_length_m:
        run += meters / Decimal(p.run_length_m) * Decimal(p.film_waste_m_per_run)
    usage = {'film_m': run}
    if p.ink_cmyk_ml_per_m is not None:
        usage['ink_cmyk_ml'] = meters * Decimal(p.ink_cmyk_ml_per_m)
    if p.uses_white() and p.ink_white_ml_per_m is not None:
        pct = quote.white_percent if quote.white_percent is not None else p.white_percent_default
        if pct is not None:
            usage['ink_white_ml'] = meters * Decimal(p.ink_white_ml_per_m) * Decimal(pct) / 100
    if p.uses_powder() and p.powder_g_per_m is not None:
        usage['powder_g'] = meters * Decimal(p.powder_g_per_m)
    return _q(run), {k: _q(v) for k, v in usage.items()}


_LINKS = (('film_m', 'film_material', 'الفيلم'), ('ink_cmyk_ml', 'ink_cmyk_material', 'الحبر الملون'),
          ('ink_white_ml', 'ink_white_material', 'الحبر الأبيض'), ('powder_g', 'powder_material', 'البودر'))


def apply_consumption(job):
    """اخصم استهلاك شغلانة المتر المربوطة بالمهمة دي (مرة واحدة بس). بيرجّع RollConsumption أو None."""
    from printing.models import PrintJobMaterial, RollConsumption, RollCostProfile, RollQuote

    with transaction.atomic():
        quote = (RollQuote.objects.select_for_update(of=('self',)).select_related('profile')
                 .filter(print_job=job).first()) or _adopt_quote(job)
        if quote is None or RollConsumption.objects.filter(quote=quote).exists():
            return None
        p = quote.profile
        run, usage = planned_usage(quote)
        warnings = []
        for key, fk, label in _LINKS:
            qty = usage.get(key)
            if not qty:
                continue
            material_id = getattr(p, f'{fk}_id')
            if material_id is None:
                warnings.append(_("%(m)s: مش مربوط بصنف في المخزن") % {'m': _(label)})
                continue
            # 🛡️ حد سجّل الصنف ده على المهمة بالإيد قبل الطباعة ⇒ مانخصمش مرتين
            if PrintJobMaterial.objects.filter(job=job, material_id=material_id).exists():
                warnings.append(_("%(m)s: متسجّل على المهمة بالإيد، فماتخصمش تاني") % {'m': _(label)})
                continue
            try:
                with transaction.atomic():
                    PrintJobMaterial.objects.create(job=job, material_id=material_id, quantity=qty)
            except ValidationError as exc:
                warnings.append(f"{_(label)}: {' '.join(exc.messages)}")
        cons = RollConsumption.objects.create(quote=quote, profile=p, job=job, meters_run=run,
                                              warnings='\n'.join(warnings), **usage)
        RollCostProfile.objects.filter(pk=p.pk).update(meters_printed=models.F('meters_printed') + run)
        return cons


def _first_job_quote(job):
    """شغلانة متر اتحوّلت لأوردر من صفحة عروض الأسعار نفسها (مش من زرار الحاسبة) ⇒ مالهاش مهمة مربوطة.
    أول مهمة في الأوردر هي بند الأمتار، فنربطها بيها."""
    from printing.models import RollQuote
    first_pk = job.order.jobs.order_by('pk').values_list('pk', flat=True).first() if job.order_id else None
    if first_pk != job.pk:
        return None
    return RollQuote.objects.filter(price_quotation__converted_order_id=job.order_id,
                                    print_job__isnull=True).select_related('profile').first()


def _adopt_quote(job):
    from printing.models import RollQuote
    quote = _first_job_quote(job)
    if quote is None:
        return None
    RollQuote.objects.filter(pk=quote.pk, print_job__isnull=True).update(print_job=job)
    return (RollQuote.objects.select_for_update(of=('self',)).select_related('profile')
            .filter(pk=quote.pk, print_job=job).first())


def link_converted_order(quotation, order):
    """بعد تحويل أي عرض سعر لأوردر: لو العرض جاي من حاسبة المتر، اربط أول مهمة بالشغلانة
    وخدلها ماكينة الخط لو فاضية — عشان الخصم والعداد يشتغلوا مهما كان طريق التحويل."""
    from printing.models import RollQuote
    quote = RollQuote.objects.filter(price_quotation=quotation).select_related('profile').first()
    job = order.jobs.order_by('pk').first()
    if quote is None or job is None:
        return None
    if quote.print_job_id is None:
        RollQuote.objects.filter(pk=quote.pk).update(print_job=job)
    machine_id = quote.profile.machine_id
    if machine_id and not job.machine_id:
        type(job).objects.filter(pk=job.pk).update(machine_id=machine_id)
    # 📏 الأمتار وعرض الرول من الشغلانة نفسها (لو المهمة لسه من غيرهم)
    changed = []
    if not job.meters and quote.meters and job.unit_price == quote.price_per_m:
        job.meters, job.quantity = quote.meters, quote.pieces or 1
        changed += ['meters', 'quantity']
    if not job.roll_width_cm and quote.profile.roll_width_cm:
        job.roll_width_cm = quote.profile.roll_width_cm
        changed.append('roll_width_cm')
    if changed:
        job.refresh_from_db(fields=['machine'])
        job.save(update_fields=changed + ['total_price'])
    return job


def meter_quote_for(job):
    """شغلانة المتر بتاعة المهمة دي، لو فيه."""
    from printing.models import RollQuote
    return (RollQuote.objects.filter(print_job=job).select_related('profile').first()
            or _first_job_quote(job))


def stock_gaps(profile):
    """إيه اللي ناقص عشان الخصم يحصل (فاضية = كله مربوط)."""
    gaps = []
    if profile.film_material_id is None:
        gaps.append(_("الفيلم"))
    if profile.ink_cmyk_ml_per_m is not None and profile.ink_cmyk_material_id is None:
        gaps.append(_("الحبر الملون"))
    if profile.uses_white() and profile.ink_white_ml_per_m is not None and profile.ink_white_material_id is None:
        gaps.append(_("الحبر الأبيض"))
    if profile.uses_powder() and profile.powder_g_per_m is not None and profile.powder_material_id is None:
        gaps.append(_("البودر"))
    return gaps


def stock_report(job):
    """رسالة للي نقل المهمة: (مستوى، نص) أو None لو المهمة مش من حاسبة المتر أو لسه ماوصلتش الطباعة."""
    from printing.models import RollConsumption
    if job.stage not in PRINTED_STAGES:
        return None
    cons = RollConsumption.objects.filter(job=job).first()
    if cons is None:
        if meter_quote_for(job) is None:
            return None
        return ('error', _("المخزون ماتخصمش من شغلانة المتر دي — حصلت مشكلة. بلّغ الدعم."))
    done = []
    for key, fk, label in _LINKS:
        qty = getattr(cons, key)
        if qty and getattr(cons.profile, f'{fk}_id') and not any(w.startswith(_(label)) for w in cons.warnings.splitlines()):
            done.append(f"{_(label)} {qty.normalize():f}")
    if cons.warnings:
        head = (_("اتخصم من المخزون: %(d)s.") % {'d': '، '.join(done)}) + ' ' if done else ''
        return ('warning', head + _("ماتخصمش: %(w)s") % {'w': '؛ '.join(cons.warnings.splitlines())}
                + ' ' + _("اربط الأصناف من إعدادات خط الإنتاج (تبويب خصم المخزون) وظبط الرصيد بالإيد للشغلانة دي."))
    return ('success', _("اتخصم من المخزون: %(d)s.") % {'d': '، '.join(done)})


def flash_stock_report(request, job, old_stage):
    """لو المهمة دخلت الطباعة دلوقتي: قول للي نقلها اتخصم إيه أو إيه اللي ماتخصمش وليه."""
    if old_stage in PRINTED_STAGES:
        return
    rep = stock_report(job)
    if rep:
        from django.contrib import messages
        getattr(messages, rep[0])(request, rep[1])


def auto_deducted_material_ids(job_id):
    """الأصناف اللي حاسبة المتر خصمتها تلقائي على المهمة دي (عشان محدش يسجّلها تاني بالإيد)."""
    from printing.models import PrintJobMaterial, RollConsumption
    cons = RollConsumption.objects.filter(job_id=job_id).select_related('profile').first()
    if cons is None:
        return set()
    p = cons.profile
    linked = {p.film_material_id, p.ink_cmyk_material_id, p.ink_white_material_id, p.powder_material_id} - {None}
    return set(PrintJobMaterial.objects.filter(job_id=job_id, material_id__in=linked)
               .values_list('material_id', flat=True))


def on_job_saved(job):
    """من الـsignal: المهمة عدّت مرحلة الطباعة ⇒ اخصم. أي غلطة مش متوقعة ماتوقفش حفظ المهمة."""
    if job.stage not in PRINTED_STAGES:
        return
    try:
        apply_consumption(job)
    except Exception:  # noqa: BLE001 — الخصم مايوقفش الإنتاج
        logger.exception("roll consumption failed for job %s", job.pk)


def machine_alerts(profile, today=None):
    """تنبيهات الخط: [(level, text)] — level: warn أو bad. مبنية على أرقام المطبعة بس."""
    alerts = []
    used = Decimal(profile.meters_printed) - Decimal(profile.head_changed_at_m)
    if profile.head_life_m:
        life = Decimal(profile.head_life_m)
        if used >= life * Decimal('0.9'):
            level = 'bad' if used >= life else 'warn'
            alerts.append((level, _("🖨️ الهيد اشتغل %(u)s متر من عمره %(l)s متر — جهّز هيد جديد.")
                           % {'u': f"{used:,.0f}", 'l': f"{life:,.0f}"}))
    elif profile.head_life_months and profile.head_changed_on:
        today = today or date.today()
        months = (today.year - profile.head_changed_on.year) * 12 + today.month - profile.head_changed_on.month
        life = Decimal(profile.head_life_months)
        if months >= life * Decimal('0.9'):
            level = 'bad' if months >= life else 'warn'
            alerts.append((level, _("🖨️ الهيد بقاله %(u)s شهر من عمره %(l)s شهر — جهّز هيد جديد.")
                           % {'u': months, 'l': f"{life:g}"}))
    if profile.maintenance_every_m:
        since = Decimal(profile.meters_printed) - Decimal(profile.last_maintenance_m)
        if since >= Decimal(profile.maintenance_every_m):
            alerts.append(('warn', _("🔧 ميعاد الصيانة: %(s)s متر من آخر صيانة (كل %(e)s متر).")
                           % {'s': f"{since:,.0f}", 'e': f"{Decimal(profile.maintenance_every_m):,.0f}"}))
    return alerts


def mark_head_changed(profile, on=None):
    profile.head_changed_at_m = profile.meters_printed
    profile.head_changed_on = on or date.today()
    profile.save(update_fields=['head_changed_at_m', 'head_changed_on', 'updated_at'])


def mark_maintenance(profile):
    profile.last_maintenance_m = profile.meters_printed
    profile.save(update_fields=['last_maintenance_m', 'updated_at'])


def planned_waste_percent(profile):
    """الهالك المكتوب في الإعدادات كنسبة: هالك الفيلم في التشغيلة ÷ متوسط طول التشغيلة."""
    w, r = profile.film_waste_m_per_run, profile.run_length_m
    if w is None or not r:
        return None
    return (Decimal(w) / Decimal(r) * 100).quantize(Decimal('0.1'))


def mark_new_roll(profile, now=None):
    """🧻 كاشف الهالك الحقيقي: «ركّبت رول جديد».

    من آخر مرة اتداس فيها الزرار ده: الأمتار اللي اتفوترت للعملاء (شغل الحاسبة اللي اتطبع) قصاد طول الرول
    ⇒ الهالك الحقيقي %. أول ضغطة بتبدأ العد بس. بيرجّع (اللي اتفوتر، النسبة) أو None."""
    from django.db.models import Sum
    from django.utils import timezone

    from printing.models import RollConsumption

    now = now or timezone.now()
    result = None
    fields = ['roll_started_at', 'updated_at']
    if profile.roll_started_at:
        billed = (RollConsumption.objects.filter(profile=profile, created_at__gte=profile.roll_started_at,
                                                 created_at__lt=now)
                  .aggregate(s=Sum('quote__meters'))['s']) or Decimal('0')
        profile.last_roll_billed_m = _q(Decimal(billed))
        length = profile.film_roll_length_m
        profile.last_roll_waste_percent = (
            ((Decimal(length) - Decimal(billed)) / Decimal(length) * 100).quantize(Decimal('0.1'))
            if length and billed else None)
        fields += ['last_roll_billed_m', 'last_roll_waste_percent']
        result = (profile.last_roll_billed_m, profile.last_roll_waste_percent)
    profile.roll_started_at = now
    profile.save(update_fields=fields)
    return result
