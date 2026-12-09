"""📸🚗 منتجات من الصور — صوّر القطع (صورة القطعة وبعدها صورة البارت نمبر لو موجود)،
وارفعهم كلهم مرة واحدة: الروبت يتعرّف على كل صورة، يجمّع صورة القطعة مع صورة الليبل
بتاعها، ويكتب الاسم والعربية والسنة والبارت نمبر، وكل المنتجات «استيراد».

الإنشاء نفسه بيعدّي على `quick_product_create` (نفس قيود الباقة والفرع والمخزون
الافتتاحي والقيد المحاسبي) — الشاشة دي بتحلّل وتجهّز بس.
"""
import uuid

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_POST

from inventory.models import Branch, Product
from inventory.views import _get_branch_for_user, _json_response_safe, tenant_required
from inventory.views.utils import module_required

from .products import _downscale_to_jpeg_b64, _match_product_by_code

_VALID_CATEGORIES = {c[0] for c in Product.PART_CATEGORY_CHOICES}


def new_placeholder_part_number():
    """رقم مؤقت للقطعة اللي ملهاش بارت نمبر (كفر أنتنا، غطا تانك…) — الحقل فريد ومطلوب."""
    return 'IMP-' + uuid.uuid4().hex[:8].upper()


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
def photo_intake(request):
    from inventory.ai_services import _vision_unavailable
    branch = _get_branch_for_user(request.user)
    return render(request, 'inventory/photo_intake.html', {
        'ai_available': not _vision_unavailable(),
        'branch': branch,
        'branches': Branch.objects.all().order_by('name') if branch is None else None,
        'category_choices': Product.PART_CATEGORY_CHOICES,
    })


@login_required(login_url='/login/')
@tenant_required
@module_required('inventory')
@require_POST
def photo_intake_analyze(request):
    """يحلّل صورة واحدة (بتتنده مرة لكل صورة عشان مانعدّيش timeout السيرفر)."""
    from inventory.ai_services import _vision_unavailable, identify_part_photo_ai
    f = request.FILES.get('image')
    if f is None:
        return _json_response_safe({'error': 'مافيش صورة مرفقة'}, status=400)
    if _vision_unavailable():
        return _json_response_safe({'ok': True, 'available': False})
    b64 = _downscale_to_jpeg_b64(f.read())
    if not b64:
        return _json_response_safe({'error': 'تعذّر قراءة الصورة (جرّب JPG)'}, status=400)
    try:
        prev = request.FILES.get('prev')
        prev_b64 = _downscale_to_jpeg_b64(prev.read()) if prev is not None else None
        res = identify_part_photo_ai(b64, prev_b64)
    except Exception:  # noqa: BLE001 — صورة واحدة فشلت ماتوقّفش الباقي
        return _json_response_safe({'ok': True, 'available': True, 'failed': True})
    if res.get('ai_error'):
        return _json_response_safe({'ok': True, 'available': True, 'failed': True})
    if res.get('part_category') not in _VALID_CATEGORIES:
        res['part_category'] = ''
    # لو البارت نمبر متسجّل قبل كده عندنا، نقول عشان مانكرّرش الصنف
    existing = None
    for code in res.get('part_numbers') or []:
        p = _match_product_by_code(code)
        if p is not None:
            existing = {'id': p.id, 'name': p.name, 'part_number': p.part_number}
            break
    res.update({'ok': True, 'available': True, 'existing': existing,
                'placeholder_pn': new_placeholder_part_number()})
    return _json_response_safe(res)
