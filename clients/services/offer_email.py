"""📧 إيميل «عرض سعر جديد على طلبك» لعميل السوق المفتوح.

العميل كان بيعرف بالعرض بس لو فتح لوحته (إشعار داخلي). دلوقتي بيوصله إيميل فيه
العرض كامل (السعر، المدة، الضمان، تفاصيل الشركة عن العرض) وزرار يفتح الطلب ويقارن ويقبل.
بيانات تواصل الشركة مابتتبعتش — التواصل بيفضل من خلال المنصة لحد قبول العرض.
"""
import logging
import threading

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string

logger = logging.getLogger('mouss_tec_core')


def _base_url():
    return (getattr(settings, 'PRINT_MARKET_BASE_URL', '') or 'https://mousstec.com').rstrip('/')


def build_offer_email(offer):
    req = offer.service_request
    customer = req.customer
    ctx = {
        'customer_name': (customer.full_name or '').split(' ')[0] if getattr(customer, 'full_name', '') else '',
        'req': req, 'offer': offer,
        'url': f'{_base_url()}/marketplace/request/{req.request_code}/',
        'base_url': _base_url(),
    }
    subject = f'💬 عرض سعر جديد على طلبك: {req.title[:60]}'
    text = render_to_string('clients/emails/new_offer.txt', ctx)
    html = render_to_string('clients/emails/new_offer.html', ctx)
    msg = EmailMultiAlternatives(subject, text, None, [customer.email])
    msg.attach_alternative(html, 'text/html')
    return msg


def _send_built(msg, offer_pk):
    try:
        msg.send(fail_silently=False)
    except Exception:
        logger.exception('[MARKETPLACE] offer email failed for offer %s', offer_pk)


def _dispatch(offer_pk, sync):
    """بنبني الرسالة هنا (بعد الحفظ، عدد العروض محدّث) والإرسال بس هو اللي في thread — مفيش داتابيز في الـ thread."""
    from clients.models import TenderOffer
    try:
        offer = TenderOffer.objects.select_related('service_request__customer').get(pk=offer_pk)
        msg = build_offer_email(offer)
    except Exception:
        logger.exception('[MARKETPLACE] offer email build failed for offer %s', offer_pk)
        return
    if sync:
        _send_built(msg, offer_pk)
    else:
        threading.Thread(target=_send_built, args=(msg, offer_pk), daemon=True).start()


def email_customer_new_offer(offer, *, sync=None):
    """يبعت الإيميل بعد ما العرض يتحفظ، والإرسال في الخلفية عشان SMTP مايأخّرش رد الشركة."""
    customer = offer.service_request.customer
    if not customer or not customer.email or (customer.phone or '').startswith('+B2B'):
        return
    if sync is None:
        sync = 'locmem' in getattr(settings, 'EMAIL_BACKEND', '')   # الاختبارات: mail.outbox
    pk = offer.pk
    transaction.on_commit(lambda: _dispatch(pk, sync))
