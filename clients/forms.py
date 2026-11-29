import re
import logging
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

# تهيئة رادار المراقبة
logger = logging.getLogger('mouss_tec_core')

class TenantSignupForm(forms.Form):
    """
    استمارة تسجيل المؤسسات السحابية (Enterprise Onboarding Form)
    محصنة ضد الروبوتات، موحدة الحقول، ومطابقة لشروط PostgreSQL الصارمة.
    """
    # ==========================================
    # 1. بيانات المؤسسة والنشاط التجاري
    # ==========================================
    company_name = forms.CharField(
        max_length=100,
        label=_("اسم المركز أو الشركة"),
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('مثال: شركة النور')})
    )

    # 🐛 [FIX]: «سيارات» كان مختار افتراضياً — اللي بيسجّل مطبعة ومايضغطش على كارت
    #    «طباعة وتصميم» كان بيتعمله حساب قطع غيار. دلوقتي لازم يختار بنفسه.
    INDUSTRY_BUSINESS_TYPES = {
        'automotive': ('service_center', 'parts_dealer', 'scrap_importer', 'both'),
        'printing': ('print_shop', 'design_studio', 'print_and_design'),
    }

    industry = forms.ChoiceField(
        choices=[
            ('', _('— اختار مجالك —')),
            ('automotive', _('🚗 سيارات — صيانة وقطع غيار')),
            ('printing', _('🎨 طباعة وتصميم جرافيك')),
        ],
        label=_("القطاع"),
        error_messages={'required': _("اختار مجالك الأول: سيارات ولا طباعة وتصميم.")},
        widget=forms.Select(attrs={'class': 'form-control', 'id': 'id_industry'})
    )

    business_type = forms.ChoiceField(
        choices=[
            ('', _('— اختار المجال الأول —')),
            # سيارات
            ('service_center', _('🛠️ مركز صيانة متكامل')),
            ('parts_dealer', _('📦 تاجر قطع غيار (جملة/تجزئة)')),
            ('scrap_importer', _('🪚 مستورد تقطيع وأنصاف')),
            ('both', _('👑 توكيل شامل (صيانة وقطع غيار)')),
            # طباعة
            ('print_shop', _('🖨️ مطبعة (رقمية وأوفست)')),
            ('design_studio', _('🎨 استوديو تصميم جرافيك')),
            ('print_and_design', _('🖨️🎨 مطبعة + تصميم (شامل)')),
        ],
        label=_("نوع النشاط"),
        # 💎 مابقاش في فورم التسجيل (أقل خانات = تسجيل أكتر) — بيتختار جوه السيستم من كارت في الرئيسية
        required=False,
        widget=forms.Select(attrs={'class': 'form-control', 'id': 'id_business_type'})
    )
    # نوع النشاط الافتراضي لحد ما العميل يختار جوه — اللي بيعرض كل أقسام الرئيسية
    DEFAULT_BUSINESS_TYPE = {'automotive': 'both', 'printing': 'print_and_design'}
    
    subdomain = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'alnour', 'dir': 'ltr'}),
        label=_("رابط النظام")
    )

    # ==========================================
    # 2. بيانات المدير المسؤول (Tenant Admin)
    # ==========================================
    full_name = forms.CharField(
        max_length=150, 
        label=_("الاسم بالكامل"), 
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': _('مثال: سعيد محمد')})
    )
    
    email = forms.EmailField(
        label=_("البريد الإلكتروني للإدارة"), 
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'name@example.com'})
    )
    
    phone = forms.CharField(
        max_length=20, 
        label=_("رقم الهاتف (واتساب)"), 
        required=True,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '010XXXXXXXX'})
    )
    
    password = forms.CharField(
        min_length=8, 
        label=_("كلمة المرور للنظام"), 
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': '••••••••'})
    )

    # ==========================================
    # 3. الدرع الأمني (Anti-Bot Honeypot)
    # ==========================================
    # 🚀 ابتكار: حقل مخفي لاصطياد روبوتات الـ Spam دون إزعاج المستخدم الحقيقي
    website_url_honeypot = forms.CharField(
        required=False, 
        widget=forms.HiddenInput(), 
        label=_("اترك هذا الحقل فارغاً")
    )

    # ==========================================
    # 🛡️ محركات الفحص والتطهير (Validation & Normalization)
    # ==========================================
    
    def clean(self):
        data = super().clean()
        industry, business_type = data.get('industry'), data.get('business_type')
        if industry and business_type and business_type not in self.INDUSTRY_BUSINESS_TYPES.get(industry, ()):
            self.add_error('business_type', _("نوع النشاط مش من المجال اللي اخترته."))
        if industry and not business_type:
            data['business_type'] = self.DEFAULT_BUSINESS_TYPE.get(industry, 'both')
            data['business_type_chosen'] = False
        else:
            data['business_type_chosen'] = bool(business_type)
        return data

    def clean_website_url_honeypot(self):
        """مصيدة الروبوتات: إذا تم ملء هذا الحقل، فالمرسل ليس بشراً."""
        honeypot = self.cleaned_data.get('website_url_honeypot')
        if honeypot:
            logger.warning("🚨 [SECURITY]: Bot detected and blocked during SaaS signup.")
            raise ValidationError(_("تم اكتشاف نشاط غير طبيعي. تم رفض التسجيل."))
        return honeypot

    def clean_email(self):
        """تطهير البريد الإلكتروني لمنع ازدواجية الحسابات بسبب الحروف الكبيرة"""
        return self.cleaned_data.get('email', '').strip().lower()

    def clean_phone(self):
        """تجريد رقم الهاتف من المسافات والشرطات لدعم الـ WhatsApp APIs لاحقاً"""
        phone = self.cleaned_data.get('phone', '')
        phone_clean = re.sub(r'[^\d+]', '', phone)
        if len(phone_clean) < 10:
            raise ValidationError(_("🚫 رقم الهاتف غير صالح. يرجى إدخال رقم صحيح."))
        return phone_clean

    def clean_password(self):
        """درع حماية كلمة السر — يستخدم Django validators الموحّدة.

        🚀 بدل ما نـ duplicate قواعد الـ password في 3 أماكن (signup, recovery,
        change), نستخدم AUTH_PASSWORD_VALIDATORS اللي معرّفة في settings —
        يفحص common passwords, similarity, numeric-only, min_length.
        """
        from django.contrib.auth.password_validation import validate_password
        password = self.cleaned_data.get('password') or ''
        try:
            validate_password(password)
        except ValidationError as e:
            raise ValidationError(' • '.join(e.messages))
        return password

    def clean_subdomain(self):
        """
        المحرك الصارم لفحص الروابط والنطاقات.
        يضمن التوافق التام مع Postgres ويمنع حجز الكلمات السيادية.
        """
        subdomain = self.cleaned_data.get('subdomain', '')
        
        if not subdomain:
            return subdomain # التوليد التلقائي مبرمج ليعمل في الـ views.py في حال تُرك فارغاً
            
        # نفس تطهير الصفحة (لو الـ JS ماشتغلش): مسافة/شرطة سفلية → شرطة
        subdomain = re.sub(r'[\s_]+', '-', subdomain.strip().lower()).strip('-')
        # 🐛 [FIX]: «-» لوحدها (من اسم شركة عربي في نسخة الصفحة القديمة) كانت بترفض الفورم كله —
        #    مفيش رابط فعلي ⇒ نسيبه فاضي والـ view بيعمل رابط تلقائي زي ما العميل ماكتبش حاجة.
        if not subdomain:
            return ''

        # 🚀 ابتكار الحماية لـ PostgreSQL: يجب أن يبدأ بحرف إنجليزي ويُمنع الأرقام في البداية!
        if not re.match(r'^[a-z][a-z0-9-]{2,49}$', subdomain):
            raise ValidationError(_("🚫 الرابط يجب أن يبدأ بحرف إنجليزي، ويحتوي على حروف وأرقام أو شرطة (-) فقط."))
            
        if '--' in subdomain:
            raise ValidationError(_("🚫 لا يمكن أن يحتوي الرابط على شرطتين متتاليتين."))
        
        # حماية كلمات النظام السيادية + PostgreSQL reserved schemas
        protected_terms = [
            'public', 'admin', 'www', 'api', 'secure', 'system', 'localhost',
            'mousstec', 'support', 'billing', 'mail', 'ftp', 'test', 'demo', 'fixit',
            # روابط المنصة نفسها + الدومينات الإقليمية (ae.mousstec.com)
            'app', 'smtp', 'imap', 'cdn', 'static', 'media', 'assets', 'secure-portal',
            'superadmin', 'help', 'docs', 'blog', 'status', 'pay', 'payment', 'login',
            'signup', 'register', 'connect', 'ae', 'eg', 'sa', 'mouss-tec', 'root',
            'mouss-demo',  # محل «جرّب موس» التجريبي (robot_store setup_robot_store)
        ]
        # 🛡️ [FIX]: Also check PostgreSQL reserved schema names after hyphen→underscore conversion
        pg_reserved_schemas = [
            'pg_catalog', 'pg_toast', 'pg_temp', 'information_schema',
        ]
        safe_schema_name = subdomain.replace('-', '_')
        from tenancy.services.schema_template import template_schema_name
        if safe_schema_name == template_schema_name():
            pg_reserved_schemas.append(safe_schema_name)   # قالب الشركات الجديدة
        if subdomain in protected_terms or safe_schema_name in pg_reserved_schemas:
            raise ValidationError(_("هذا الرابط محجوز ككلمة سيادية للنظام، برجاء اختيار اسم آخر."))

        # فحص قاعدة البيانات لمنع التكرار (Zero-Collision)
        import os
        from clients.models import Client, Domain
        base = os.getenv('BASE_DOMAIN', 'mousstec.com')
        if (Client.objects.filter(schema_name=safe_schema_name).exists()
                or Domain.objects.filter(domain=f"{subdomain}.{base}").exists()):
            raise ValidationError(_("هذا الرابط محجوز مسبقاً لمؤسسة أخرى، يرجى اختيار اسم فريد."))
            
        return subdomain