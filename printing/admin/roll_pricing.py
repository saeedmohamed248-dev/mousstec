"""📏 لوحة المطابع — إعدادات تكلفة المتر (DTF والرول). الحسبة: printing/roll_pricing.py"""
from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, gettext_lazy as _

from ..models import RollCostProfile, RollPriceTier, RollQuote
from ._common import PrintSecureAdmin


class RollCostProfileForm(forms.ModelForm):
    class Meta:
        model = RollCostProfile
        fields = '__all__'

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        from printing.roll_pricing import check_sell_price
        obj = self.instance
        for k, v in data.items():
            setattr(obj, k, v)
        try:
            check_sell_price(obj)
        except ValidationError as exc:
            for f, msgs in exc.message_dict.items():
                for m in msgs:
                    self.add_error(f, m)
        return data


class RollPriceTierFormSet(forms.BaseInlineFormSet):
    """الشرايح: مش تحت «أقل سعر للمتر»، ومش تحت التكلفة من غير تأكيد صريح (نفس قاعدة سعر البيع)."""

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        from printing.roll_pricing import check_tier_prices
        tiers = [(f.cleaned_data['min_meters'], f.cleaned_data['price_per_m']) for f in self.forms
                 if f.cleaned_data and not f.cleaned_data.get('DELETE')
                 and f.cleaned_data.get('min_meters') is not None and f.cleaned_data.get('price_per_m') is not None]
        mins = [m for m, _p in tiers]
        if len(mins) != len(set(mins)):
            raise ValidationError(gettext("فيه شريحتين بنفس عدد الأمتار."))
        errors = check_tier_prices(self.instance, tiers)
        if errors:
            raise ValidationError(errors)


class RollPriceTierInline(admin.TabularInline):
    model = RollPriceTier
    formset = RollPriceTierFormSet
    extra = 3
    fields = ('min_meters', 'price_per_m')


@admin.register(RollCostProfile)
class RollCostProfileAdmin(PrintSecureAdmin):
    form = RollCostProfileForm
    inlines = [RollPriceTierInline]
    list_display = ('name', 'process', 'roll_width_cm', 'cost_display', 'sell_price_per_m', 'margin_display', 'is_active')
    list_filter = ('process', 'is_active')
    search_fields = ('name',)
    readonly_fields = ('breakdown',)
    fieldsets = (
        (None, {'fields': ('name', 'process', 'machine', 'is_active')}),
        (_("📐 الرول والرص"), {'fields': ('roll_width_cm', 'side_margin_cm', 'gap_cm', 'min_billable_m')}),
        (_("🎞️ الخامات (تكلفة مباشرة)"), {'fields': ('film_roll_price', 'film_roll_length_m',
                                                    'ink_cmyk_price_per_liter', 'ink_cmyk_ml_per_m',
                                                    'ink_white_price_per_liter', 'ink_white_ml_per_m',
                                                    'white_percent_default',
                                                    'powder_price_per_kg', 'powder_g_per_m')}),
        (_("♻️ الهالك"), {'fields': ('film_waste_m_per_run', 'run_length_m', 'ink_purge_ml_per_day',
                                    'work_days_per_month', 'reprint_percent')}),
        (_("🏭 التكلفة الثابتة في الشهر"), {'fields': ('monthly_meters', 'monthly_rent', 'monthly_electricity',
                                                     'monthly_labor')}),
        (_("🖨️ الماكينة والهيد (إهلاك)"), {'fields': ('machine_price', 'machine_life_years', 'machine_life_m',
                                                     'head_price', 'head_life_m', 'head_life_months')}),
        (_("🔥 الكبس والقص والتصميم"), {'fields': ('press_cost_per_press', 'press_price_per_press', 'design_fee_per_job'),
                              'description': _("الكبسات = عدد القطع × أماكن الطباعة على القطعة (صدر وضهر = كبستين).")}),
        (_("💲 سعر بيعك"), {'fields': ('sell_price_per_m', 'floor_price_per_m', 'below_cost_confirmed')}),
        (_("🧮 تكلفة المتر بالتفصيل"), {'fields': ('breakdown',)}),
        (None, {'fields': ('notes',)}),
    )

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['title'] = gettext("📏 تسعير المتر (DTF والرول)")
        return super().changelist_view(request, extra_context)

    def response_change(self, request, obj):
        resp = super().response_change(request, obj)
        if '_continue' not in request.POST and '_addanother' not in request.POST:
            from django.shortcuts import redirect
            return redirect(f"{reverse('printing:meter_calculator')}?profile={obj.pk}")
        return resp

    def response_add(self, request, obj, post_url_continue=None):
        resp = super().response_add(request, obj, post_url_continue)
        if '_continue' not in request.POST and '_addanother' not in request.POST:
            from django.shortcuts import redirect
            return redirect(f"{reverse('printing:meter_calculator')}?profile={obj.pk}")
        return resp

    def _cost(self, obj):
        from printing.roll_pricing import meter_cost
        return meter_cost(obj)

    def cost_display(self, obj):
        c = self._cost(obj)
        if c.per_meter is None:
            return format_html('<span style="color:#b45309;">{}</span>', gettext("مش متسجل"))
        if not c.complete:
            return format_html('{} <span style="color:#b45309;">({})</span>', f"{c.per_meter:,.2f}",
                               gettext("ناقص %(n)s بند") % {'n': len(c.missing_lines)})
        return f"{c.per_meter:,.2f}"
    cost_display.short_description = _("تكلفة المتر")

    def margin_display(self, obj):
        from printing.roll_pricing import margin_percent
        c = self._cost(obj)
        m = margin_percent(c.per_meter, obj.sell_price_per_m)
        if m is None:
            return '—'
        color = '#dc2626' if m < 0 else '#047857'
        return format_html('<b style="color:{};" dir="ltr">{}%</b>', color, m)
    margin_display.short_description = _("ربحك من سعر البيع")

    def breakdown(self, obj):
        if not obj:
            return gettext("احفظ الأول.")
        c = self._cost(obj)

        def rows(lines):
            return format_html_join('', '<tr><td>{}</td><td dir="ltr" style="color:#64748b;">{}</td><td dir="ltr">{}</td></tr>', (
                (ln.label, ln.formula,
                 format_html('<b>{}</b>', f"{ln.display:,.2f}") if ln.value is not None
                 else format_html('<span style="color:#b45309;">{}</span>', gettext("مش متسجل")))
                for ln in lines))

        def money(v):
            return format_html('<b>{}</b>', f"{v:,.2f}") if v is not None else '—'
        warn = (format_html('<p style="color:#b45309;font-weight:700;">⚠️ {} {}</p>',
                            gettext("التكلفة ناقصة — مش داخل فيها:"), '، '.join(c.missing_lines))
                if c.missing_lines else '')
        return format_html(
            '{}<table class="table table-sm" style="max-width:600px;">'
            '<tr><th colspan="3">{}</th></tr>{}<tr><th>{}</th><th></th><th dir="ltr">{}</th></tr>'
            '<tr><th colspan="3">{}</th></tr>{}<tr><th>{}</th><th></th><th dir="ltr">{}</th></tr>'
            '<tr><th>{}</th><th></th><th dir="ltr">{}</th></tr></table>',
            warn, gettext('التكلفة المباشرة للمتر'), rows(c.direct_lines), gettext('المباشرة'), money(c.direct),
            gettext('نصيب المتر من التكلفة الثابتة'), rows(c.fixed_lines), gettext('الثابتة'), money(c.fixed),
            gettext('تكلفة المتر'), money(c.per_meter))
    breakdown.short_description = _("التفصيل")


@admin.register(RollQuote)
class RollQuoteAdmin(PrintSecureAdmin):
    """سجل عروض أسعار المتر (بتتعمل من الحاسبة) — للمراجعة وإعادة الطلب."""
    list_display = ('created_at', 'customer_label', 'profile', 'meters', 'pieces', 'price_per_m', 'price_total',
                    'reorder_link')
    list_filter = ('profile',)
    search_fields = ('customer_name', 'customer__name', 'customer__phone', 'notes')
    date_hierarchy = 'created_at'
    readonly_fields = [f.name for f in RollQuote._meta.fields]

    def has_add_permission(self, request):
        return False

    def customer_label(self, obj):
        return obj.customer.name if obj.customer_id else (obj.customer_name or '—')
    customer_label.short_description = _("العميل")

    def reorder_link(self, obj):
        return format_html('<a href="{}?from={}">🔁 {}</a>', reverse('printing:meter_calculator'), obj.pk,
                           gettext("نفس الشغل تاني"))
    reorder_link.short_description = _("إعادة الطلب")
