"""🛍️ السوق المفتوح — العميل يعدّل/يلغي طلبه، و«اسأل العميل» (أسئلة الشركات قبل العرض).

اتفصلت من marketplace_core_views عشان الملف مايعدّيش حد الحجم.
"""
from __future__ import annotations

import logging

from django.db import connection, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.csrf import csrf_exempt

from clients.models import Client, ServiceRequest
from ._shared import _marketplace_auth
from .marketplace_core_views import _b2b_buyer_phone, _request_file_error

logger = logging.getLogger('mouss_tec_core')


# ------------------------------------------------------------------
# ✏️ Customer: Edit their own request (only if still pending or open)
# ------------------------------------------------------------------

@csrf_exempt
def marketplace_edit_request(request, request_code):
    """تعديل طلب من صاحبه (فقط لو لسه pending_approval أو open)."""
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)

    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    svc_request = get_object_or_404(ServiceRequest, request_code=request_code, customer=customer)

    if svc_request.status not in ('pending_approval', 'open', 'rejected_by_admin'):
        return JsonResponse({"error": "لا يمكن تعديل الطلب بعد قبول عرض أو انتهاء الطلب"}, status=400)
    for fkey in ('attachment_1', 'attachment_2'):
        f = request.FILES.get(fkey)
        if f and f.size > 5 * 1024 * 1024:
            return JsonResponse({"error": "حجم الصورة أكبر من 5 ميجابايت"}, status=400)
    file_err = _request_file_error(request.FILES.get('attachment_file'))
    if file_err:
        return JsonResponse({"error": file_err}, status=400)

    title = request.POST.get('title', '').strip()
    description = request.POST.get('description', '').strip()
    urgency = request.POST.get('urgency', '').strip()

    if title:
        if len(title) < 5:
            return JsonResponse({"error": "العنوان قصير جداً"}, status=400)
        svc_request.title = title[:300]
    if description:
        if len(description) < 10:
            return JsonResponse({"error": "التفاصيل قصيرة جداً"}, status=400)
        svc_request.description = description[:5000]
    if urgency and urgency in ('normal', 'soon', 'urgent'):
        svc_request.urgency = urgency

    # Handle attachment updates
    if request.FILES.get('attachment_1'):
        svc_request.attachment_1 = request.FILES['attachment_1']
    if request.FILES.get('attachment_2'):
        svc_request.attachment_2 = request.FILES['attachment_2']
    if request.FILES.get('attachment_file'):
        svc_request.attachment_file = request.FILES['attachment_file']

    # If it was already open (approved) or rejected, editing sends it back for
    # (re-)approval — a rejected request can be fixed and resubmitted.
    if svc_request.status in ('open', 'rejected_by_admin'):
        svc_request.status = 'pending_approval'
        svc_request.is_approved = False

    svc_request.save()

    msg = "تم تعديل الطلب بنجاح."
    if svc_request.status == 'pending_approval':
        msg += " سيتم مراجعته مرة أخرى من الإدارة."

    return JsonResponse({"status": "success", "message": msg})


# ------------------------------------------------------------------
# 🚫 Customer: Cancel their own request
# ------------------------------------------------------------------

@csrf_exempt
def marketplace_cancel_request(request, request_code):
    """إلغاء طلب من صاحبه — قبل ما يقبل أي عرض.

    🐛 [FIX]: حالة «ملغي بواسطة العميل» كانت موجودة في الموديل بس مفيش أي طريقة
       للعميل يلغي طلب — الطلب كان بيفضل ظاهر للتجار وبيستقبل عروض لحد ما ينتهي،
       وبياكل من حد الـ ١٠ طلبات المفتوحة.
    """
    customer = _marketplace_auth(request)
    if not customer:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)

    with transaction.atomic():
        svc_request = get_object_or_404(
            ServiceRequest.objects.select_for_update(), request_code=request_code, customer=customer,
        )
        if svc_request.status not in ('pending_approval', 'open', 'reviewing', 'rejected_by_admin'):
            return JsonResponse({"error": "مينفعش تلغي الطلب بعد قبول عرض أو انتهائه"}, status=400)
        svc_request.status = 'cancelled'
        svc_request.save(update_fields=['status'])
        svc_request.offers.filter(status='pending').update(status='rejected')

    return JsonResponse({"status": "success", "message": "تم إلغاء الطلب."})


# ------------------------------------------------------------------
# ❓ «اسأل العميل» قبل تقديم العرض
# ------------------------------------------------------------------

def marketplace_merchant_ask(request, request_code):
    """شركة السيستم تسأل العميل عن تفاصيل الطلب (JSON — من فيد السوق المفتوح)."""
    from clients.services.request_questions import QuestionError, ask
    if not request.user.is_authenticated:
        return JsonResponse({"error": "يجب تسجيل الدخول"}, status=401)
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)
    try:
        tenant = Client.objects.get(schema_name=connection.schema_name)
    except Client.DoesNotExist:
        return JsonResponse({"error": "مستأجر غير صالح"}, status=400)
    svc_request = get_object_or_404(ServiceRequest.objects.select_related('customer'), request_code=request_code)
    if svc_request.sector != tenant.industry:
        return JsonResponse({"error": "هذا الطلب ليس في قطاعك"}, status=403)
    if svc_request.customer.phone == _b2b_buyer_phone(tenant):
        return JsonResponse({"error": "ده طلبك"}, status=400)
    try:
        q = ask(svc_request, request.POST.get('question', ''), merchant=tenant)
    except QuestionError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"status": "success", "question": q.question,
                         "message": "سؤالك وصل للعميل على الإيميل وفي لوحته — هيوصلك إيميل لما يرد."})


def marketplace_answer_question(request, question_id):
    """العميل يرد على سؤال شركة من صفحة طلبه."""
    from clients.models import RequestQuestion
    from clients.services.request_questions import QuestionError, answer
    customer = _marketplace_auth(request)
    if not customer:
        return redirect('/marketplace/')
    if request.method != 'POST':
        return JsonResponse({"error": "POST only"}, status=405)
    q = get_object_or_404(RequestQuestion.objects.select_related('service_request', 'merchant', 'seller'),
                          pk=question_id, service_request__customer=customer)
    code = q.service_request.request_code
    try:
        answer(q, customer, request.POST.get('answer', ''))
    except QuestionError:
        return redirect(f'/marketplace/request/{code}/?q=short#questions')
    return redirect(f'/marketplace/request/{code}/?q=sent#questions')
