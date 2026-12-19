"""📏 المطابع — تسعير الرول بالمتر الطولي (DTF، سبليميشن، ستيكر رول، فينيل).

🆕 أول مطبعة DTF جربت Mouss Tec وقفت لأن كل حاجة عندنا بالقطعة وبالورق، ومش عارفة تحسب تكلفة المتر.
زي ShopVOX: تكلفة المتر = خامات (فيلم + حبر + بودر) + إهلاك الهيد + مصاريف الشهر ÷ أمتار الشهر،
فوقها الهدر واحتياطي إعادة الطباعة — ومنها سعر القطعة من رص التصميمات على عرض الرول.

⚠️ قاعدة المالك (١٩ ديسمبر ٢٠٢٦): «إحنا مش بنحدد أسعار حد». كل الخانات فاضية افتراضياً ومفيش أي
رقم سوق في الكود؛ المطبعة بتدخل تكلفتها وسعر بيعها بنفسها، والخانة الفاضية بتظهر «مش متسجل» ومتتحسبش
بصفر. الحسبة نفسها في printing/roll_pricing.py.
"""
from decimal import Decimal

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
    ink_white_ml_per_m = _dec(_("استهلاك الأبيض (مل/متر)"),
                              _("الأبيض أكبر بند في الـDTF: القماش الغامق بياخد أبيض أكتر بكتير من الفاتح."), 8, 2)
    powder_price_per_kg = _dec(_("سعر كيلو البودر"))
    powder_g_per_m = _dec(_("استهلاك البودر (جرام/متر)"), '', 8, 2)

    # 🖨️ الهيد والمصاريف الشهرية
    head_price = _dec(_("سعر رأس الطباعة (الهيد)"))
    head_life_m = _dec(_("عمر الهيد (متر)"), _("كام متر بتطبعه قبل ما تغيّر الهيد."), 10, 0)
    monthly_meters = _dec(_("أمتار الشهر"), _("كام متر بتطبع في الشهر في المتوسط — بيتوزّع عليها الكهربا والعمالة والإيجار."), 10, 0)
    monthly_electricity = _dec(_("الكهربا في الشهر"))
    monthly_labor = _dec(_("العمالة في الشهر"))
    monthly_rent = _dec(_("الإيجار في الشهر"))

    # ♻️ الهدر والاحتياطي
    waste_percent = _dec(_("الهدر (%)"), _("بداية الرول وظبط الفيد والفراغات. اكتب 0 لو مفيش."), 5, 2, _PCT)
    reprint_percent = _dec(_("احتياطي إعادة الطباعة (%)"), _("نسبة الشغل اللي بيتعاد. اكتب 0 لو مفيش."), 5, 2, _PCT)

    # 🔥 الكبس والقص (لما الشغل يتسلّم على قطع)
    press_cost_per_piece = _dec(_("تكلفة الكبس والقص للقطعة"), _("كهربا المكبس ووقت العامل والقص."), 10, 2)
    press_price_per_piece = _dec(_("سعر الكبس والقص للقطعة"), _("اللي بتاخده من العميل على الكبس."), 10, 2)

    # 💲 سعر البيع (بتاع المطبعة نفسها)
    sell_price_per_m = _dec(_("سعر بيعك للمتر"))
    floor_price_per_m = _dec(_("أقل سعر للمتر"),
                             _("محدش من الموظفين يقدر يسعّر شغلانة بأقل من كده."))
    below_cost_confirmed = models.BooleanField(
        default=False, verbose_name=_("موافق إن سعر البيع أقل من التكلفة"),
        help_text=_("لازم تعلّم هنا عشان تحفظ سعر بيع أقل من تكلفة المتر."))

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
