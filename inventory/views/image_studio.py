"""
🎨 AI Image Studio — Views (HTTP adapters)
=====================================================================
واجهات استوديو الخلفيات الذكي. الـ views هنا مجرد طبقة HTTP رفيعة بتنادي
inventory.services.image_studio — كل منطق المعالجة في الـ service layer.

الصلاحيات: تسجيل دخول + tenant + دور إداري/مخزن (admin/manager/stock).
"""
from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render
from django.views.decorators.http import require_POST

from ..models import Product
from ..services import image_studio as studio
from .utils import (
    _get_branch_for_user, _json_response_safe, role_required, tenant_required,
)

_STUDIO_ROLES = ('admin', 'manager', 'stock')


def _payload(request) -> dict:
    """يقرأ POST body سواء form-encoded أو JSON."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            return json.loads(request.body or b'{}')
        except (ValueError, TypeError):
            return {}
    return request.POST.dict()


@login_required(login_url='/login/')
@tenant_required
@role_required(*_STUDIO_ROLES)
def image_studio(request):
    """صفحة الاستوديو — اختيار قطعة وتغيير خلفيتها بالـ AI."""
    q = (request.GET.get('q') or '').strip()
    # 🎛️ فلتر الحالة: الكل (اللي ليها صور) / لسه ماتعملهاش خلفية / معمولها / من غير صور
    status = (request.GET.get('status') or 'all').strip()
    if status not in ('all', 'todo', 'done', 'noimg'):
        status = 'all'
    active = Product.objects.filter(is_active=True)
    has_img = Q(image__isnull=False) & ~Q(image='')
    counts = {
        'all': active.filter(has_img).count(),
        'todo': active.filter(has_img, image_ai_bg_applied=False).count(),
        'done': active.filter(has_img, image_ai_bg_applied=True).count(),
        'noimg': active.exclude(has_img).count(),
    }
    if status == 'noimg':
        qs = active.exclude(has_img)
    else:
        qs = active.filter(has_img)
        if status == 'todo':
            qs = qs.filter(image_ai_bg_applied=False)
        elif status == 'done':
            qs = qs.filter(image_ai_bg_applied=True)
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(part_number__icontains=q)
            | Q(brand__icontains=q) | Q(car_model__icontains=q)
        )
    qs = qs.order_by('-image_ai_bg_applied', 'name').prefetch_related('images')
    page = Paginator(qs, 24).get_page(request.GET.get('page'))

    focus = None
    # 🐛 [FIX]: من لوج السيرفر — «?product=1,981» (الرقم اتكتب بفاصلة الآلاف) كان بيوقع الصفحة 500.
    focus_id = ''.join(ch for ch in str(request.GET.get('product') or '') if ch.isdigit())
    if focus_id:
        focus = Product.objects.filter(id=int(focus_id)).first()

    return render(request, 'inventory/image_studio.html', {
        'page': page,
        'products': page.object_list,
        'focus': focus,
        'q': q,
        'status': status,
        'counts': counts,
        'presets': studio.list_presets(),
        'branch': _get_branch_for_user(request.user),
    })


@login_required(login_url='/login/')
@tenant_required
@role_required(*_STUDIO_ROLES)
@require_POST
def image_studio_generate(request):
    """يولّد معاينة خلفية جديدة لقطعة (بدون تطبيق)."""
    data = _payload(request)
    product = Product.objects.filter(id=data.get('product_id')).first()
    if product is None:
        return _json_response_safe({'error': 'القطعة غير موجودة.'}, status=404)

    result = studio.generate_preview(
        product,
        preset_key=(data.get('preset') or studio.DEFAULT_PRESET),
        custom_prompt=(data.get('custom_prompt') or ''),
        image_id=data.get('image_id'),
    )
    if not result.get('ok'):
        # أخطاء يفيد المستخدم يعرف سببها (إعداد/مدخلات) نرجّعها 400 عشان الرسالة
        # الواضحة توصله — لأن _json_response_safe بتحجب أي تفاصيل عند 5xx فتتحوّل
        # لـ "حدث خطأ داخلي" ويضيع السبب الحقيقي (زي إن البوت مش مثبّت).
        # كل الأخطاء دي رسالتها مفيدة للمستخدم (سبب واضح: صورة مش متقرية،
        # موديل مش مثبّت، معالجة فشلت...). نرجّعها 400 مش 5xx عشان
        # _json_response_safe ما تحجبش الـ detail وتحوّله لـ "حدث خطأ داخلي".
        _ACTIONABLE = {
            'no_image', 'no_instruction', 'source_unreadable',
            'source_encode_failed', 'engine_unavailable', 'result_unreadable',
            'generation_failed', 'save_failed',
        }
        status = 400 if result.get('error') in _ACTIONABLE else 502
        return _json_response_safe(
            {'error': result.get('detail') or 'فشل توليد الخلفية.'},
            status=status,
        )
    return _json_response_safe(result)


@login_required(login_url='/login/')
@tenant_required
@role_required(*_STUDIO_ROLES)
@require_POST
def image_studio_apply(request):
    """يطبّق المعاينة كصورة رسمية للقطعة (مع نسخة احتياطية للأصل)."""
    data = _payload(request)
    product = Product.objects.filter(id=data.get('product_id')).first()
    if product is None:
        return _json_response_safe({'error': 'القطعة غير موجودة.'}, status=404)

    result = studio.apply_preview(
        product,
        preview_path=(data.get('preview_path') or ''),
        preset_key=(data.get('preset') or ''),
        image_id=data.get('image_id'),
    )
    if not result.get('ok'):
        return _json_response_safe(
            {'error': result.get('detail') or 'فشل تطبيق الصورة.'}, status=400)
    return _json_response_safe(result)


@login_required(login_url='/login/')
@tenant_required
@role_required(*_STUDIO_ROLES)
@require_POST
def image_studio_revert(request):
    """يرجّع الصورة الأصلية المحفوظة قبل معالجة الـ AI."""
    data = _payload(request)
    product = Product.objects.filter(id=data.get('product_id')).first()
    if product is None:
        return _json_response_safe({'error': 'القطعة غير موجودة.'}, status=404)

    result = studio.revert(product, image_id=data.get('image_id'))
    if not result.get('ok'):
        return _json_response_safe(
            {'error': result.get('detail') or 'فشل استرجاع الصورة.'}, status=400)
    return _json_response_safe(result)
