"""📦 شغل المتر بعد البيع: الخصم من المخزون، عداد الماكينة، وتنبيهات الهيد والصيانة.

لحظة ما مهمة الطباعة اللي جاية من حاسبة المتر تعدّي مرحلة «طباعة» (تشطيب أو خلصت)، بيتخصم مرة واحدة:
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

PRINTED_STAGES = ('finishing', 'done')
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
                 .filter(print_job=job).first())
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
