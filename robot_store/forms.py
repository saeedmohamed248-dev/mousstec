"""فورمات السوبر أدمن لمتجر الروبوتات."""
import re

from django import forms

from .models import (SECTIONS, RobotCapability, RobotFAQ, RobotOrder, RobotProduct, RobotStoreSettings,
                     contrast, luminance)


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
                  'is_featured', 'is_active', 'sort_order']
        widgets = {'capabilities': forms.CheckboxSelectMultiple, 'accent': forms.RadioSelect}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields['slug'].help_text = 'اللينك: mousstec.com/robots/<slug>/ — حروف إنجليزي وشرط بس'
        self.fields['capabilities'].queryset = RobotCapability.objects.all()


DESIGN_FIELDS = ['primary_color', 'brand_color', 'bg_color', 'font', 'corners', 'section_order']


class SettingsForm(_Bilingual):
    class Meta:
        model = RobotStoreSettings
        exclude = ['updated_at'] + DESIGN_FIELDS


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


class OrderForm(forms.ModelForm):
    class Meta:
        model = RobotOrder
        fields = ['status', 'admin_note']
