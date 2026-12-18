"""🎨 عروض التصميم للجمهور (متجر التصاميم + باقاته + «تصاميم هدية»).

مقفولة افتراضياً بقرار المالك (ديسمبر ٢٠٢٦): اللي عاوز تصميم يكلّمنا على واتساب.
البيانات والمشتريات القديمة زي ما هي، والرصيد المدفوع القديم بيكمّل يشتغل.
ترجع بـ DESIGN_OFFERS_PUBLIC=1 في البيئة (أو override_settings في الاختبارات).
مش في settings.py عشان حد حجم الملف.
"""
from __future__ import annotations

import os

from django.conf import settings


def design_offers_public() -> bool:
    if hasattr(settings, 'DESIGN_OFFERS_PUBLIC'):
        return bool(settings.DESIGN_OFFERS_PUBLIC)
    return os.getenv('DESIGN_OFFERS_PUBLIC', '').strip().lower() in ('1', 'true', 'yes', 'on')
