"""فورمات السوبر أدمن لمتجر الروبوتات."""
import re

from django import forms

from .models import (SECTIONS, RobotAddon, RobotAudience, RobotCapability, RobotDesign, RobotEntitlement, RobotFAQ,
                     RobotOrder, RobotProduct, RobotStoreSettings, RobotTestimonial, contrast, luminance, youtube_id)


def _youtube_only(url):
    if url and not youtube_id(url):
        raise forms.ValidationError('ده مش لينك يوتيوب — انسخ لينك الفيديو من يوتيوب (عادي أو Shorts).')
    return url


class _Bilingual(forms.ModelForm):
    """كل حقل ‎_en‎ بياخد نفس عنوان الحقل العربي + «(English)» وبيتكتب من الشمال لليمين."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for name, f in self.fields.items():
            if name.endswith('_en') and name[:-3] in self.fields:
                f.label = f'{self.fields[name[:-3]].label} (English)'
                f.widget.attrs['dir'] = 'ltr'
            if isinstance(f.widget, forms.Textarea):
                f.widget.attrs.setdefault('rows', 3)


class ProductForm(_Bilingual):
    class Meta:
        model = RobotProduct
        fields = ['name', 'name_en', 'slug', 'tagline', 'tagline_en', 'badge', 'badge_en',
                  'form_factor', 'accent', 'status', 'billing', 'price_egp', 'deposit_egp',
                  'description', 'description_en', 'features', 'features_en', 'specs', 'specs_en',
                  'demo_lines', 'demo_lines_en', 'capabilities', 'hero_image', 'video_url',
                  'is_featured', 'is_active', 'sort_order', 'monthly_egp', 'has_builder']
        widgets = {'capabilities': forms.CheckboxSelectMultiple, 'accent': forms.RadioSelect}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['slug'].help_text = 'اللينك: mousstec.com/robots/<slug>/ — حروف إنجليزي وشرط بس'
        self.fields['capabilities'].queryset = RobotCapability.objects.all()

    def clean_slug(self):
        slug = self.cleaned_data['slug']
        if slug in ('try', 'order'):
            raise forms.ValidationError('الاسم ده محجوز في اللينكات — اختار غيره.')
        return slug


DESIGN_FIELDS = ['primary_color', 'brand_color', 'bg_color', 'font', 'corners', 'section_order']


class SettingsForm(_Bilingual):
    class Meta:
        model = RobotStoreSettings
        exclude = ['updated_at'] + DESIGN_FIELDS

    def clean_video_url(self):
        return _youtube_only(self.cleaned_data.get('video_url'))

    def clean_calc_months(self):
        n = self.cleaned_data.get('calc_months') or 0
        if not 1 <= n <= 120:
            raise forms.ValidationError('اكتب عدد شهور من ١ لـ ١٢٠.')
        return n


_HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')


class DesignForm(forms.ModelForm):
    """🎨 الديزاين — بيرفض الألوان اللي تخلّي الكلام مش مقروء."""

    class Meta:
        model = RobotStoreSettings
        fields = DESIGN_FIELDS
        widgets = {'font': forms.RadioSelect, 'corners': forms.RadioSelect, 'section_order': forms.HiddenInput}

    def _hex(self, name):
        v = (self.cleaned_data.get(name) or '').strip().upper()
        if not _HEX.match(v):
            raise forms.ValidationError('اكتب اللون بالشكل ده: ‎#1E2A57')
        return v

    def clean_primary_color(self):
        return self._hex('primary_color')

    def clean_brand_color(self):
        return self._hex('brand_color')

    def clean_bg_color(self):
        return self._hex('bg_color')

    def clean_section_order(self):
        known = [k for k, _l in SECTIONS]
        order = [k for k in (self.cleaned_data.get('section_order') or '').split(',') if k in known]
        return ','.join(dict.fromkeys(order + known))

    def clean(self):
        d = super().clean()
        ink, brand, bg = d.get('primary_color'), d.get('brand_color'), d.get('bg_color')
        if not (ink and brand and bg):
            return d
        if luminance(bg) < 0.6:
            self.add_error('bg_color', 'الخلفية لازم تبقى فاتحة — الكروت بيضا والكلام غامق.')
        elif contrast(ink, bg) < 4.5:
            self.add_error('primary_color', 'اللون الأساسي فاتح قوي على الخلفية — الكلام مش هيتقري. اختار أغمق.')
        if contrast(ink, '#FFFFFF') < 4.5:
            self.add_error('primary_color', 'اللون الأساسي فاتح — الكلام الأبيض على الأزرار مش هيتقري. اختار أغمق.')
        if contrast(brand, ink) < 3:
            self.add_error('brand_color', 'لون العلامة قريب من اللون الأساسي — الكلام عليه مش هيبان. اختار أفتح.')
        return d


class CapabilityForm(_Bilingual):
    class Meta:
        model = RobotCapability
        fields = ['name', 'name_en', 'icon', 'sort_order', 'is_active']


class FAQForm(_Bilingual):
    class Meta:
        model = RobotFAQ
        fields = ['question', 'question_en', 'answer', 'answer_en', 'sort_order', 'is_active']


class TestimonialForm(_Bilingual):
    class Meta:
        model = RobotTestimonial
        fields = ['name', 'shop', 'shop_en', 'city', 'quote', 'quote_en', 'photo', 'video_url', 'rating',
                  'sort_order', 'is_active']

    def clean_rating(self):
        r = self.cleaned_data.get('rating') or 0
        if not 1 <= r <= 5:
            raise forms.ValidationError('التقييم من ١ لـ ٥.')
        return r

    def clean_video_url(self):
        return _youtube_only(self.cleaned_data.get('video_url'))


class AudienceForm(_Bilingual):
    class Meta:
        model = RobotAudience
        fields = ['key', 'label', 'hero_title', 'hero_title_en', 'hero_lede', 'hero_lede_en', 'is_active']

    def clean_key(self):
        return (self.cleaned_data.get('key') or '').lower()


class OrderForm(forms.ModelForm):
    class Meta:
        model = RobotOrder
        fields = ['status', 'admin_note']


class AddonForm(_Bilingual):
    class Meta:
        model = RobotAddon
        fields = ['name', 'name_en', 'description', 'description_en', 'icon', 'monthly_egp', 'sort_order', 'is_active']


class RobotDesignForm(_Bilingual):
    class Meta:
        model = RobotDesign
        fields = ['name', 'name_en', 'description', 'description_en', 'image', 'rig', 'head_image', 'price_egp',
                  'accent', 'sort_order', 'is_active']


class EntitlementForm(forms.ModelForm):
    class Meta:
        model = RobotEntitlement
        fields = ['tenant', 'workshop', 'live', 'companion', 'active_until', 'note']
        widgets = {'active_until': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        from django.db.models import Q

        from clients.models import Client
        taken = RobotEntitlement.objects.exclude(pk=self.instance.pk).values_list('tenant_id', flat=True)
        self.fields['tenant'].queryset = (Client.objects.exclude(schema_name='public')
                                          .exclude(Q(pk__in=taken)).order_by('name'))
