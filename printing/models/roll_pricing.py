"""📏 المطابع — تسعير الرول بالمتر الطولي (DTF، سبليميشن، ستيكر رول، فينيل).

🆕 أول مطبعة DTF جربت Mouss Tec وقفت لأن كل حاجة عندنا بالقطعة وبالورق، ومش عارفة تحسب تكلفة المتر.
زي ShopVOX: تكلفة المتر = خامات (فيلم + حبر + بودر) + إهلاك الهيد + مصاريف الشهر ÷ أمتار الشهر،
فوقها الهدر واحتياطي إعادة الطباعة — ومنها سعر القطعة من رص التصميمات على عرض الرول.

⚠️ قاعدة المالك (١٩ ديسمبر ٢٠٢٦): «إحنا مش بنحدد أسعار حد». كل الخانات فاضية افتراضياً ومفيش أي
رقم سوق في الكود؛ المطبعة بتدخل تكلفتها وسعر بيعها بنفسها، والخانة الفاضية بتظهر «مش متسجل» ومتتحسبش
بصفر. الحسبة نفسها في printing/roll_pricing.py.
"""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from .production import MachineProfile

_POS = [MinValueValidator(Decimal('0'))]
_PCT = [MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))]


def _dec(verbose, help_text='', digits=12, places=2, validators=_POS):
    """خانة رقم اختيارية: فاضية = «مش متسجل» (مش صفر)."""
    return models.DecimalField(max_digits=digits, decimal_places=places, null=True, blank=True,
                               validators=validators, verbose_name=verbose, help_text=help_text)


class RollCostProfile(models.Model):
    """إعدادات تكلفة المتر لخط إنتاج (ماكينة + نوع رول). المطبعة ممكن يبقى عندها أكتر من واحد."""

    PROCESS_CHOICES = (
        ('dtf', _('DTF على القماش')),
        ('sublimation', _('سبليميشن')),
        ('sticker', _('ستيكر رول')),
        ('vinyl', _('فينيل')),
    )
    # البنود اللي بتدخل في التكلفة حسب نوع الشغل (السبليميشن مالوش أبيض ولا بودر)
    WHITE_PROCESSES = ('dtf',)
    POWDER_PROCESSES = ('dtf',)

    name = models.CharField(max_length=120, verbose_name=_("الاسم"),
                            help_text=_("مثال: DTF رول 60 — ماكينة 1"))
    process = models.CharField(max_length=20, choices=PROCESS_CHOICES, default='dtf', verbose_name=_("نوع الشغل"))
    machine = models.ForeignKey(MachineProfile, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='roll_cost_profiles', verbose_name=_("الماكينة"))

    # 📐 الرول
    roll_width_cm = _dec(_("عرض الرول (سم)"), _("مثال: 30 أو 60 للـDTF، و60/110/160 للسبليميشن."), 7, 2)
    side_margin_cm = _dec(_("الهامش من كل ناحية (سم)"),
                          _("الجزء اللي الماكينة مابتطبعش عليه من كل جنب. العرض الصافي = العرض − الهامش × 2."), 6, 2)
    gap_cm = _dec(_("المسافة بين التصميمات (سم)"), _("الفراغ اللي بتسيبه بين كل تصميم والتاني عشان القص."), 6, 2)
    min_billable_m = _dec(_("أقل طول بيتحاسب (متر)"), _("لو الشغل أقصر من كده بيتحاسب بالطول ده. فاضي = مفيش حد أدنى."), 7, 2)

    # 🎞️ الخامات
    film_roll_price = _dec(_("سعر رول الفيلم/الورق"))
    film_roll_length_m = _dec(_("طول الرول (متر)"), '', 8, 2)
    ink_cmyk_price_per_liter = _dec(_("سعر لتر الحبر الملون (CMYK)"))
    ink_cmyk_ml_per_m = _dec(_("استهلاك الحبر الملون (مل/متر)"), _("متوسط اللي بتصرفه على المتر في شغلك العادي."), 8, 2)
    ink_white_price_per_liter = _dec(_("سعر لتر الحبر الأبيض"))
    ink_white_ml_per_m = _dec(_("استهلاك الأبيض عند تغطية 100% (مل/متر)"),
                              _("الأبيض أكبر بند في الـDTF. اكتب استهلاك المتر لما الأبيض يغطي التصميم كله، "
                                "والحسبة بتاخد نسبة الأبيض من كل شغلانة (القماش الغامق بياخد أكتر)."), 8, 2)
    white_percent_default = _dec(_("نسبة الأبيض المعتادة (%)"),
                                 _("بتتاخد لو الشغلانة مافيهاش نسبة أبيض."), 5, 1, _PCT)
    powder_price_per_kg = _dec(_("سعر كيلو البودر"))
    powder_g_per_m = _dec(_("استهلاك البودر (جرام/متر)"), '', 8, 2)

    # 🖨️ الماكينة والهيد والمصاريف الشهرية
    machine_price = _dec(_("سعر الماكينة"), _("الماكينة نفسها (من غير الهيد لو بتغيّره لوحده)."), 14, 2)
    machine_life_years = _dec(_("عمر الماكينة (سنين)"),
                              _("اكتب السنين أو الأمتار، اللي تعرفه. ماكينات الـDTF الصيني في مصر عادة 3 سنين."), 5, 1)
    machine_life_m = _dec(_("عمر الماكينة (متر)"), _("لو كتبت الاتنين، الحسبة بتاخد الأمتار."), 12, 0)
    head_price = _dec(_("سعر رأس الطباعة (الهيد)"),
                      _("تقدير السوق: XP600 حوالي 12 لـ 20 ألف، وI3200 حوالي 45 لـ 65 ألف. اكتب سعرك إنت."))
    head_life_m = _dec(_("عمر الهيد (متر)"), _("كام متر بتطبعه قبل ما تغيّر الهيد. اكتب الأمتار أو الشهور."), 10, 0)
    head_life_months = _dec(_("عمر الهيد (شهور)"),
                            _("الهيد بيتحسب بالشهور: الماكينة الواقفة بتسدّ الهيد أسرع. تقدير السوق: XP600 من 3 لـ 6 شهور، "
                              "وI3200 من 8 لـ 14 شهر. لو كتبت الشهور والأمتار، الحسبة بتاخد الشهور."),
                            5, 1)
    monthly_meters = _dec(_("أمتار الشهر"), _("كام متر بتطبع فعلاً في الشهر في المتوسط. لو كتبت الرولات اللي بتشتريها، "
                                              "بتتحسب لوحدها (الرولات × طول الرول)."), 10, 0)
    rolls_per_month = _dec(_("الرولات اللي بتشتريها في الشهر"),
                           _("أسهل من الأمتار: الحسبة بتضربها في طول الرول وتطلّع أمتار الشهر الفعلية."), 6, 1)
    capacity_meters_month = _dec(
        _("الطاقة الطبيعية للماكينة في الشهر (متر)"),
        _("كام متر الماكينة تطلّعها في شهر شغل عادي. المصاريف الثابتة بتتقسم عليها مش على شغل الشهر الفعلي، "
          "عشان الشهر الواقف مايرفعش تكلفة المتر. الفرق بيظهر «طاقة غير مستغلة»."), 10, 0)
    monthly_electricity = _dec(_("الكهربا في الشهر"))
    monthly_labor = _dec(_("العمالة في الشهر"), _("المرتبات الثابتة. لو إنت اللي بتشغّل الماكينة اكتب 0."))
    monthly_rent = _dec(_("الإيجار في الشهر"))
    monthly_other = _dec(_("النت والتكييف وغيره في الشهر"))
    monthly_cleaning = _dec(_("محلول وحبر التنظيف في الشهر"),
                            _("المبلغ اللي بيروح على التنظيف اليومي في الشهر. لو كتبته، سيب «حبر التنظيف في اليوم» "
                              "فاضي عشان مايتحسبش مرتين."))

    # ♻️ الهالك (تلات سطور منفصلة)
    film_waste_m_per_run = _dec(_("هالك الفيلم في كل تشغيلة (متر)"),
                                _("تغذية الماكينة والشيكر وبواقي القص. لو طول الرول اللي كتبته فوق صافي بعد الهالك، "
                                  "سيب الخانة دي فاضية عشان الهالك مايتحسبش مرتين."), 6, 2)
    run_length_m = _dec(_("متوسط طول التشغيلة (متر)"), _("كام متر بتطبع في التشغيلة الواحدة في المتوسط."), 8, 2)
    ink_purge_ml_per_day = _dec(_("حبر التنظيف في اليوم (مل)"),
                                _("Purge وتنظيف الهيد وتقليب الأبيض. بيتحسب بسعر لتر الحبر الملون."), 8, 2)
    work_days_per_month = _dec(_("أيام الشغل في الشهر"), '', 4, 1)
    waste_cm_per_run = _dec(_("الهالك لكل أمر تشغيل (سم)"),
                            _("طول بيضيع مرة واحدة مع كل شغلانة (ظبط وتجربة وقص)، مهما اتكرر التصميم. عادة 15 لـ 20 سم. "
                              "الحاسبة بتضيفه على الأمتار وبتوريك نسبته."), 6, 2)
    # قديم (نسبة هدر واحدة على كل التكلفة) — اتقسم لتلات سطور فوق ومابقاش بيتحسب.
    # متساب في الجدول عشان مانمسحش أي رقم المطبعة كانت كتبته.
    waste_percent = _dec(_("الهدر القديم (%)"), _("مابقاش بيتحسب — استخدم سطور الهالك."), 5, 2, _PCT)
    reprint_percent = _dec(_("إعادة الطباعة (%)"), _("نسبة الشغل اللي بيتعاد. بتتحسب على التكلفة المباشرة. اكتب 0 لو مفيش."),
                           5, 2, _PCT)

    # 🔥 الكبس والقص: الكبسات = عدد القطع × أماكن الطباعة على القطعة
    press_cost_per_press = _dec(_("تكلفة الكبسة"), _("كهربا المكبس ووقت العامل والقص، للكبسة الواحدة."), 10, 2)
    press_price_per_press = _dec(_("سعر الكبسة"), _("اللي بتاخده من العميل على الكبسة الواحدة."), 10, 2)
    design_fee_per_job = _dec(_("أجر التصميم للشغلانة"),
                              _("اللي بتدفعه للمصمم في الشغلانة الواحدة. بيتحسب مرة واحدة على الشغلانة كلها، "
                                "مش على المتر ولا على القطعة."), 10, 2)

    # 💲 سعر البيع (بتاع المطبعة نفسها)
    sell_price_per_m = _dec(_("سعر بيعك للمتر"))
    floor_price_per_m = _dec(_("أقل سعر للمتر"),
                             _("محدش من الموظفين يقدر يسعّر شغلانة بأقل من كده."))
    below_cost_confirmed = models.BooleanField(
        default=False, verbose_name=_("موافق إن سعر البيع أقل من التكلفة"),
        help_text=_("لازم تعلّم هنا عشان تحفظ سعر بيع أقل من تكلفة المتر."))

    # 📦 الخصم من المخزون لما الشغل يتطبع (printing/roll_stock.py) — كل صنف برصيده بالوحدة المكتوبة
    film_material = models.ForeignKey(
        'printing.PrintMaterial', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name=_("صنف الفيلم في المخزن"), help_text=_("رصيده لازم يبقى بالمتر."))
    ink_cmyk_material = models.ForeignKey(
        'printing.PrintMaterial', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name=_("صنف الحبر الملون في المخزن"), help_text=_("رصيده لازم يبقى بالمل (لتر = 1000 مل)."))
    ink_white_material = models.ForeignKey(
        'printing.PrintMaterial', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name=_("صنف الحبر الأبيض في المخزن"), help_text=_("رصيده لازم يبقى بالمل (لتر = 1000 مل)."))
    powder_material = models.ForeignKey(
        'printing.PrintMaterial', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name=_("صنف البودر في المخزن"), help_text=_("رصيده لازم يبقى بالجرام (كيلو = 1000 جرام)."))

    # 🧮 عداد الماكينة: بيزيد لوحده كل ما شغل يتطبع، والهيد والصيانة بيتحسبوا منه
    meters_printed = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False,
                                         verbose_name=_("عداد الأمتار"))
    head_changed_at_m = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False,
                                            verbose_name=_("العداد وقت تغيير الهيد"))
    head_changed_on = models.DateField(null=True, blank=True, verbose_name=_("تاريخ تركيب الهيد الحالي"),
                                       help_text=_("بيتحسب منه عمر الهيد لو مكتوب بالشهور."))
    maintenance_every_m = _dec(_("صيانة كل كام متر"),
                               _("مثلاً تغيير الدمبرات. فاضية = مفيش تنبيه صيانة."), 10, 0)
    # 🧻 كاشف الهالك الحقيقي: «ركّبت رول جديد» ⇒ اللي اتفوتر من الرول اللي خلص قصاد طوله
    roll_started_at = models.DateTimeField(null=True, blank=True, editable=False,
                                           verbose_name=_("وقت تركيب الرول الحالي"))
    last_roll_billed_m = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, editable=False,
                                             verbose_name=_("اتفوتر من آخر رول (متر)"))
    last_roll_waste_percent = models.DecimalField(max_digits=6, decimal_places=1, null=True, blank=True,
                                                  editable=False, verbose_name=_("الهالك الحقيقي لآخر رول (%)"))
    last_maintenance_m = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False,
                                             verbose_name=_("العداد وقت آخر صيانة"))

    is_active = models.BooleanField(default=True, verbose_name=_("شغّال"))
    notes = models.TextField(blank=True, verbose_name=_("ملاحظات"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("إعدادات تكلفة المتر")
        verbose_name_plural = _("📏 تسعير المتر (DTF والرول)")
        ordering = ['name']

    def __str__(self):
        return self.name

    def uses_white(self):
        return self.process in self.WHITE_PROCESSES

    def uses_powder(self):
        return self.process in self.POWDER_PROCESSES


class RollPriceTier(models.Model):
    """شرايح الكمية على سعر المتر: كل ما الأمتار تزيد السعر يقل — المطبعة بتحطها بنفسها."""
    profile = models.ForeignKey(RollCostProfile, on_delete=models.CASCADE, related_name='tiers')
    min_meters = models.DecimalField(max_digits=8, decimal_places=2, validators=_POS, verbose_name=_("من (متر)"))
    price_per_m = models.DecimalField(max_digits=12, decimal_places=2, validators=_POS, verbose_name=_("سعر المتر"))

    class Meta:
        verbose_name = _("شريحة سعر بالمتر")
        verbose_name_plural = _("شرايح الكمية (كل ما الأمتار تزيد السعر يقل)")
        ordering = ['min_meters']
        constraints = [models.UniqueConstraint(fields=['profile', 'min_meters'], name='roll_price_tier_unique_meters')]

    def __str__(self):
        return f"{self.min_meters}+ m × {self.price_per_m}"


class RollQuote(models.Model):
    """عرض سعر متحفظ من حاسبة المتر: سجل أسعار العميل + إعدادات الطباعة عشان إعادة الطلب تطلع بنفس اللون."""
    profile = models.ForeignKey(RollCostProfile, on_delete=models.PROTECT, related_name='quotes',
                                verbose_name=_("خط الإنتاج"))
    customer = models.ForeignKey('printing.PrintCustomer', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='roll_quotes', verbose_name=_("العميل"))
    customer_name = models.CharField(max_length=150, blank=True, verbose_name=_("اسم العميل"))
    mode = models.CharField(max_length=10, default='pieces', verbose_name=_("الطريقة"))
    designs = models.JSONField(default=list, blank=True, verbose_name=_("التصميمات"))
    pieces = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("عدد القطع"))
    pressing = models.BooleanField(default=False, verbose_name=_("كبس وقص"))
    meters = models.DecimalField(max_digits=10, decimal_places=2, verbose_name=_("الأمتار"))
    price_per_m = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("سعر المتر"))
    price_total = models.DecimalField(max_digits=14, decimal_places=2, verbose_name=_("الإجمالي"))
    cost_total = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                     verbose_name=_("التكلفة وقتها"))
    presses = models.PositiveIntegerField(null=True, blank=True, verbose_name=_("الكبسات"))
    press_price_per_press = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                                verbose_name=_("سعر الكبسة"))
    below_cost = models.BooleanField(default=False, verbose_name=_("أقل من التكلفة (اتأكد)"))
    design_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                     verbose_name=_("أجر التصميم للشغلانة"))
    price_quotation = models.OneToOneField('printing.PriceQuotation', on_delete=models.SET_NULL, null=True,
                                           blank=True, related_name='roll_quote', verbose_name=_("عرض السعر الرسمي"))
    print_job = models.ForeignKey('printing.PrintJob', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='roll_quotes', verbose_name=_("مهمة الطباعة"))
    # 🎨 إعدادات الطباعة (اختيارية) — عشان إعادة الطلب بعد شهور تطلع بنفس النتيجة
    film_type = models.CharField(max_length=80, blank=True, verbose_name=_("نوع الفيلم"))
    white_percent = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                        validators=_PCT, verbose_name=_("نسبة الأبيض (%)"))
    press_temp_c = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name=_("حرارة الكبس (°م)"))
    press_seconds = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name=_("ثواني الكبس"))
    file_link = models.URLField(max_length=500, blank=True, verbose_name=_("رابط الملف"))
    lead_time = models.CharField(max_length=60, blank=True, verbose_name=_("مدة التنفيذ"))
    notes = models.CharField(max_length=300, blank=True, verbose_name=_("ملاحظات"))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("التاريخ"))

    class Meta:
        verbose_name = _("عرض سعر بالمتر")
        verbose_name_plural = _("📏 عروض أسعار المتر (سجل الأسعار)")
        ordering = ['-created_at']
        indexes = [models.Index(fields=['customer', 'profile', '-created_at'], name='roll_quote_cust_idx')]

    def __str__(self):
        return f"{self.customer_name or '—'} · {self.meters} m · {self.price_total}"


class RollConsumption(models.Model):
    """📦 اللي اتخصم من المخزون لشغلانة متر لما اتطبعت (مرة واحدة) — وأساس فرق الاستهلاك بعدين."""
    quote = models.OneToOneField(RollQuote, on_delete=models.CASCADE, related_name='consumption',
                                 verbose_name=_("عرض المتر"))
    profile = models.ForeignKey(RollCostProfile, on_delete=models.PROTECT, related_name='consumptions',
                                verbose_name=_("خط الإنتاج"))
    job = models.ForeignKey('printing.PrintJob', on_delete=models.SET_NULL, null=True, blank=True,
                            related_name='+', verbose_name=_("المهمة"))
    meters_run = models.DecimalField(max_digits=10, decimal_places=2, verbose_name=_("أمتار على الماكينة"))
    film_m = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, verbose_name=_("فيلم (متر)"))
    ink_cmyk_ml = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                      verbose_name=_("حبر ملون (مل)"))
    ink_white_ml = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                       verbose_name=_("حبر أبيض (مل)"))
    powder_g = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                   verbose_name=_("بودر (جرام)"))
    warnings = models.TextField(blank=True, verbose_name=_("ماتخصمش"))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("التاريخ"))

    class Meta:
        verbose_name = _("استهلاك شغلانة متر")
        verbose_name_plural = _("📦 استهلاك شغل المتر (اتخصم من المخزون)")
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.profile} · {self.meters_run} m"
