"""👥 كشف العملاء المكررين — تحذير، مش منع.

🐛 المشكلة: مفيش أي حاجة بتحذّر لما نفس العميل يتكتب مرتين. في محل واحد
عندنا سجلين لنفس الاسم برقمين مختلفين (واحد 01091111640 والتاني
+20 12 20341370) — والفرق في شكل الرقم هو اللي خلّى التكرار يعدّي.

القاعدة هنا: التطابق على **الرقم المطبَّع** (أرقام دولية بدون مسافات/شرطات)
أو على **الاسم بعد التطبيع** (بدون مسافات زيادة، مش حساس لحالة الحروف).
الدالة بترجّع المرشّحين، واللي بيستدعيها بيقرّر يعرض تحذير ولا لأ —
مفيش أي منع ومفيش أي تعديل على سجل موجود.
"""
from __future__ import annotations

import re

from django.db.models import Q

# أرقام أقل من كده مش أرقام حقيقية — مانطابقش عليها
_MIN_DIGITS = 7


def normalize_phone(raw: str) -> str:
    """أرقام فقط، وبصيغة دولية لو الرقم مصري محلي (01x… ⇒ 201x…)."""
    digits = re.sub(r'\D', '', raw or '')
    if not digits:
        return ''
    if digits.startswith('00'):
        digits = digits[2:]
    if digits.startswith('0') and len(digits) == 11:
        digits = '20' + digits[1:]
    return digits


def normalize_name(raw: str) -> str:
    """مسافات واحدة، بدون أطراف، وحروف صغيرة — «نادر  فصيح » = «نادر فصيح»."""
    return re.sub(r'\s+', ' ', (raw or '').strip()).casefold()


def duplicate_customers(name: str = '', phone: str = '', exclude_pk=None):
    """العملاء اللي يشتبهوا في تكرارهم مع (name, phone) — مرتبين بالأقدم.

    exclude_pk: استبعاد السجل نفسه وقت التعديل.
    """
    from printing.models import PrintCustomer

    conditions = Q(pk__in=[])          # بداية فاضية
    norm_phone = normalize_phone(phone)
    if len(norm_phone) >= _MIN_DIGITS:
        # مقارنة على الأرقام المطبَّعة: بنلف على المرشحين اللي عندهم أرقام
        # (العدد صغير في المحل الواحد) بدل ما نبني دالة قاعدة بيانات.
        candidates = PrintCustomer.objects.exclude(phone='').exclude(phone__isnull=True)
        if exclude_pk:
            candidates = candidates.exclude(pk=exclude_pk)
        same_phone = [c.pk for c in candidates.only('pk', 'phone') if normalize_phone(c.phone) == norm_phone]
        if same_phone:
            conditions |= Q(pk__in=same_phone)

    norm_name = normalize_name(name)
    if norm_name:
        # المقارنة على الاسم المطبَّع لازم تكون في بايثون (مسافات زيادة، حالة
        # الحروف) — عدد عملاء المحل الواحد بالمئات، فده رخيص وآمن.
        named = PrintCustomer.objects.only('pk', 'name')
        if exclude_pk:
            named = named.exclude(pk=exclude_pk)
        same_name = [c.pk for c in named if normalize_name(c.name) == norm_name]
        if same_name:
            conditions |= Q(pk__in=same_name)

    if not (norm_name or len(norm_phone) >= _MIN_DIGITS):
        return PrintCustomer.objects.none()
    return PrintCustomer.objects.filter(conditions).order_by('pk')


def duplicate_warning(matches, *, limit: int = 3) -> str:
    """نص التحذير اللي بيتعرض للشخص — أسماء وأرقام بس، بدون أي تفاصيل تانية."""
    parts = []
    for c in list(matches)[:limit]:
        bits = [c.name]
        if c.phone:
            bits.append(c.phone)
        parts.append(' — '.join(bits))
    return '، '.join(parts)
