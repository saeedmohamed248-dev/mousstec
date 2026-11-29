"""🤖 منتجات متجر الروبوتات وطلباتها."""
import uuid
from decimal import Decimal

from django.db import models
from django.utils import translation
from django.utils.translation import gettext_lazy as _


class RobotProduct(models.Model):
    STATUS_CHOICES = [
        ('available', _('متاح للشراء')),
        ('preorder', _('حجز مسبق')),
        ('coming_soon', _('قريباً')),
    ]
    CATEGORY_CHOICES = [
        ('retail', _('للمحلات والبيع')),
        ('service', _('خدمة العملاء والاستقبال')),
        ('education', _('تعليمي')),
        ('home', _('للبيت')),
        ('industrial', _('صناعي')),
    ]

    slug = models.SlugField(unique=True, allow_unicode=True)
    name = models.CharField(_("الاسم"), max_length=120)
    name_en = models.CharField(_("الاسم بالإنجليزي"), max_length=120, blank=True)
    tagline = models.CharField(_("جملة تعريفية"), max_length=200)
    tagline_en = models.CharField(_("جملة تعريفية بالإنجليزي"), max_length=200, blank=True)
    description = models.TextField(_("الوصف"))
    description_en = models.TextField(_("الوصف بالإنجليزي"), blank=True)
    category = models.CharField(_("الفئة"), max_length=20, choices=CATEGORY_CHOICES, default='retail')
    status = models.CharField(_("الحالة"), max_length=20, choices=STATUS_CHOICES, default='preorder')
    made_by_mousstec = models.BooleanField(_("من صنع Mouss Tec"), default=False)
    price_egp = models.DecimalField(_("السعر (ج.م)"), max_digits=12, decimal_places=2, null=True, blank=True,
                                    help_text=_("فاضي = «اطلب سعر»"))
    deposit_egp = models.DecimalField(_("عربون الحجز (ج.م)"), max_digits=12, decimal_places=2, null=True, blank=True,
                                      help_text=_("فاضي = الحجز من غير دفع، وبنتواصل مع العميل"))
    hero_image = models.ImageField(_("الصورة الرئيسية"), upload_to='robots/', blank=True)
    video_url = models.URLField(_("فيديو (يوتيوب)"), blank=True)
    # 📋 سطر لكل مواصفة: «البطارية: 6 ساعات»
    specs = models.TextField(_("المواصفات"), blank=True, help_text=_("سطر لكل مواصفة بالشكل: الاسم: القيمة"))
    specs_en = models.TextField(_("المواصفات بالإنجليزي"), blank=True)
    # ✨ سطر لكل ميزة
    features = models.TextField(_("المميزات"), blank=True, help_text=_("سطر لكل ميزة"))
    features_en = models.TextField(_("المميزات بالإنجليزي"), blank=True)
    # 💬 جمل الروبوت اللي بتتكتب في أول الصفحة (سطر لكل جملة)
    demo_lines = models.TextField(_("جمل العرض"), blank=True, help_text=_("اللي الروبوت بيقوله في العرض — سطر لكل جملة"))
    demo_lines_en = models.TextField(_("جمل العرض بالإنجليزي"), blank=True)
    is_featured = models.BooleanField(_("مميّز في أول الصفحة"), default=False)
    is_active = models.BooleanField(_("ظاهر"), default=True)
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_featured', 'sort_order', '-created_at']
        verbose_name = _("روبوت")
        verbose_name_plural = _("🤖 الروبوتات")

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return f'/robots/{self.slug}/'

    # ── عرض حسب لغة الصفحة ──
    def _l(self, field):
        if (translation.get_language() or 'ar').startswith('en'):
            return getattr(self, f'{field}_en') or getattr(self, field)
        return getattr(self, field)

    @staticmethod
    def _lines(text):
        return [ln.strip(' •-\t') for ln in (text or '').splitlines() if ln.strip(' •-\t')]

    @property
    def t_name(self):
        return self._l('name')

    @property
    def t_tagline(self):
        return self._l('tagline')

    @property
    def t_description(self):
        return self._l('description')

    @property
    def t_features(self):
        return self._lines(self._l('features'))

    @property
    def t_demo_lines(self):
        return self._lines(self._l('demo_lines'))

    @property
    def t_specs(self):
        out = []
        for ln in self._lines(self._l('specs')):
            k, sep, v = ln.partition(':')
            out.append((k.strip(), v.strip()) if sep else ('', ln))
        return out

    @property
    def can_buy(self):
        return self.status == 'available' and bool(self.price_egp)

    @property
    def can_preorder(self):
        return self.status in ('preorder', 'coming_soon', 'available')

    @property
    def youtube_id(self):
        import re
        m = re.search(r'(?:v=|youtu\.be/|embed/|shorts/)([\w-]{11})', self.video_url or '')
        return m.group(1) if m else ''


class RobotImage(models.Model):
    product = models.ForeignKey(RobotProduct, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(_("صورة"), upload_to='robots/gallery/')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("صورة")
        verbose_name_plural = _("صور")


class RobotOrder(models.Model):
    KIND_CHOICES = [
        ('preorder', _('حجز')),
        ('buy', _('شراء')),
        ('quote', _('عرض سعر لشركة')),
    ]
    STATUS_CHOICES = [
        ('new', _('جديد')),
        ('awaiting_payment', _('مستني الدفع')),
        ('paid', _('اتدفع')),
        ('contacted', _('اتواصلنا')),
        ('won', _('اتقفلت بيعة')),
        ('cancelled', _('اتلغى')),
    ]

    code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    product = models.ForeignKey(RobotProduct, on_delete=models.PROTECT, related_name='orders',
                                verbose_name=_("الروبوت"))
    kind = models.CharField(_("النوع"), max_length=10, choices=KIND_CHOICES)
    status = models.CharField(_("الحالة"), max_length=20, choices=STATUS_CHOICES, default='new', db_index=True)
    full_name = models.CharField(_("الاسم"), max_length=120)
    phone = models.CharField(_("الموبايل"), max_length=30)
    email = models.EmailField(_("الإيميل"))
    company = models.CharField(_("الشركة"), max_length=150, blank=True)
    country = models.CharField(_("الدولة"), max_length=60, blank=True)
    city = models.CharField(_("المدينة"), max_length=80, blank=True)
    quantity = models.PositiveIntegerField(_("الكمية"), default=1)
    notes = models.TextField(_("ملاحظات"), blank=True)
    amount_egp = models.DecimalField(_("المطلوب دفعه (ج.م)"), max_digits=12, decimal_places=2, default=Decimal('0'))
    paid_egp = models.DecimalField(_("المدفوع (ج.م)"), max_digits=12, decimal_places=2, default=Decimal('0'))
    paymob_order_id = models.CharField(max_length=40, blank=True, db_index=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _("طلب روبوت")
        verbose_name_plural = _("📦 طلبات الروبوتات")

    def __str__(self):
        return f'{self.get_kind_display()} — {self.product} — {self.full_name}'
