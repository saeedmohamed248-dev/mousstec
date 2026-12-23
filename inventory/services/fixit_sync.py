# 🔗 مزامنة المخزون مع موقع FixIt الإلكتروني
# Mouss Tec هو مصدر الحقيقة: أي تغيير في المخزون هنا يتبعت للموقع تلقائياً.
#
# التفعيل من متغيرات البيئة (أو settings.py):
#   FIXIT_SYNC_URL    = https://your-site.vercel.app/api/sync
#   FIXIT_SYNC_SECRET = نفس قيمة SYNC_SECRET المضبوطة في Vercel
#   FIXIT_TENANT_SCHEMA = (اختياري) اسم schema الفرع الوحيد اللي يتزامن مع الموقع.
#       لو متحدد، المزامنة التلقائية تشتغل للفرع ده بس — مهم في السيستم
#       متعدد الفروع (multi-tenant) عشان مايتبعتش مخزون باقي الشركات للموقع.
#       فاضي = كل الفروع (السلوك القديم).
import logging
import os
import threading

import requests
from django.conf import settings
from django.db import connection

logger = logging.getLogger('mouss_tec_core')

CONDITION_MAP = {'new': 'new', 'used': 'used', 'core': 'used'}

# 🗂️ خريطة تطابق تصنيف القطعة في موس تك → فئة موقع FixIt (بالأسماء اللي المتجر
#    بيعرفها في KNOWN_CATEGORIES). كده أي قطعة نرفعها تتحط في فئتها الصح بدل ما
#    الموقع يخمّنها من الاسم ويوقّعها في "أخرى".
#    التصنيفات اللي مش محددة هنا (mechanical/other أو فاضي) بنسيبها من غير فئة —
#    فالموقع يستنتج الفئة من اسم القطعة (السلوك الافتراضي).
PART_CATEGORY_TO_FIXIT = {
    'electrical': 'كهرباء وإشعال',
    'engine': 'محرك',
    'brakes': 'فرامل',
    'suspension': 'عفشة وتعليق',
    'cooling': 'تبريد',
    'fuel': 'وقود',
    'filters': 'فلاتر وصيانة',
    'body': 'هيكل وإكسسوارات',
}


def _config():
    url = getattr(settings, 'FIXIT_SYNC_URL', None) or os.environ.get('FIXIT_SYNC_URL')
    secret = getattr(settings, 'FIXIT_SYNC_SECRET', None) or os.environ.get('FIXIT_SYNC_SECRET')
    return (url, secret) if url and secret else (None, None)


def _tenant_allowed():
    """هل الفرع (schema) الحالي مسموح له يتزامن مع الموقع؟

    لو FIXIT_TENANT_SCHEMA متحدد، الفرع ده بس هو اللي يتزامن. فاضي = كل الفروع.
    """
    allowed = getattr(settings, 'FIXIT_TENANT_SCHEMA', None) or os.environ.get('FIXIT_TENANT_SCHEMA')
    if not allowed:
        return True
    try:
        current = connection.schema_name
    except Exception:
        return True
    return current == allowed


def is_configured():
    """الإعداد موجود (URL + secret) بغض النظر عن الفرع."""
    return _config()[0] is not None


def is_enabled():
    """المزامنة شغّالة فعلاً: الإعداد موجود + الفرع الحالي مسموح."""
    return is_configured() and _tenant_allowed()


def _post(payload):
    """يبعت الـ payload للموقع ويرجّع نتيجة {ok, status, error} عشان الزر يقدر
    يبلّغ المستخدم بالحقيقة (نجح؟ اترفض؟ ليه؟) بدل ما يبلع الخطأ بصمت."""
    url, secret = _config()
    if not url:
        return {"ok": False, "status": 0, "error": "الربط مش مضبوط (FIXIT_SYNC_URL/SECRET)"}
    try:
        response = requests.post(
            url,
            json=payload,
            headers={'X-Sync-Secret': secret},
            timeout=8,
        )
        if response.status_code >= 400:
            snippet = (response.text or "")[:200]
            logger.warning("FixIt sync rejected (%s): %s", response.status_code, snippet)
            hint = ""
            if response.status_code in (401, 403):
                hint = " — الأغلب إن FIXIT_SYNC_SECRET في موس تك مش مطابق لـ SYNC_SECRET في الموقع"
            return {"ok": False, "status": response.status_code,
                    "error": f"الموقع رفض الطلب ({response.status_code}){hint}"}
        return {"ok": True, "status": response.status_code, "error": ""}
    except requests.RequestException as exc:
        logger.warning("FixIt sync failed (will not block operation): %s", exc)
        return {"ok": False, "status": 0, "error": f"تعذّر الاتصال بالموقع: {exc}"}


def _post_async(payload):
    """إرسال في خيط منفصل عشان مننتظرش الشبكة جوه عملية الحفظ.

    ⚠️ لازم الـ payload يتبنى بالكامل في الخيط الأساسي قبل ما ننادي دي —
    مفيش أي وصول للـ DB جوه الخيط (عشان سياق الـ tenant/schema يفضل صح)."""
    threading.Thread(target=_post, args=(payload,), daemon=True).start()


def product_branches(product):
    """الفروع اللي القطعة موجودة فيها + كمية ومكان كل فرع.

    الموقع بيستخدم البيانات دي عشان يعرف القطعة بتتشحن من أي فرع
    ويقدر يحسب قيمة الشحن حسب موقع الفرع.
    """
    branches = []
    for inv in product.inventory_set.select_related('branch').all():
        branch = inv.branch
        if not branch:
            continue
        branches.append({
            'id': branch.id,
            'name': branch.name,
            'location': branch.location or '',
            'phone': branch.phone or '',
            'stock': int(inv.quantity or 0),
            'shelf': inv.shelf_location or '',
        })
    # الأكتر مخزوناً الأول — ده الفرع الافتراضي اللي الموقع هيشحن منه
    branches.sort(key=lambda b: b['stock'], reverse=True)
    return branches


def _origin_fields(branches):
    """الفرع الافتراضي للشحن: أعلى فرع فيه مخزون، وإلا أول فرع مسجّل."""
    origin = next((b for b in branches if b['stock'] > 0), None)
    if origin is None and branches:
        origin = branches[0]
    if not origin:
        return {'originBranchId': None, 'originBranch': '', 'originLocation': ''}
    return {
        'originBranchId': origin['id'],
        'originBranch': origin['name'],
        'originLocation': origin['location'],
    }


def product_payload(product):
    """تحويل منتج Mouss Tec لصيغة موقع FixIt (المطابقة بالـ part_number = SKU)."""
    models_list = product.chassis_compatibility if isinstance(product.chassis_compatibility, list) else []
    if not models_list and product.car_model:
        models_list = [m.strip() for m in str(product.car_model).replace('،', ',').split(',') if m.strip()]
    oem_refs = product.oem_cross_reference if isinstance(product.oem_cross_reference, list) else []
    image_url = ''
    if product.image:
        try:
            image_url = product.image.url
            site_base = getattr(settings, 'SITE_BASE_URL', '') or os.environ.get('SITE_BASE_URL', '')
            if image_url.startswith('/') and site_base:
                image_url = site_base.rstrip('/') + image_url
        except Exception:
            image_url = ''
    branches = product_branches(product)
    payload = {
        'sku': product.part_number,
        'name': product.name,
        'brand': product.brand or 'BMW',
        'condition': CONDITION_MAP.get(product.condition, 'new'),
        'price': float(product.retail_price or 0),
        'stock': int(product.total_inventory_qty or 0),
        'models': models_list,
        'oem': oem_refs[0] if oem_refs else '',
        'image': image_url,
        # 📝 وصف القطعة الفعلي (اللي اتكتب في موس تك) — لو فاضي بنولّد وصف مختصر
        #    من الاسم/الموديل/السنة عشان الموقع مايبانش فاضي.
        'description': (product.description or '').strip()
                       or f"{product.name} — {product.car_model or ''} {product.car_year or ''}".strip(' —'),
        # 🗂️ فئة القطعة على الموقع (لو معروفة) عشان تتحط في مكانها الصح
        'category': PART_CATEGORY_TO_FIXIT.get(product.part_category or '', ''),
        # 🔢 كل أرقام البارت (الأساسي + الإضافية) — الموقع يعرضها للعميل يختار رقمه
        'partNumbers': product.all_part_numbers,
        # 🏬 توزيع المخزون على الفروع + الفرع الافتراضي للشحن
        'branches': branches,
    }
    payload.update(_origin_fields(branches))
    return payload


def push_stock(product):
    """تحديث كمية منتج واحد على الموقع (يتنادى تلقائياً مع أي حركة مخزون).

    بنبعت كمان توزيع الفروع عشان الموقع يفضل عارف القطعة بتتشحن منين
    حتى لو المخزون اتنقل بين الفروع.
    """
    if not is_enabled():
        return
    branches = product_branches(product)
    item = {
        'sku': product.part_number,
        'stock': int(product.total_inventory_qty or 0),
        'price': float(product.retail_price or 0),
        'branches': branches,
    }
    item.update(_origin_fields(branches))
    _post_async({'action': 'set', 'items': [item]})


def push_product(product):
    """مزامنة منتج واحد بالكامل (اسم/سعر/صورة/فروع) — للمنتجات الجديدة أو المعدّلة.

    بيتنادى من signal حفظ المنتج عشان أي منتج نضيفه أو نعدّله يظهر على
    الموقع تلقائياً من غير ما نستنى أمر المزامنة الكاملة.
    """
    if not is_enabled():
        return
    # الـ payload بيتبنى هنا في الخيط الأساسي (سياق الـ tenant صح)
    payload = {'action': 'upsert', 'items': [product_payload(product)]}
    _post_async(payload)


def return_payload(ret):
    """مرتجع بيع معتمد لفاتورة جاية من الموقع ← بيانات تتبعت للموقع (None لو مش بتاعنا)."""
    import re
    from inventory.services.fixit_inbound import return_id_of
    if not ret.is_return or ret.status != 'posted' or not ret.original_invoice_id:
        return None
    order = re.search(r'\[FixIt (ORD-\d+)\]', ret.original_invoice.notes or '')
    if not order:
        return None
    reason = re.sub(r'^مرتجع فاتورة #\d+( — )?|\[FixIt-RET [^\]]*\]|\n📝.*$', '', ret.notes or '', flags=re.S).strip()
    return {
        'action': 'return', 'order': order.group(1), 'ref': ret.pk, 'rid': return_id_of(ret.notes),
        'items': [{'sku': line.product.part_number, 'qty': int(line.quantity or 0)}
                  for line in ret.items.select_related('product')],
        'amount': float(ret.total_amount or 0), 'refund': float(ret.paid_amount or 0), 'reason': reason[:200],
    }


def _return_key(ret_id):
    return f'fixit_return_sent:{getattr(connection, "schema_name", "")}:{ret_id}'


def push_return(ret):
    """يبعت المرتجع للموقع. اللي وصل بيتعلّم في الكاش، واللي ماوصلش `resend_returns` بيعيده.

    الموقع بيتجاهل نفس رقم المرتجع لو اتبعت تاني، فالإعادة آمنة."""
    from django.core.cache import cache
    payload = return_payload(ret) if is_enabled() else None
    if not payload:
        return
    key = _return_key(ret.pk)

    def _run():
        # 409/404 = الموقع رد إنه مايقدرش يطبّقه (اترجع قبل كده/الطلب مش موجود) ⇒ الإعادة مش هتفيد
        if _post(payload).get('status') in (200, 404, 409):
            cache.set(key, 1, 14 * 86400)
    threading.Thread(target=_run, daemon=True).start()


def resend_returns(days=7):
    """⏰ مع منبّه الـ ٥ دقايق: أي مرتجع معتمد لطلب من الموقع ولسه ماوصلوش."""
    from datetime import timedelta
    from django.core.cache import cache
    from django.utils import timezone
    from inventory.models import SaleInvoice
    if not is_enabled():
        return 0
    rows = (SaleInvoice.objects.filter(is_return=True, status='posted', original_invoice__notes__contains='[FixIt ORD-',
                                       date_created__gte=timezone.now() - timedelta(days=days))
            .select_related('original_invoice').order_by('-pk')[:50])
    late = [r for r in rows if not cache.get(_return_key(r.pk))]
    for ret in late[:10]:
        push_return(ret)
    return len(late)


def push_all_products_async(schema_name, prune=False):
    """شغّل المزامنة الكاملة في خيط خلفي (عشان زر الواجهة يرجّع فوراً).

    لازم نمرّر اسم الـ schema ونعيد الدخول لسياق الفرع جوه الخيط، لأن الخيط
    الجديد بيفقد سياق الـ tenant الحالي (django-tenants بيعتمد على الـ connection
    بتاع الـ thread). كل قراءات الـ DB (المنتجات/الفروع) بتحصل جوه السياق الصح.
    """
    def _run():
        try:
            from django_tenants.utils import schema_context
            with schema_context(schema_name):
                push_all_products(prune=prune)
        except Exception as exc:  # الزر رجّع بالفعل — نسجّل بس ومنكسرش حاجة
            logger.warning("FixIt full sync (async) failed for %s: %s", schema_name, exc)
    threading.Thread(target=_run, daemon=True).start()


def push_all_products(stdout=None, prune=False, branch=None):
    """مزامنة كاملة: رفع/تحديث كل المنتجات النشطة على الموقع دفعة واحدة.

    prune=True → بعد الرفع، نبعت أمر تنضيف بكل الـ SKUs النشطة فالموقع
    يحذف أي منتج مش موجود هنا (زي المنتجات التجريبية/القديمة)، فيبقى
    الموقع مطابق لموس تك بالظبط.
    """
    from inventory.models import Product

    url, _ = _config()
    if not url:
        raise RuntimeError("اضبط FIXIT_SYNC_URL و FIXIT_SYNC_SECRET الأول")

    products = Product.objects.filter(is_active=True)
    # 🏬 [FIX]: «تحديث الموقع الآن» من فرع الإمارات كان بيرفع كل منتجات الشركة (1876) —
    #    دلوقتي لو فيه فرع متحدد بنرفع القطع اللي ليها رصيد في الفرع ده بس. الموقع بيقسم
    #    حسب الرصيد في كل فرع (قطاعي مصر / جملة الإمارات)، فالرفع الجزئي مابيبوّظش الفرع التاني.
    if branch is not None:
        from django.db.models import Exists, OuterRef
        from inventory.models import Inventory
        products = products.filter(Exists(Inventory.objects.filter(
            product=OuterRef('pk'), branch=branch, quantity__gt=0)))
        prune = False   # التنضيف بيمسح من الموقع أي حاجة مش في القائمة — مايتعملش من فرع واحد
    items = [product_payload(p) for p in products.prefetch_related('inventory_set__branch')]
    # عدّاد: كام منتج معاه صورة فعلاً (عشان نبلّغ لو الصور ناقصة)
    with_image = sum(1 for it in items if it.get('image'))
    sent_ok = 0
    failed = 0
    errors: list[str] = []

    def _track(res):
        nonlocal sent_ok, failed
        if res and res.get("ok"):
            sent_ok += 1
        else:
            failed += 1
            if res and res.get("error") and res["error"] not in errors:
                errors.append(res["error"])

    # دفعات من 50 عشان حجم الطلب
    for start in range(0, len(items), 50):
        batch = items[start:start + 50]
        res = _post({'action': 'upsert', 'items': batch})
        _track(res)
        if stdout:
            ok = "✓" if (res and res.get("ok")) else "✗"
            stdout.write(f"  {ok} دفعة {start // 50 + 1} ({len(batch)} منتج)"
                         + ("" if (res and res.get("ok")) else f" — {res.get('error','')}"))
    # 🧹 التنضيف بيتبعت مرة واحدة بعد كل الدفعات (بكل الـ SKUs) عشان الدفعات
    #    المتتالية ما تحذفش منتجات لسه هتتبعت.
    if prune:
        skus = [it['sku'] for it in items if it.get('sku')]
        _post({'action': 'prune', 'skus': skus})
        if stdout:
            stdout.write(f"  🧹 اتبعت أمر تنضيف — الموقع هيسيب {len(skus)} منتج بس (المطابقين لموس تك)")

    return {
        "items": len(items),
        "with_image": with_image,
        "batches_ok": sent_ok,
        "batches_failed": failed,
        "errors": errors,
    }
