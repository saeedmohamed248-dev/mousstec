"""فورمات السوبر أدمن لمتجر الروبوتات."""
from django import forms

from .models import RobotCapability, RobotFAQ, RobotOrder, RobotProduct, RobotStoreSettings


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


class SettingsForm(_Bilingual):
    class Meta:
        model = RobotStoreSettings
        exclude = ['updated_at']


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
