"""🏠 «عندك محل بالفعل» — التسجيل التاني بنفس الإيميل مايعملش محل تاني.

🐛 المشكلة اللي الملف ده بيقفلها:
    التسجيل كان بيعمل شركة، ولو رجع أي خطأ فيه «already exists» أو
    «unique constraint» كان بيفترض إن ده تعارض في الاسم ويضيف صوفكس عشوائي
    ويعيد المحاولة ١٠ مرات. يعني اللي بيسجّل تاني بنفس الإيميل ماكانش بيتقاله
    «عندك حساب» — كان بيتبني له محل تاني بصوفكس. (٣ إيميلات عندها محلين
    في الداتا الحقيقية، وده اللي كشفه المسح.)

القواعد اللي الملف ده بيلتزم بيها:
    1. الإيميل اللي عنده محل ⇒ مفيش محل تاني، ومفيش لمس للمحل القديم.
    2. الرد على POST واحد هو نفسه بالحرف في الحالتين (clients/signup_neutral.html)،
       فالفورم مايبقاش أداة يعرف بيها حد مين عنده حساب.
    3. اللي بيختلف هو الإيميل، وبيتبعت على العنوان نفسه بس — يعني صاحب
       الإيميل وحده هو اللي يعرف.
    4. اللينك = صفحة دخول المحل، من غير توكن. مفيش مسار اختطاف، ومفيش
       توكن طويل العمر، واللينك مايدخّلش حد غير اللي معاه الباسورد.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger('mouss_tec_core')


def normalize_email(value: str) -> str:
    """نفس تطهير الفورم (clients/forms.py:clean_email) — حروف صغيرة بدون مسافات."""
    return (value or '').strip().lower()


def existing_workspace_for_email(email: str):
    """أقدم محل مسجّل بالإيميل ده، أو None.

    بنختار الأقدم (أقل id) عن قصد: في ٣ إيميلات عندها محلين من الباج القديم،
    والأقدم هو المحل الحقيقي اللي صاحبه اشتغل عليه — والتاني صوفكس اتعمل بالغلط.
    مفيش دمج ومفيش مسح: التاني بيفضل زي ما هو.
    """
    email = normalize_email(email)
    if not email:
        return None
    from django_tenants.utils import get_public_schema_name, schema_context
    from clients.models import Client
    with schema_context(get_public_schema_name()):
        return (
            Client.objects
            .filter(email__iexact=email, is_deleted=False)
            .order_by('id')
            .first()
        )


def workspace_login_url(tenant) -> str:
    """صفحة دخول المحل — نفس الشكل اللي صفحة النجاح كانت بتعرضه (display_url)."""
    base_domain = os.getenv('BASE_DOMAIN', 'mousstec.com')
    slug = (tenant.schema_name or '').replace('_', '-')
    return f"https://{slug}.{base_domain}/login/"


def existing_workspace_email_body(email: str, tenant, login_url: str) -> str:
    """نص الإيميل — دالة مستقلة عشان الاختبارات تقارن النص بالحرف."""
    shop = (getattr(tenant, 'name', '') or '').strip()
    shop_line = f"محلك: {shop}\n" if shop else ''
    return (
        "أهلاً،\n\n"
        "وصلنا طلب تسجيل جديد بالإيميل ده على Mousstec. الإيميل ده عنده حساب "
        "بالفعل، فماعملناش حساب تاني.\n\n"
        f"{shop_line}"
        f"ادخل محلك من هنا:\n{login_url}\n\n"
        f"الإيميل بتاعك: {email}\n"
        "لو نسيت الباسورد، من صفحة الدخول دوس «نسيت كلمة السر؟ استرجع حسابك» "
        "وهيوصلك لينك تعيّن واحد جديد.\n\n"
        "لو مش انت اللي طلبت التسجيل، مفيش حاجة محتاج تعملها — محدش يقدر يدخل "
        "بالحساب ده غيرك.\n\n"
        "تحياتنا،\n"
        "Mousstec"
    )


def send_existing_workspace_email(email: str, tenant) -> bool:
    """بيبعت إيميل واحد على العنوان اللي اتسجّل بيه. True = اتبعت فعلاً."""
    from django.core.mail import EmailMessage

    email = normalize_email(email)
    if not email:
        return False
    login_url = workspace_login_url(tenant)
    msg = EmailMessage(
        subject='محلك على Mousstec موجود بالفعل — رابط الدخول',
        body=existing_workspace_email_body(email, tenant, login_url),
        from_email=None,
        to=[email],
    )
    # العربي محتاج utf-8 صريح — نفس درس email_verification.py
    msg.encoding = 'utf-8'
    try:
        return msg.send(fail_silently=False) == 1
    except Exception as exc:  # noqa: BLE001 — فشل الإرسال مايوقفش الطلب
        logger.error("[SIGNUP REPEAT] sending to %s failed: %s", email, exc)
        return False
