"""📏 لوحة المطابع — إعدادات تكلفة المتر (DTF والرول). الحسبة: printing/roll_pricing.py"""
from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, gettext_lazy as _

from ..models import RollConsumption, RollCostProfile, RollPriceTier, RollQuote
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
    list_display = ('name', 'process', 'roll_width_cm', 'cost_display', 'sell_price_per_m', 'margin_display',
                    'counter_display', 'is_active')
    list_filter = ('process', 'is_active')
    search_fields = ('name',)
    readonly_fields = ('breakdown', 'counter_status', 'roll_status')
    autocomplete_fields = ('film_material', 'ink_cmyk_material', 'ink_white_material', 'powder_material')
    actions = ('action_head_changed', 'action_maintenance_done', 'action_new_roll')
    fieldsets = (
        (None, {'fields': ('name', 'process', 'machine', 'is_active')}),
        (_("📐 الرول والرص"), {'fields': ('roll_width_cm', 'side_margin_cm', 'gap_cm', 'min_billable_m')}),
        (_("🎞️ الخامات (تكلفة مباشرة)"), {'fields': ('film_roll_price', 'film_roll_length_m',
                                                    'ink_cmyk_price_per_liter', 'ink_cmyk_ml_per_m',
                                                    'ink_white_price_per_liter', 'ink_white_ml_per_m',
                                                    'white_percent_default',
                                                    'powder_price_per_kg', 'powder_g_per_m')}),
        (_("♻️ الهالك"), {'fields': ('waste_cm_per_run', 'film_waste_m_per_run', 'run_length_m',
                                    'ink_purge_ml_per_day', 'work_days_per_month', 'reprint_percent')}),
        (_("🏭 الطاقة ومصاريف المكان الشهرية"), {
            'fields': ('capacity_meters_month', 'rolls_per_month', 'monthly_meters', 'monthly_rent',
                       'monthly_electricity', 'monthly_labor', 'monthly_other', 'monthly_cleaning'),
            'description': _("المصاريف الثابتة بتتقسم على الطاقة الطبيعية للماكينة، مش على شغل الشهر الفعلي.")}),
        (_("🖨️ الماكينة والهيد (إهلاك)"), {'fields': ('machine_price', 'machine_life_years', 'machine_life_m',
                                                     'head_price', 'head_life_m', 'head_life_months')}),
        (_("🔥 الكبس والقص والتصميم"), {'fields': ('press_cost_per_press', 'press_price_per_press', 'design_fee_per_job'),
                              'description': _("الكبسات = عدد القطع × أماكن الطباعة على القطعة (صدر وضهر = كبستين).")}),
        (_("💲 سعر بيعك"), {'fields': ('sell_price_per_m', 'floor_price_per_m', 'below_cost_confirmed')}),
        (_("🧮 تكلفة المتر بالتفصيل"), {'fields': ('breakdown',)}),
        (_("📦 الخصم من المخزون لما الشغل يتطبع"), {
            'fields': ('film_material', 'ink_cmyk_material', 'ink_white_material', 'powder_material'),
            'description': _("أول ما مهمة جاية من حاسبة المتر تدخل مرحلة «طباعة»، الفيلم بيتخصم بالمتر (ومعاه هالك "
                             "التشغيلة)، والحبر بالمل، والبودر بالجرام. الصنف اللي مش مربوط مابيتخصمش، "
                             "والمهمة والحاسبة بيقولوا كده.")}),
        (_("🧮 العداد والهيد والصيانة"), {'fields': ('counter_status', 'roll_status', 'head_changed_on',
                                                    'maintenance_every_m')}),
        (None, {'fields': ('notes',)}),
    )

    def _nav_message(self, request):
        from django.contrib import messages
        messages.info(request, format_html(
            '<a href="{}"><b>📏 {}</b></a> · <a href="{}"><b>📊 {}</b></a>',
            reverse('printing:meter_calculator'), gettext("حاسبة المتر"),
            reverse('printing:break_even_report'), gettext("نقطة التعادل")))

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['title'] = gettext("📏 تسعير المتر (DTF والرول)")
        if request.method == 'GET':
            self._nav_message(request)
        return super().changelist_view(request, extra_context)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        if request.method == 'GET':
            self._nav_message(request)
        return super().change_view(request, object_id, form_url, extra_context)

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


    def counter_display(self, obj):
        from printing.roll_stock import machine_alerts
        alerts = machine_alerts(obj)
        counter = format_html('<span dir="ltr">{} m</span>', f"{obj.meters_printed:,.0f}")
        if not alerts:
            return counter
        return format_html('{}<br>{}', counter, format_html_join(
            '<br>', '<b style="color:{};">{}</b>',
            (('#dc2626' if lvl == 'bad' else '#b45309', txt) for lvl, txt in alerts)))
    counter_display.short_description = _("العداد")

    def counter_status(self, obj):
        from printing.roll_stock import machine_alerts
        if not obj or not obj.pk:
            return gettext("العداد بيبدأ يتحسب أول ما شغل يتطبع.")
        rows = [(gettext("عداد الأمتار"), f"{obj.meters_printed:,.2f} m"),
                (gettext("على الهيد الحالي"), f"{obj.meters_printed - obj.head_changed_at_m:,.2f} m"),
                (gettext("من آخر صيانة"), f"{obj.meters_printed - obj.last_maintenance_m:,.2f} m")]
        alerts = machine_alerts(obj)
        return format_html('{}{}<div class="help">{}</div>', format_html_join(
            '', '<div>{}: <b dir="ltr">{}</b></div>', rows),
            format_html_join('', '<div style="color:#b45309;font-weight:700;">{}</div>', ((t,) for _l, t in alerts)),
            gettext("غيّرت الهيد أو عملت صيانة؟ علّم الخط من القايمة واختار الإجراء من «إجراء»."))
    counter_status.short_description = _("العداد")

    @admin.action(description=_("🖨️ ركّبت هيد جديد النهاردة"))
    def action_head_changed(self, request, queryset):
        from printing.roll_stock import mark_head_changed
        for p in queryset:
            mark_head_changed(p)
        self.message_user(request, gettext("اتسجّل الهيد الجديد، وعداده بدأ من الصفر."))

    @admin.action(description=_("🧻 ركّبت رول جديد (احسب الهالك الحقيقي للرول اللي خلص)"))
    def action_new_roll(self, request, queryset):
        from printing.roll_stock import mark_new_roll
        for p in queryset:
            mark_new_roll(p)
        self.message_user(request, gettext("اتسجّل الرول الجديد. الهالك الحقيقي للرول اللي خلص ظاهر في حاسبة المتر."))

    @admin.display(description=_("الهالك الحقيقي لآخر رول"))
    def roll_status(self, obj):
        if not obj or obj.last_roll_waste_percent is None:
            return gettext("لسه مفيش رول اتقفل. استخدم «ركّبت رول جديد» كل ما تغيّر الرول.")
        return gettext("اتفوتر %(b)s متر من الرول، والهالك الحقيقي %(w)s%%.") % {
            'b': obj.last_roll_billed_m, 'w': obj.last_roll_waste_percent}

    @admin.action(description=_("🔧 عملت الصيانة النهاردة"))
    def action_maintenance_done(self, request, queryset):
        from printing.roll_stock import mark_maintenance
        for p in queryset:
            mark_maintenance(p)
        self.message_user(request, gettext("اتسجّلت الصيانة."))


@admin.register(RollConsumption)
class RollConsumptionAdmin(PrintSecureAdmin):
    """اللي اتخصم من المخزون لكل شغلانة متر اتطبعت — للمراجعة بس."""
    list_display = ('created_at', 'profile', 'quote', 'meters_run', 'film_m', 'ink_cmyk_ml', 'ink_white_ml',
                    'powder_g', 'warnings')
    list_filter = ('profile',)
    date_hierarchy = 'created_at'
    readonly_fields = [f.name for f in RollConsumption._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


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
