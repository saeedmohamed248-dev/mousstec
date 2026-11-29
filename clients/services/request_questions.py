"""❓ «اسأل العميل» — الشركة تستوضح تفاصيل الطلب قبل ما تقدّم عرض.

- السؤال بيوصل للعميل إشعار في لوحته + إيميل، ويرد من صفحة الطلب.
- الرد بيوصل للي سأل على الإيميل، وبيظهر لكل الشركات تحت الطلب (توضيح عام).
- أرقام التليفون والإيميلات واللينكات بتتشال من السؤال والرد — التواصل بيفضل من خلال المنصة لحد قبول عرض.
"""
import logging
import re
import threading

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger('mouss_tec_core')

MIN_LEN, MAX_LEN = 5, 500
MAX_OPEN_PER_ASKER = 3

_ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(\.[\w-]+)+')
_URL_RE = re.compile(r'(https?://|www\.)\S+', re.I)
_PHONE_RE = re.compile(r'\+?\d[\d\s\-]{7,}\d')


class QuestionError(Exception):
    pass


def redact_contacts(text):
    """يشيل أي رقم موبايل/إيميل/لينك من النص (بالأرقام العربي أو الإنجليزي) ويسيب باقي النص زي ما هو."""
    text = text or ''
    norm = text.translate(_ARABIC_DIGITS)   # نفس الطول حرف بحرف — نكشف على المعيار ونشيل من الأصل
    spans = []
    for rx in (_EMAIL_RE, _URL_RE, _PHONE_RE):
        spans += [m.span() for m in rx.finditer(norm)]
    out, last = [], 0
    for a, b in sorted(spans):
        if a < last:
            a = last
        if a >= b:
            continue
        out += [text[last:a], '[محذوف]']
        last = b
    out.append(text[last:])
    return ''.join(out)


def _clean(text):
    text = (text or '').strip()
    if len(text) < MIN_LEN:
        raise QuestionError('اكتب السؤال بشكل أوضح شوية.')
    return redact_contacts(text[:MAX_LEN])


def _base_url():
    return (getattr(settings, 'PRINT_MARKET_BASE_URL', '') or 'https://mousstec.com').rstrip('/')


def _send_later(subject, to, template, ctx):
    if not to:
        return
    sync = 'locmem' in getattr(settings, 'EMAIL_BACKEND', '')

    def go():
        try:
            msg = EmailMultiAlternatives(subject, render_to_string(template + '.txt', ctx), None, [to])
            msg.attach_alternative(render_to_string(template + '.html', ctx), 'text/html')
            if sync:
                msg.send()
            else:
                threading.Thread(target=msg.send, daemon=True).start()
        except Exception:
            logger.exception('[MARKETPLACE] question email failed (%s)', template)
    transaction.on_commit(go)


def ask(svc_request, text, *, merchant=None, seller=None):
    from clients.models import RequestQuestion
    from clients.views.marketplace_core_views import _notify_customer
    if svc_request.status != 'open' or not svc_request.is_approved or (
            svc_request.expires_at and svc_request.expires_at <= timezone.now()):
        raise QuestionError('الطلب ده قفل.')
    text = _clean(text)
    mine = RequestQuestion.objects.filter(service_request=svc_request, merchant=merchant, seller=seller)
    if mine.filter(answered_at__isnull=True).count() >= MAX_OPEN_PER_ASKER:
        raise QuestionError('عندك 3 أسئلة لسه مستنية رد — استنى العميل يرد الأول.')
    q = RequestQuestion.objects.create(service_request=svc_request, merchant=merchant, seller=seller, question=text)
    url = f'/marketplace/request/{svc_request.request_code}/#questions'
    customer = svc_request.customer
    _notify_customer(customer, title='❓ شركة بتسأل عن طلبك',
                     body=f'«{svc_request.title[:60]}» — {text[:120]}', level='info', icon='fa-circle-question',
                     action_url=url, action_label='رد على السؤال')
    if customer and customer.email and not (customer.phone or '').startswith('+B2B'):
        _send_later(f'❓ شركة بتسأل عن طلبك: {svc_request.title[:60]}', customer.email,
                    'clients/emails/request_question',
                    {'req': svc_request, 'q': q, 'url': _base_url() + url, 'base_url': _base_url(),
                     'customer_name': (customer.full_name or '').split(' ')[0]})
    return q


def answer(q, customer, text):
    req = q.service_request
    if req.customer_id != customer.pk:
        raise QuestionError('مش طلبك.')
    q.answer = _clean(text)
    q.answered_at = timezone.now()
    q.save(update_fields=['answer', 'answered_at'])
    if q.seller_id:
        to, back = q.seller.email, f'/marketplace/seller/requests/?req={req.request_code}#req-{req.request_code}'
    else:
        to, back = getattr(q.merchant, 'email', ''), f'/marketplace/merchant/feed/?req={req.request_code}'
    _send_later(f'💬 العميل رد على سؤالك: {req.title[:60]}', to, 'clients/emails/request_answer',
                {'req': req, 'q': q, 'url': _base_url() + back, 'base_url': _base_url()})
    return q
