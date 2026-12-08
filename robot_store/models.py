"""🤖 متجر روبوتات Mouss Tec (mousstec.com/robots) — منتجات Mouss Tec بس، وكل حاجة في الصفحة
بتتحكم فيها من السوبر أدمن (/superadmin/robots/): المنتجات، المميزات وجدول المقارنة، الأسئلة،
ونصوص الصفحة كلها عربي وإنجليزي.

كل حقل نصي ليه نسخة ‎_en‎؛ الفلتر ‎|tr:"field"‎ بيختار حسب لغة الصفحة (ولو الإنجليزي فاضي بيرجع للعربي).
"""
import re
import uuid
from decimal import Decimal

from django.db import models
from django.utils.translation import gettext_lazy as _

from . import rigs

ACCENTS = [
    ('#FFB800', _('أصفر')), ('#3B82F6', _('أزرق')), ('#10B981', _('أخضر')),
    ('#F97362', _('مرجاني')), ('#8B5CF6', _('بنفسجي')), ('#1E2A57', _('كحلي')),
]


# 🎨 الديزاين: الخطوط (كلها فيها عربي على Google Fonts)، وشكل الكروت، والأقسام اللي بتترتّب
FONT_CHOICES = [
    ('Readex Pro', 'Readex Pro'), ('Cairo', 'Cairo'), ('Tajawal', 'Tajawal'),
    ('IBM Plex Sans Arabic', 'IBM Plex Sans Arabic'), ('Almarai', 'Almarai'),
]
FONT_WEIGHTS = {'Almarai': '300;400;700;800', 'Tajawal': '300;400;500;700;800'}
CORNER_CHOICES = [('round', _('مدوّرة')), ('soft', _('مدوّرة شوية')), ('sharp', _('حادة'))]
CORNER_RADII = {'round': (22, 14, 8, '999px'), 'soft': (12, 8, 6, '10px'), 'sharp': (2, 2, 2, '2px')}
SECTIONS = [  # المفتاح، الاسم في السوبر أدمن
    ('lineup', _('الروبوتات')), ('video', _('الفيديو')), ('reviews', _('آراء العملاء')),
    ('calc', _('حاسبة التوفير')), ('trust', _('الضمان والخدمة')), ('compare', _('جدول المقارنة')),
    ('howto', _('تشتري إزاي')), ('business', _('قسم الشركات')), ('faq', _('الأسئلة')),
]
DEFAULT_DESIGN = {
    'primary_color': '#1E2A57', 'brand_color': '#FFB800', 'bg_color': '#EEF1F5',
    'font': 'Readex Pro', 'corners': 'round', 'section_order': ','.join(k for k, _l in SECTIONS),
}


TRUST_POINTS_AR = 'ضمان: على الروبوت وقطع غياره\nتركيب وتدريب: بنركّبه في محلك ونعلّم فريقك يشتغل عليه\nدعم على واتساب: رد في نفس اليوم\nتحديثات أوتوماتيك: مخ موس بيتحدّث لوحده من غير ما تعمل حاجة'
TRUST_POINTS_EN = "Warranty: on the robot and its spare parts\nSetup & training: we install it in your shop and train your team\nWhatsApp support: same-day replies\nAutomatic updates: Mouss's brain updates itself"


def youtube_id(url):
    """لينك يوتيوب (عادي / youtu.be / embed / Shorts) ⇒ الـ id، أو '' لو مش يوتيوب."""
    m = re.search(r'(?:v=|youtu\.be/|embed/|shorts/)([\w-]{11})', url or '')
    return m.group(1) if m else ''


def _hex_rgb(h):
    h = (h or '').lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def luminance(h):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _hex_rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _safe_hex(v, default):
    """لون مخزّن غلط (من لوحة Django مثلاً) مايكسرش الصفحة — بيرجع للأصلي."""
    return v.upper() if re.fullmatch(r'#[0-9A-Fa-f]{6}', v or '') else default


def mix(h, other, t):
    """يخلط لون h مع other بنسبة t (0..1) — للدرجات الأفتح/الأغمق المشتقة."""
    a, b = _hex_rgb(h), _hex_rgb(other)
    return '#' + ''.join(f'{round(x + (y - x) * t):02X}' for x, y in zip(a, b))


class RobotStoreSettings(models.Model):
    """⚙️ نصوص وإعدادات الصفحة — صف واحد بس (pk=1)."""
    # شريط الإعلان
    announcement = models.CharField(_("شريط إعلان فوق الصفحة"), max_length=200, blank=True)
    announcement_en = models.CharField(max_length=200, blank=True)
    announcement_link = models.CharField(_("لينك الإعلان"), max_length=300, blank=True)
    # البطل
    hero_title = models.CharField(_("العنوان الرئيسي"), max_length=160,
                                  default='روبوتات موس: بتبيع وبتتكلم وبتشتغل في محلك')
    hero_title_en = models.CharField(max_length=160, blank=True,
                                     default='Mouss robots: they sell, talk and work in your shop')
    hero_lede = models.TextField(_("الكلام تحت العنوان"), default=(
        'عيلة روبوتات من صنع Mouss Tec، متوصّلة بسيستم محلك: بتستقبل العميل، بتعرف المخزون والأسعار، '
        'بتعمل الفاتورة، وبتبعت للعملاء والموردين على واتساب. اختار اللي على مقاس شغلك.'))
    hero_lede_en = models.TextField(blank=True, default=(
        'A family of robots made by Mouss Tec and connected to your shop system: they greet customers, '
        'know your stock and prices, make the invoice, and message customers and suppliers on WhatsApp. '
        'Pick the one that fits your work.'))
    hero_cta = models.CharField(_("زرار البطل الأساسي"), max_length=60, default='اختار روبوتك')
    hero_cta_en = models.CharField(max_length=60, blank=True, default='Choose your robot')
    hero_cta2 = models.CharField(_("زرار البطل التاني"), max_length=60, default='قارن بينهم')
    hero_cta2_en = models.CharField(max_length=60, blank=True, default='Compare them')
    # الأقسام
    lineup_title = models.CharField(_("عنوان قسم المنتجات"), max_length=120, default='عيلة موس')
    lineup_title_en = models.CharField(max_length=120, blank=True, default='The Mouss family')
    lineup_intro = models.TextField(_("مقدمة قسم المنتجات"), blank=True,
                                    default='كل روبوت متخصص في شغلانة — أو خد «موس» الكامل اللي بيعمل كله.')
    lineup_intro_en = models.TextField(blank=True,
                                       default='Each robot specialises in one job — or take the full «Mouss» that does it all.')
    show_compare = models.BooleanField(_("اعرض جدول المقارنة"), default=True)
    compare_title = models.CharField(_("عنوان المقارنة"), max_length=120, default='مين بيعمل إيه')
    compare_title_en = models.CharField(max_length=120, blank=True, default='Who does what')
    show_howto = models.BooleanField(_("اعرض «تشتري إزاي»"), default=True)
    howto_title = models.CharField(_("عنوان «تشتري إزاي»"), max_length=120, default='تشتري إزاي')
    howto_title_en = models.CharField(max_length=120, blank=True, default='How to buy')
    howto_preorder = models.TextField(_("شرح الحجز"), default=(
        'للروبوتات اللي بتتصنع: سيب بياناتك (وعربون لو مطلوب) وتبقى من أول اللي يستلموا.'))
    howto_preorder_en = models.TextField(blank=True, default=(
        'For robots in production: leave your details (and a deposit if required) and be among the first to receive one.'))
    howto_buy = models.TextField(_("شرح الشراء"), default=(
        'الروبوتات المتاحة: ادفع أونلاين بالكارت، وبنكلمك نرتّب التسليم والتشغيل.'))
    howto_buy_en = models.TextField(blank=True, default=(
        'Available robots: pay online by card, and we call you to arrange delivery and setup.'))
    howto_quote = models.TextField(_("شرح عرض السعر"), default=(
        'لفروعك أو شركتك: قولنا الكمية والمكان وبنبعتلك عرض سعر.'))
    howto_quote_en = models.TextField(blank=True, default=(
        'For your branches or company: tell us the quantity and location and we send you a quote.'))
    show_business = models.BooleanField(_("اعرض قسم الشركات"), default=True)
    business_title = models.CharField(_("عنوان قسم الشركات"), max_length=120, default='روبوتات لفروعك كلها')
    business_title_en = models.CharField(max_length=120, blank=True, default='Robots for all your branches')
    business_body = models.TextField(_("كلام قسم الشركات"), default=(
        'سلاسل محلات، مطاعم، معارض، صيدليات — بنظبط موس على شغلك ونربطه بسيستم Mouss Tec.'))
    business_body_en = models.TextField(blank=True, default=(
        'Retail chains, restaurants, showrooms, pharmacies — we set Mouss up for your work and connect it to Mouss Tec.'))
    business_points = models.TextField(_("نقاط قسم الشركات (سطر لكل نقطة)"), blank=True,
                                       default='سعر خاص للكميات\nتشغيل على سيستم فروعك\nمتابعة بعد التركيب')
    business_points_en = models.TextField(blank=True,
                                          default='Volume pricing\nSetup on your branches\' system\nFollow-up after installation')
    show_faq = models.BooleanField(_("اعرض الأسئلة"), default=True)
    faq_title = models.CharField(_("عنوان الأسئلة"), max_length=120, default='أسئلة')
    faq_title_en = models.CharField(max_length=120, blank=True, default='Questions')
    # التواصل والدفع
    whatsapp = models.CharField(_("رقم الواتساب"), max_length=30, default='01132852978')
    contact_email = models.EmailField(_("إيميل التواصل"), blank=True)
    online_payment = models.BooleanField(_("الدفع أونلاين (Paymob)"), default=True,
                                         help_text=_("لو مقفول: الشراء والعربون بيتسجّلوا طلب وبتتواصل انت"))
    footer_note = models.CharField(_("سطر الفوتر"), max_length=160, default='روبوتات معمولة في مصر')
    footer_note_en = models.CharField(max_length=160, blank=True, default='Robots made in Egypt')
    # SEO
    seo_title = models.CharField(_("عنوان SEO"), max_length=120, default='روبوتات Mouss Tec — موس')
    seo_title_en = models.CharField(max_length=120, blank=True, default='Mouss Tec Robots — Mouss')
    seo_description = models.CharField(_("وصف SEO"), max_length=300, default=(
        'روبوتات موس من Mouss Tec: بتبيع وتتكلم مصري وتعرف المخزون وتبعت واتساب للعملاء والموردين. احجز أو اشتري أو اطلب عرض سعر.'))
    seo_description_en = models.CharField(max_length=300, blank=True, default=(
        'Mouss robots by Mouss Tec: they sell, speak Arabic, know your stock and message customers and suppliers on WhatsApp.'))
    og_image = models.ImageField(_("صورة المشاركة"), upload_to='robots/', blank=True)
    # 🛒 الحجز والتجربة
    deposit_percent = models.PositiveSmallIntegerField(_("نسبة العربون %"), default=5,
                                                       help_text=_("من سعر الروبوت والديزاين — بيدفعها العميل وقت الحجز"))
    delivery_note = models.CharField(_("ميعاد التسليم اللي بيتقال للعميل"), max_length=160,
                                     default='هيوصلك خلال ٢–٣ أسابيع من تأكيد الطلب')
    delivery_note_en = models.CharField(max_length=160, blank=True,
                                        default='Delivered within 2–3 weeks of order confirmation')
    demo_enabled = models.BooleanField(_("تجربة موس أونلاين"), default=True)
    demo_schema = models.CharField(_("المحل التجريبي (schema)"), max_length=63, default='demo',
                                   help_text=_("التجربة بتتكلم ببيانات المحل ده — اعمله بـ manage.py seed_demo"))
    demo_seconds = models.PositiveIntegerField(_("مدة التجربة (ثانية)"), default=180)
    demo_questions = models.PositiveIntegerField(_("أسئلة التجربة"), default=10)
    demo_testers = models.TextField(
        _("إيميلات تجربة من غير كود"), blank=True, default='saeedmohamed248@gmail.com',
        help_text=_("إيميل في كل سطر — بيجرّب على طول من غير كود ولا بيانات ولا حد في اليوم (لك ولفريقك)."))
    # 🎨 الديزاين (تبويب «الديزاين» في السوبر أدمن)
    primary_color = models.CharField(_("اللون الأساسي"), max_length=7, default=DEFAULT_DESIGN['primary_color'],
                                     help_text=_("الكلام والأزرار والروبوت"))
    brand_color = models.CharField(_("لون العلامة"), max_length=7, default=DEFAULT_DESIGN['brand_color'],
                                   help_text=_("عيون اللوجو وقسم الشركات والشارات"))
    bg_color = models.CharField(_("لون الخلفية"), max_length=7, default=DEFAULT_DESIGN['bg_color'])
    font = models.CharField(_("الخط"), max_length=30, choices=FONT_CHOICES, default=DEFAULT_DESIGN['font'])
    corners = models.CharField(_("شكل الكروت"), max_length=10, choices=CORNER_CHOICES,
                               default=DEFAULT_DESIGN['corners'])
    section_order = models.CharField(_("ترتيب الأقسام"), max_length=120, default=DEFAULT_DESIGN['section_order'])
    # 🎯 التحويل (زرار التجربة، فورم الطلب، الموبايل) + الأقسام الجديدة: فيديو، ضمان، حاسبة، آراء
    hero_trial_first = models.BooleanField(_('زرار التجربة هو الأول في أول الصفحة'), default=True, help_text=_('«كلّم موس بصوتك» يبقى الزرار الأساسي والحجز التاني (لو التجربة أونلاين شغالة)'))
    hero_trial_cta = models.CharField(_('كلام زرار التجربة'), max_length=80, default='كلّم موس بصوتك دلوقتي — ببلاش')
    hero_trial_cta_en = models.CharField(max_length=80, blank=True, default='Talk to Mouss now — free')
    require_email = models.BooleanField(_('الإيميل إجباري في فورم الطلب'), default=False, help_text=_('مقفول = الموبايل كفاية (أحسن لإعلانات فيسبوك) — ولو كتب إيميل بيوصله التأكيد'))
    show_mobile_bar = models.BooleanField(_('زرار طلب ثابت تحت على الموبايل'), default=True)
    show_video = models.BooleanField(_('اعرض قسم الفيديو'), default=False)
    video_title = models.CharField(_('عنوان قسم الفيديو'), max_length=120, default='شوف موس شغال')
    video_title_en = models.CharField(max_length=120, blank=True, default='See Mouss at work')
    video_url = models.URLField(_('فيديو يوتيوب للصفحة الرئيسية'), blank=True, help_text=_('لينك يوتيوب عادي أو Shorts'))
    show_trust = models.BooleanField(_('اعرض قسم الضمان والخدمة'), default=False, help_text=_('راجع النقط تحت (مدة الضمان وغيره) قبل ما تفعّله'))
    trust_title = models.CharField(_('عنوان قسم الضمان'), max_length=120, default='معاك بعد ما تشتري')
    trust_title_en = models.CharField(max_length=120, blank=True, default='With you after you buy')
    trust_points = models.TextField(_('نقط الضمان والخدمة'), blank=True, default=TRUST_POINTS_AR, help_text=_('سطر لكل نقطة: العنوان: الشرح (مثلاً «ضمان سنة: على الروبوت وقطع غياره»)'))
    trust_points_en = models.TextField(blank=True, default=TRUST_POINTS_EN)
    show_calc = models.BooleanField(_('اعرض حاسبة التوفير'), default=False)
    calc_title = models.CharField(_('عنوان الحاسبة'), max_length=120, default='هتوفّر كام مع موس؟')
    calc_title_en = models.CharField(max_length=120, blank=True, default='How much will Mouss save you?')
    calc_intro = models.TextField(_('كلام تحت عنوان الحاسبة'), blank=True, default='اكتب مرتب الموظف اللي موس هيشيل عنه الشغل، والحاسبة تقولك الفرق في الشهر والسنة.')
    calc_intro_en = models.TextField(blank=True, default='Enter the salary of the staff member Mouss takes work off, and see the difference per month and year.')
    calc_salary = models.PositiveIntegerField(_('المرتب اللي بيظهر في الحاسبة أول ما تفتح (ج.م)'), default=6000)
    calc_months = models.PositiveSmallIntegerField(_('سعر الروبوت يتقسّم على كام شهر في الحسبة'), default=24)
    calc_robot_monthly = models.DecimalField(_('تكلفة موس في الشهر للحسبة (ج.م)'), max_digits=10, decimal_places=2, null=True, blank=True, help_text=_('فاضي = اشتراك موس الشهري + سعره مقسوم على الشهور'))
    show_reviews = models.BooleanField(_('اعرض آراء العملاء'), default=True, help_text=_('القسم بيظهر بس لما يبقى فيه آراء ظاهرة (تبويب «آراء العملاء»)'))
    reviews_title = models.CharField(_('عنوان آراء العملاء'), max_length=120, default='أصحاب محلات شغّالين بموس')
    reviews_title_en = models.CharField(max_length=120, blank=True, default='Shop owners working with Mouss')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("إعدادات متجر الروبوتات")
        verbose_name_plural = _("⚙️ إعدادات متجر الروبوتات")

    def __str__(self):
        return 'Robot store settings'

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    # ── الديزاين ──
    @property
    def sections(self):
        """ترتيب الأقسام (المفاتيح المعروفة بس، واللي ناقص بيتحط في الآخر)."""
        known = [k for k, _l in SECTIONS]
        order = [k for k in (self.section_order or '').split(',') if k in known]
        return list(dict.fromkeys(order + known))

    @property
    def css_vars(self):
        r_lg, r_md, r_sm, r_btn = CORNER_RADII.get(self.corners, CORNER_RADII['round'])
        ink = _safe_hex(self.primary_color, DEFAULT_DESIGN['primary_color'])
        bg = _safe_hex(self.bg_color, DEFAULT_DESIGN['bg_color'])
        brand = _safe_hex(self.brand_color, DEFAULT_DESIGN['brand_color'])
        font = self.font if self.font in dict(FONT_CHOICES) else DEFAULT_DESIGN['font']
        return {
            '--ink': ink, '--ink-2': mix(ink, '#FFFFFF', .14), '--signal': brand, '--plate': bg,
            '--steel': mix(ink, bg, .3), '--line': mix(ink, bg, .82),
            '--r-lg': f'{r_lg}px', '--r-md': f'{r_md}px', '--r-sm': f'{r_sm}px', '--r-btn': r_btn,
            '--font': f"'{font}'",
        }

    @property
    def font_url(self):
        font = self.font if self.font in dict(FONT_CHOICES) else DEFAULT_DESIGN['font']
        fam = font.replace(' ', '+')
        w = FONT_WEIGHTS.get(font, '300;400;500;600;700')
        return f'https://fonts.googleapis.com/css2?family={fam}:wght@{w}&display=swap'

    @property
    def whatsapp_intl(self):
        d = re.sub(r'\D', '', self.whatsapp or '')
        return '2' + d if d.startswith('01') else d

    @property
    def video_id(self):
        return youtube_id(self.video_url)


class RobotCapability(models.Model):
    """✅ ميزة بتظهر على الكروت وفي جدول المقارنة (مين بيعمل إيه)."""
    name = models.CharField(_("الميزة"), max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    icon = models.CharField(_("أيقونة"), max_length=40, default='fas fa-check',
                            help_text=_("كلاس Font Awesome، مثلاً: fas fa-comments أو fab fa-whatsapp"))
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    is_active = models.BooleanField(_("ظاهرة"), default=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("ميزة")
        verbose_name_plural = _("✅ مميزات الروبوتات")

    def __str__(self):
        return self.name


class RobotProduct(models.Model):
    STATUS_CHOICES = [
        ('available', _('متاح للشراء')),
        ('preorder', _('حجز مسبق')),
        ('coming_soon', _('قريباً')),
    ]
    FORM_CHOICES = [
        ('robot', _('روبوت (جهاز)')),
        ('digital', _('روبوت رقمي (من غير جهاز)')),
    ]
    BILLING_CHOICES = [
        ('once', _('مرة واحدة')),
        ('monthly', _('اشتراك شهري')),
    ]

    slug = models.SlugField(unique=True)
    name = models.CharField(_("الاسم"), max_length=120)
    name_en = models.CharField(max_length=120, blank=True)
    tagline = models.CharField(_("جملة تعريفية"), max_length=200)
    tagline_en = models.CharField(max_length=200, blank=True)
    description = models.TextField(_("الوصف"))
    description_en = models.TextField(blank=True)
    badge = models.CharField(_("شارة"), max_length=40, blank=True, help_text=_("مثلاً: الأكثر طلباً"))
    badge_en = models.CharField(max_length=40, blank=True)
    form_factor = models.CharField(_("النوع"), max_length=10, choices=FORM_CHOICES, default='robot')
    accent = models.CharField(_("لون الروبوت"), max_length=7, choices=ACCENTS, default='#FFB800')
    status = models.CharField(_("الحالة"), max_length=20, choices=STATUS_CHOICES, default='preorder')
    billing = models.CharField(_("طريقة السعر"), max_length=10, choices=BILLING_CHOICES, default='once')
    price_egp = models.DecimalField(_("السعر (ج.م)"), max_digits=12, decimal_places=2, null=True, blank=True,
                                    help_text=_("فاضي = «السعر عند الطلب»"))
    deposit_egp = models.DecimalField(_("عربون الحجز (ج.م)"), max_digits=12, decimal_places=2, null=True, blank=True,
                                      help_text=_("فاضي = الحجز من غير دفع"))
    monthly_egp = models.DecimalField(_("اشتراك موس الأساسي في الشهر (ج.م)"), max_digits=10, decimal_places=2,
                                      null=True, blank=True, help_text=_("شغل السيستم كله — الإضافات فوقه"))
    has_builder = models.BooleanField(_("ابني روبوتك (إضافات + ديزاين + تجربة)"), default=False)
    capabilities = models.ManyToManyField(RobotCapability, blank=True, related_name='products',
                                          verbose_name=_("المميزات"))
    hero_image = models.ImageField(_("الصورة الرئيسية"), upload_to='robots/', blank=True)
    video_url = models.URLField(_("فيديو يوتيوب"), blank=True)
    specs = models.TextField(_("المواصفات"), blank=True, help_text=_("سطر لكل مواصفة: الاسم: القيمة"))
    specs_en = models.TextField(blank=True)
    features = models.TextField(_("بيعمل إيه بالظبط"), blank=True, help_text=_("سطر لكل نقطة"))
    features_en = models.TextField(blank=True)
    demo_lines = models.TextField(_("جمل العرض"), blank=True,
                                  help_text=_("اللي الروبوت بيقوله أو بيبعته في العرض — سطر لكل جملة"))
    demo_lines_en = models.TextField(blank=True)
    is_featured = models.BooleanField(_("في أول الصفحة"), default=False)
    is_active = models.BooleanField(_("ظاهر في المتجر"), default=True)
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("روبوت")
        verbose_name_plural = _("🤖 الروبوتات")

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return f'/robots/{self.slug}/'

    @property
    def can_buy(self):
        return self.status == 'available' and bool(self.price_egp)

    @property
    def is_monthly(self):
        return self.billing == 'monthly'

    @property
    def youtube_id(self):
        return youtube_id(self.video_url)


class RobotImage(models.Model):
    product = models.ForeignKey(RobotProduct, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(_("صورة"), upload_to='robots/gallery/')
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("صورة")
        verbose_name_plural = _("صور")


class RobotFAQ(models.Model):
    question = models.CharField(_("السؤال"), max_length=200)
    question_en = models.CharField(max_length=200, blank=True)
    answer = models.TextField(_("الإجابة"))
    answer_en = models.TextField(blank=True)
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    is_active = models.BooleanField(_("ظاهر"), default=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("سؤال")
        verbose_name_plural = _("❓ أسئلة متجر الروبوتات")

    def __str__(self):
        return self.question


class RobotTestimonial(models.Model):
    """💬 رأي صاحب محل شغّال بموس — بيظهر في قسم «آراء العملاء»."""
    name = models.CharField(_('الاسم'), max_length=120)
    shop = models.CharField(_('المحل'), max_length=150, blank=True)
    shop_en = models.CharField(max_length=150, blank=True)
    city = models.CharField(_('المدينة'), max_length=80, blank=True)
    quote = models.TextField(_('رأيه بكلامه'))
    quote_en = models.TextField(blank=True)
    photo = models.ImageField(_('صورته أو صورة المحل'), upload_to='robots/reviews/', blank=True)
    video_url = models.URLField(_('فيديو يوتيوب (اختياري)'), blank=True)
    rating = models.PositiveSmallIntegerField(_('التقييم من ٥'), default=5)
    sort_order = models.PositiveIntegerField(_('الترتيب'), default=0)
    is_active = models.BooleanField(_('ظاهر'), default=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("رأي عميل")
        verbose_name_plural = _("💬 آراء عملاء الروبوت")

    def __str__(self):
        return self.name

    @property
    def stars(self):
        n = max(0, min(5, self.rating or 0))
        return '★' * n + '☆' * (5 - n)

    @property
    def youtube_id(self):
        return youtube_id(self.video_url)


class RobotAudience(models.Model):
    """🎯 عنوان مختلف لكل قطاع: /robots/?for=parts ⇒ عنوان وكلام لأصحاب محلات قطع الغيار.

    كل إعلان بلينكه، والعنوان اللي العميل بيشوفه أول ما يفتح بيكلّمه عن شغله هو."""
    key = models.SlugField(_('المفتاح في اللينك'), unique=True, help_text=_('اللينك بتاع الإعلان: mousstec.com/robots/?for=المفتاح — حروف إنجليزي وشرط بس'))
    label = models.CharField(_('اسم القطاع (ليك بس)'), max_length=80)
    hero_title = models.CharField(_('العنوان'), max_length=160)
    hero_title_en = models.CharField(max_length=160, blank=True)
    hero_lede = models.TextField(_('الكلام تحت العنوان'), blank=True)
    hero_lede_en = models.TextField(blank=True)
    is_active = models.BooleanField(_('شغال'), default=True)

    class Meta:
        ordering = ['key']
        verbose_name = _("عنوان لقطاع")
        verbose_name_plural = _("🎯 عناوين حسب الإعلان")

    def __str__(self):
        return self.label


ADDON_KEYS = [('workshop', _('الورشة: شرح الأعطال والأسطى')), ('live', _('لايف فيسبوك')),
              ('companion', _('الونس: دردشة عامة وأغاني'))]


class RobotAddon(models.Model):
    """🎟️ إضافة شهرية فوق موس الأساسي — المفتاح هو اللي الروبوت بيقفل/يفتح بيه الميزة (robot/entitlements.py)."""
    key = models.CharField(_("المفتاح"), max_length=20, choices=ADDON_KEYS, unique=True)
    name = models.CharField(_("الاسم"), max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    description = models.TextField(_("بيعمل إيه"), blank=True)
    description_en = models.TextField(blank=True)
    icon = models.CharField(_("أيقونة"), max_length=40, default='fas fa-plus')
    monthly_egp = models.DecimalField(_("في الشهر (ج.م)"), max_digits=10, decimal_places=2, null=True, blank=True)
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    is_active = models.BooleanField(_("ظاهرة"), default=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("إضافة")
        verbose_name_plural = _("🎟️ إضافات موس")

    def __str__(self):
        return self.name


class RobotDesign(models.Model):
    """🎨 شكل الروبوت من برا — نفس الجوه في كل الديزاينات، والراس بس اللي بتتحرك."""
    name = models.CharField(_("اسم الديزاين"), max_length=80)
    name_en = models.CharField(max_length=80, blank=True)
    description = models.CharField(_("وصف قصير"), max_length=200, blank=True)
    description_en = models.CharField(max_length=200, blank=True)
    image = models.ImageField(_("صورة الديزاين"), upload_to='robots/designs/', blank=True)
    head_image = models.ImageField(_("صورة الراس لوحدها (للتجربة)"), upload_to='robots/designs/', blank=True,
                                   help_text=_("PNG بخلفية شفافة — هي اللي بتلف وتتكلم في صفحة التجربة"))
    rig = models.CharField(_("الروبوت الحي في التجربة"), max_length=30, blank=True, choices=rigs.CHOICES,
                           help_text=_("ديزاين متقطّع طبقات: العيون بتنوّر وترمش وتبص والراس بتلف لوحدها — "
                                       "لو اخترته مش محتاج صورة الراس"))
    price_egp = models.DecimalField(_("زيادة على السعر (ج.م)"), max_digits=12, decimal_places=2, default=Decimal('0'))
    accent = models.CharField(_("اللون"), max_length=7, choices=ACCENTS, default='#FFB800')
    sort_order = models.PositiveIntegerField(_("الترتيب"), default=0)
    is_active = models.BooleanField(_("ظاهر"), default=True)

    class Meta:
        ordering = ['sort_order', 'pk']
        verbose_name = _("ديزاين")
        verbose_name_plural = _("🎨 ديزاينات الروبوت")

    def __str__(self):
        return self.name


class RobotEntitlement(models.Model):
    """🎟️ إضافات موس المفعّلة لمحل (Client) — الروبوت بيقراها في robot/entitlements.py."""
    tenant = models.OneToOneField('clients.Client', on_delete=models.CASCADE, related_name='robot_entitlement',
                                  verbose_name=_("المحل"))
    workshop = models.BooleanField(_("الورشة"), default=False)
    live = models.BooleanField(_("لايف فيسبوك"), default=False)
    companion = models.BooleanField(_("الونس"), default=False)
    active_until = models.DateField(_("الاشتراك لحد"), null=True, blank=True,
                                    help_text=_("بعده الإضافات بتتقفل لوحدها والأساسي بيفضل شغال"))
    note = models.CharField(_("ملاحظة"), max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("اشتراك روبوت")
        verbose_name_plural = _("🎟️ اشتراكات الروبوتات")

    def __str__(self):
        return f'{self.tenant} — robot plan'


class RobotTrial(models.Model):
    """🧪 تجربة موس أونلاين — كل تجربة متسجلة (الإيميل = عميل مهتم)."""
    email = models.EmailField(_("الإيميل"), db_index=True)
    # 🧾 بيانات اللي بيجرّب — قبل التجربة (عميل مهتم نكلّمه)
    full_name = models.CharField(_("الاسم"), max_length=120, blank=True)
    phone = models.CharField(_("الموبايل"), max_length=30, blank=True)
    company = models.CharField(_("الشركة"), max_length=150, blank=True)
    shop = models.CharField(_("المحل"), max_length=150, blank=True)
    field = models.CharField(_("المجال"), max_length=120, blank=True)
    city = models.CharField(_("المدينة"), max_length=80, blank=True)
    address = models.CharField(_("العنوان"), max_length=250, blank=True)
    details = models.TextField(_("تفاصيل"), blank=True)
    tester = models.BooleanField(_("تجربة داخلية"), default=False)
    product = models.ForeignKey('RobotProduct', on_delete=models.SET_NULL, null=True, blank=True)
    design = models.ForeignKey(RobotDesign, on_delete=models.SET_NULL, null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    questions = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _("تجربة")
        verbose_name_plural = _("🧪 تجارب موس")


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
    email = models.EmailField(_("الإيميل"), blank=True)
    company = models.CharField(_("الشركة"), max_length=150, blank=True)
    country = models.CharField(_("الدولة"), max_length=60, blank=True)
    city = models.CharField(_("المدينة"), max_length=80, blank=True)
    quantity = models.PositiveIntegerField(_("الكمية"), default=1)
    notes = models.TextField(_("ملاحظات العميل"), blank=True)
    design = models.ForeignKey(RobotDesign, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='orders', verbose_name=_("الديزاين"))
    addons = models.CharField(_("الإضافات"), max_length=120, blank=True)
    hardware_egp = models.DecimalField(_("سعر الروبوت والديزاين (ج.م)"), max_digits=12, decimal_places=2,
                                       default=Decimal('0'))
    monthly_egp = models.DecimalField(_("الاشتراك الشهري (ج.م)"), max_digits=10, decimal_places=2, default=Decimal('0'))
    admin_note = models.TextField(_("ملاحظاتك"), blank=True)
    amount_egp = models.DecimalField(_("المطلوب دفعه (ج.م)"), max_digits=12, decimal_places=2, default=Decimal('0'))
    paid_egp = models.DecimalField(_("المدفوع (ج.م)"), max_digits=12, decimal_places=2, default=Decimal('0'))
    paymob_order_id = models.CharField(max_length=40, blank=True, db_index=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = _("طلب روبوت")
        verbose_name_plural = _("📦 طلبات الروبوتات")

    def __str__(self):
        return f'{self.get_kind_display()} — {self.product} — {self.full_name}'

    @property
    def phone_intl(self):
        d = re.sub(r'\D', '', self.phone or '')
        return '2' + d if d.startswith('01') else d


class MoussBrain(models.Model):
    """🧠 مخ موس المركزي — من السوبر أدمن لكل الروبوتات في كل الشركات (robot/hq.py بيقراه).

    تعليمات الإدارة بتتضاف لمخ كل روبوت، والموديل وحجم الامتحان من هنا، و«موس سفيرنا»: روبوت صاحب المنصة
    لما يتقدّم في أي شركة بيعرّف نفسه وبيعرض Mouss Tec وباقاتها وبياخد بيانات المهتمين (robot/ambassador.py).
    """
    instructions = models.TextField(_("تعليمات الإدارة لكل الروبوتات"), blank=True,
                                    help_text=_("بتتضاف لمخ كل روبوت في كل شركة: عروض، سياسات، حاجات ميقولهاش"))
    agent_model = models.CharField(_("موديل المخ"), max_length=60, blank=True,
                                   help_text=_("فاضي = الافتراضي (أقوى Gemini Flash شغال)"))
    live_model = models.CharField(_("موديل جيميناي لايف"), max_length=60, blank=True)
    live_voice = models.CharField(_("صوت جيميناي لايف"), max_length=30, blank=True)
    exam_size = models.PositiveSmallIntegerField(_("جمل الامتحان كل ليلة لكل شركة"), default=60)
    ambassador = models.BooleanField(_("«موس سفيرنا» شغال"), default=True)
    ambassador_schema = models.CharField(_("شركة روبوت السفير (schema)"), max_length=63, blank=True,
                                         help_text=_("فاضي = المحل التجريبي بتاع «جرّب موس»"))
    pitch = models.TextField(_("كلام السفير عن Mouss Tec"), blank=True,
                             help_text=_("عروض الشهر، مميزات تحب يركّز عليها، أي حاجة يقولها وهو بيقدّم الشركة"))
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("مخ موس المركزي")
        verbose_name_plural = _("🧠 مخ موس المركزي")

    def __str__(self):
        return 'Mouss HQ brain'

    @classmethod
    def get(cls):
        return cls.objects.order_by('pk').first() or cls.objects.create()


class TenantBrain(models.Model):
    """🏢 مخ شركة بعينها من السوبر أدمن: تقفله أو تفتحه، وكل مفتاح (فاضي = زي الإعداد العام)، وتعليماتها."""
    tenant = models.OneToOneField('clients.Client', on_delete=models.CASCADE, related_name='mouss_brain',
                                  verbose_name=_("الشركة"))
    brain_on = models.BooleanField(_("المخ شغال"), default=True)
    smart_hearing = models.BooleanField(_("السمع الذكي"), null=True, blank=True)
    live = models.BooleanField(_("جيميناي لايف"), null=True, blank=True)
    alerts = models.BooleanField(_("التنبيهات كل ساعة"), null=True, blank=True)
    learn = models.BooleanField(_("التعلم من جيميناي لايف"), null=True, blank=True)
    instructions = models.TextField(_("تعليمات خاصة بالشركة دي"), blank=True)
    note = models.CharField(_("ملاحظة"), max_length=200, blank=True)
    updated_by = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("مخ شركة")
        verbose_name_plural = _("🏢 مخ كل شركة")

    def __str__(self):
        return f'{self.tenant} — brain'
