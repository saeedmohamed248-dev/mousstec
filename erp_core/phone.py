"""📞 مصدر واحد لتحويل أي رقم مخزّن لرقم واتساب صالح.

كان كل مكان في المشروع بيبني لينك `wa.me` بطريقته: واحد بيشيل غير الأرقام،
وواحد بيحط «2» قدام الرقم لو بدأ بصفر، وواحد بيحط «20» ثابت في القالب.
كل واحدة منهم كانت بتفشل في صيغة مختلفة (أرقام عربية ٠١٢، أو 00 في الأول،
أو رقم ١٠ خانات من غير كود الدولة) — فالعميل بياخد لينك واتساب مايفتحش.

دلوقتي كل الأماكن بتنادي من هنا، والفشل بيرجع None بدل لينك مكسور.
"""
from __future__ import annotations

import re

# ٠-٩ (Arabic-Indic) و ۰-۹ (Extended Arabic-Indic / فارسي) ⇒ أرقام إنجليزي.
# مهم: `str.isdigit()` و `re \\d` بيقبلوا الأرقام دي، فكانت بتعدّي كل الفحوصات
# وتوصل للينك زي ما هي.
_DIGIT_MAP = {ord(c): str(i) for i, c in enumerate('٠١٢٣٤٥٦٧٨٩')}
_DIGIT_MAP.update({ord(c): str(i) for i, c in enumerate('۰۱۲۳۴۵۶۷۸۹')})

# كود الدولة لكل سوق (Meta عايزة الرقم بالصيغة الدولية من غير +).
COUNTRY_CODES = {'EG': '20', 'AE': '971', 'SA': '966'}

MIN_DIGITS = 11
MAX_DIGITS = 15


def digits_only(raw) -> str:
    """الأرقام بس: عربي/فارسي بيتحوّلوا إنجليزي، وأي علامة أو مسافة أو + بتتشال."""
    text = str(raw or '').translate(_DIGIT_MAP)
    return re.sub(r'[^0-9]', '', text)


def wa_number(raw, country: str = 'EG') -> str | None:
    """رقم واتساب دولي جاهز للينك (201012345678)، أو None لو الرقم مش صالح.

    القواعد:
    * 01xxxxxxxxx ⇒ 201xxxxxxxxx (الصفر الأول بيتشال ويتحط كود الدولة).
    * 00 في الأول بتتشال (0020100… ⇒ 20100…).
    * رقم ١٠ خانات من غير كود دولة ⇒ كود الدولة + الرقم.
    * اللي بيبدأ بكود الدولة بيفضل زي ما هو.
    * أي حاجة مش 11-15 رقم إنجليزي بعد كده ⇒ None، مش لينك مكسور.
    """
    digits = digits_only(raw)
    if not digits:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    cc = COUNTRY_CODES.get((country or 'EG').upper(), '20')
    if digits.startswith('0'):
        digits = cc + digits[1:]
    elif len(digits) == 10 and not digits.startswith(cc):
        digits = cc + digits
    if MIN_DIGITS <= len(digits) <= MAX_DIGITS:
        return digits
    return None


def wa_link(raw, text: str = '', country: str = 'EG') -> str:
    """لينك wa.me كامل، أو '' لو الرقم مش صالح (عشان القوالب تخفي الزرار بدل ما تعرضه مكسور)."""
    number = wa_number(raw, country=country)
    if not number:
        return ''
    if not text:
        return f'https://wa.me/{number}'
    from urllib.parse import quote
    return f'https://wa.me/{number}?text={quote(text)}'
