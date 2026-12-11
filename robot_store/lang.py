"""🌐 لغة صفحة الروبوتات من اللينك: /robots/?lang=ar أو ?lang=en.

🐛 [FIX — إعلانات]: الصفحة كانت بتختار اللغة من إعدادات موبايل الزائر بس. موبايلات كتير في مصر
لغتها إنجليزي، فاللي بيدوس على إعلان عربي كان بيفتح الصفحة إنجليزي. دلوقتي لينك الإعلان يحدد
اللغة، وبتفضل محفوظة (كوكي اللغة العادية) في باقي الصفحات وصفحة الطلب، وزرار «English/عربي»
بيغيّرها عادي بعد كده.
"""
from functools import wraps

from django.conf import settings
from django.utils import translation

CHOICES = ('ar', 'en')


def from_link(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        lang = (request.GET.get('lang') or '').strip().lower()[:2]
        if lang not in CHOICES:
            return view(request, *args, **kwargs)
        translation.activate(lang)
        request.LANGUAGE_CODE = lang
        response = view(request, *args, **kwargs)
        response.set_cookie(
            settings.LANGUAGE_COOKIE_NAME, lang, max_age=settings.LANGUAGE_COOKIE_AGE,
            path=settings.LANGUAGE_COOKIE_PATH, domain=settings.LANGUAGE_COOKIE_DOMAIN,
            secure=settings.LANGUAGE_COOKIE_SECURE, httponly=settings.LANGUAGE_COOKIE_HTTPONLY,
            samesite=settings.LANGUAGE_COOKIE_SAMESITE,
        )
        return response
    return wrapped
