"""
🎨 AI Image Studio — استوديو الخلفيات الذكي لصور المخزون
=====================================================================
أداة تلقائية: أي صورة قطعة اترفعت في المخزون يقدر المستخدم يدوس زرار واحد
ويغيّر خلفيتها بالكامل (استوديو أبيض / معرض فخم / كربون … إلخ) بالذكاء
الاصطناعي — مع الحفاظ الكامل على شكل القطعة نفسها.

المعمارية:
  • المحرّك بوت محلي (U²-Net عبر onnxruntime — inventory/services/bg_removal.py) بيشيل
    الخلفية ويركّب خلفية نظيفة على السيرفر نفسه: من غير أي خدمة خارجية مدفوعة، فالصورة
    مابتتخصمش من رصيد تصاميم AI.
    🐛 [FIX]: التعليق كان لسه بيقول FLUX.1-Kontext عبر Together AI (مدفوع بالصورة) من
    قبل ما المحرّك يتنقل للبوت المحلي — وده كان بيوحي إن كل صورة بتكلّف فلوس.
  • Storage-agnostic: بنبني data-URI من الصورة الأصلية (بعد تصغيرها) عشان
    الخدمة تشتغل سواء الميديا على S3 أو على الـ local filesystem.
  • preview-then-apply: التوليد بيحفظ نسخة معاينة أولاً، والتطبيق منفصل عشان
    المستخدم يشوف النتيجة قبل ما يستبدل صورة القطعة (مع نسخة احتياطية للأصل).

الدوال العامة:
  • list_presets()                         → قائمة الخلفيات الجاهزة (للـ UI)
  • generate_preview(product, preset, ...) → يولّد معاينة ويحفظها مؤقتاً
  • apply_preview(product, preview_path)   → يطبّق المعاينة كصورة القطعة
  • revert(product)                        → يرجّع الصورة الأصلية
"""
from __future__ import annotations

import base64
import logging
import uuid
from io import BytesIO
from typing import Any, Optional

import requests
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

logger = logging.getLogger('mouss_tec_core')

# مجلد المعاينات المؤقتة داخل الـ default_storage. أي تطبيق (apply) لازم يتأكد
# إن الـ path اللي جاي منه العميل تحت المجلد ده — حماية من path injection.
PREVIEW_DIR = 'products/ai_previews/'
ORIGINAL_BACKUP_DIR = 'products/originals/'

# أقصى بُعد للصورة المصدر قبل ما نبعتها كـ data-URI — بيقلل حجم الـ payload
# وبيماشي مقاس مخرجات Kontext (1024²) من غير ما نضيّع تفاصيل القطعة.
_MAX_SOURCE_DIM = 1024
_DOWNLOAD_TIMEOUT = 45


# =====================================================================
# 🎨 الخلفيات الجاهزة (Presets)
# =====================================================================
# كل preset فيه:
#   • label       — الاسم اللي بيظهر للمستخدم (عربي)
#   • icon        — Font Awesome class للـ UI
#   • instruction — تعليمات التعديل بالإنجليزي لموديل Kontext.
#
# 🔑 كل التعليمات مبنية على مبدأ واحد: "سيب القطعة زي ما هي بالظبط، غيّر
# الخلفية بس". ده أهم شرط في كتالوج قطع الغيار — أي تشويه للقطعة نفسها
# يخلّي الصورة عديمة الفائدة تجارياً.
_KEEP_SUBJECT = (
    "Keep the automotive part in the foreground exactly as-is — do not change "
    "its shape, color, text, labels, scratches or any detail. Only replace the "
    "background. Keep the part sharply in focus, centered and well-lit, "
    "professional e-commerce product photography, high detail, realistic shadows."
)

BACKGROUND_PRESETS: dict[str, dict[str, str]] = {
    'studio_white': {
        'label': 'استوديو أبيض نظيف',
        'icon': 'fa-square',
        'instruction': (
            "Replace the background with a pure seamless white studio backdrop "
            "(#ffffff), soft even lighting and a subtle natural contact shadow "
            "under the part. " + _KEEP_SUBJECT
        ),
    },
    'studio_gray': {
        'label': 'تدرّج رمادي احترافي',
        'icon': 'fa-circle-half-stroke',
        'instruction': (
            "Replace the background with a smooth neutral light-gray studio "
            "gradient (top lighter, bottom darker), soft diffused lighting and a "
            "clean reflective floor. " + _KEEP_SUBJECT
        ),
    },
    'showroom': {
        'label': 'أسود فاخر',
        'icon': 'fa-warehouse',
        'instruction': (
            "Place the part on a glossy dark showroom floor with an out-of-focus "
            "luxury car showroom in the background, cinematic ambient lighting and "
            "elegant reflections. " + _KEEP_SUBJECT
        ),
    },
    'carbon': {
        'label': 'كربون / تِك داكن',
        'icon': 'fa-microchip',
        'instruction': (
            "Replace the background with a dark carbon-fiber texture and subtle "
            "blue rim lighting for a high-tech premium performance look. "
            + _KEEP_SUBJECT
        ),
    },
    'workshop': {
        'label': 'بيج دافئ',
        'icon': 'fa-screwdriver-wrench',
        'instruction': (
            "Place the part on a clean professional auto-workshop workbench with a "
            "softly blurred garage background, warm realistic lighting. "
            + _KEEP_SUBJECT
        ),
    },
    'gradient_brand': {
        'label': 'تدرّج أزرق تجاري',
        'icon': 'fa-droplet',
        'instruction': (
            "Replace the background with a smooth modern blue-to-navy gradient, "
            "clean marketing style with a soft glow behind the part. "
            + _KEEP_SUBJECT
        ),
    },
}

DEFAULT_PRESET = 'studio_white'


def list_presets() -> list[dict[str, str]]:
    """قائمة الـ presets جاهزة للـ template/JSON."""
    return [
        {'key': k, 'label': v['label'], 'icon': v['icon']}
        for k, v in BACKGROUND_PRESETS.items()
    ]


def build_instruction(preset_key: str, custom_prompt: str = '') -> Optional[str]:
    """يبني تعليمات التعديل النهائية.

    • preset معروف → تعليماته الجاهزة.
    • custom_prompt (بأي لغة) → بنغلّفه بشرط الحفاظ على القطعة.
    يرجّع None لو مفيش أي مدخل صالح.
    """
    custom_prompt = (custom_prompt or '').strip()
    if custom_prompt:
        return (
            f"Replace the background of this automotive part photo: {custom_prompt}. "
            + _KEEP_SUBJECT
        )
    preset = BACKGROUND_PRESETS.get(preset_key)
    if preset:
        return preset['instruction']
    return None


# =====================================================================
# 🖼️ أدوات الصور المشتركة
# =====================================================================
def _load_pillow():
    """استيراد Pillow بشكل كسول — dependency موجودة أصلاً (pillow في requirements)."""
    from PIL import Image  # noqa: WPS433 (local import: keeps module import cheap)
    return Image


def _read_field_bytes(image_field) -> Optional[bytes]:
    """يقرأ بايتات ImageField بأمان (يشتغل مع local + S3)."""
    if not image_field:
        return None
    try:
        image_field.open('rb')
        try:
            return image_field.read()
        finally:
            image_field.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning('[IMAGE STUDIO] failed reading source image: %s', exc)
        return None


def _to_source_data_uri(raw: bytes) -> Optional[str]:
    """يصغّر الصورة لـ <=1024px ويحوّلها لـ data-URI (JPEG) لإرسالها لـ Kontext."""
    Image = _load_pillow()
    try:
        img = Image.open(BytesIO(raw))
        img = img.convert('RGB')
        img.thumbnail((_MAX_SOURCE_DIM, _MAX_SOURCE_DIM), Image.LANCZOS)
        buf = BytesIO()
        img.save(buf, format='JPEG', quality=90)
        b64 = base64.b64encode(buf.getvalue()).decode('ascii')
        return f'data:image/jpeg;base64,{b64}'
    except Exception as exc:  # noqa: BLE001
        logger.warning('[IMAGE STUDIO] failed encoding source image: %s', exc)
        return None


def _result_to_bytes(result: dict[str, Any]) -> Optional[bytes]:
    """يحوّل ناتج محرك التوليد (url أو b64_json) لبايتات."""
    b64 = result.get('b64_json')
    if b64:
        try:
            return base64.b64decode(b64)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[IMAGE STUDIO] bad b64 result: %s', exc)
            return None
    url = result.get('url')
    if url:
        try:
            resp = requests.get(url, timeout=_DOWNLOAD_TIMEOUT)
            if resp.status_code == 200 and resp.content:
                return resp.content
            logger.warning('[IMAGE STUDIO] result download HTTP %s', resp.status_code)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[IMAGE STUDIO] result download failed: %s', exc)
    return None


# =====================================================================
# 🚀 العمليات العامة
# =====================================================================
def generate_preview(
    product,
    preset_key: str = DEFAULT_PRESET,
    custom_prompt: str = '',
    *,
    use_pro: bool = False,
    image_id=None,
) -> dict[str, Any]:
    """يولّد معاينة بخلفية جديدة ويحفظها مؤقتاً — من غير ما يلمس صورة القطعة.

    Returns dict:
      نجاح: {ok: True, preview_url, preview_path, preset, engine, cost_estimate_egp}
      فشل : {ok: False, error, detail?}
    """
    gallery = _gallery_image(product, image_id)
    source_field = gallery.image if gallery is not None else product.image
    if not source_field:
        return {'ok': False, 'error': 'no_image',
                'detail': 'القطعة ليس لها صورة أصلية للمعالجة.'}

    instruction = build_instruction(preset_key, custom_prompt)
    if not instruction:
        return {'ok': False, 'error': 'no_instruction',
                'detail': 'اختر خلفية جاهزة أو اكتب وصفاً للخلفية المطلوبة.'}

    raw = _read_field_bytes(source_field)
    if not raw:
        return {'ok': False, 'error': 'source_unreadable',
                'detail': 'تعذّر قراءة صورة القطعة الأصلية.'}

    # 🤖 بوت إزالة الخلفية المحلي (بتاعنا) — بدون أي خدمة خارجية ولا مفتاح API.
    # بيشيل خلفية القطعة ويركّبها على خلفية نظيفة حسب الـ preset.
    from . import bg_removal

    if not bg_removal.is_available():
        return {'ok': False, 'error': 'engine_unavailable',
                'detail': ('بوت إزالة الخلفية غير جاهز على الخادم بعد. لازم '
                           'إعادة بناء الحاوية (docker compose build) لتثبيت '
                           'onnxruntime وتنزيل الموديل.')}

    # المحرّك المحلي بيشتغل بالـ presets (خلفيات نظيفة). لو المستخدم كتب وصفاً
    # حراً، بناخد الـ preset المختار وإلا الأبيض الافتراضي (الوصف الحر يحتاج
    # موديل توليدي — مش متاح في البوت المحلي).
    effective_preset = preset_key if preset_key in bg_removal._BACKGROUNDS else DEFAULT_PRESET

    try:
        out_bytes = bg_removal.process(raw, effective_preset)
    except FileNotFoundError as exc:
        logger.warning('[IMAGE STUDIO] model missing: %s', exc)
        return {'ok': False, 'error': 'engine_unavailable',
                'detail': ('موديل إزالة الخلفية غير موجود على الخادم. أعد بناء '
                           'الحاوية (docker compose build).')}
    except Exception as exc:  # noqa: BLE001
        logger.exception('[IMAGE STUDIO] local bg removal failed')
        return {'ok': False, 'error': 'generation_failed',
                'detail': f'فشل معالجة الصورة محلياً: {str(exc)[:150]}'}

    if not out_bytes:
        return {'ok': False, 'error': 'result_unreadable',
                'detail': 'تعذّرت معالجة الصورة. جرّب صورة أوضح للقطعة.'}

    preview_path = f'{PREVIEW_DIR}{product.pk or "new"}_{uuid.uuid4().hex}.png'
    try:
        saved_path = default_storage.save(preview_path, ContentFile(out_bytes))
    except Exception as exc:  # noqa: BLE001 — تخزين المعاينة فشل (صلاحيات/مساحة)
        logger.exception('[IMAGE STUDIO] failed saving preview')
        return {'ok': False, 'error': 'save_failed',
                'detail': f'تعذّر حفظ المعاينة على الخادم: {str(exc)[:150]}'}

    return {
        'ok': True,
        'preview_path': saved_path,
        'preview_url': default_storage.url(saved_path),
        'preset': effective_preset,
        'engine': 'local-u2net',
        'cost_estimate_egp': 0,
    }


GALLERY_BACKUP_DIR = 'products/originals/'


def _gallery_image(product, image_id):
    """صورة من معرض القطعة (غير الأساسية) — None لو مش محددة أو هي الأساسية
    (الأساسية بتمشي على Product.image ونسختها الاحتياطية)."""
    if not image_id:
        return None
    try:
        img = product.images.filter(pk=int(image_id)).first()
    except (TypeError, ValueError):
        return None
    if img is None or img.is_primary or (product.image and img.image.name == product.image.name):
        return None
    return img


def _gallery_backup_path(img) -> str:
    ext = (img.image.name.rsplit('.', 1)[-1] or 'jpg')[:4]
    return f'{GALLERY_BACKUP_DIR}gallery_{img.pk}.{ext}'


def _find_gallery_backup(img):
    for ext in ('jpg', 'jpeg', 'png', 'webp'):
        path = f'{GALLERY_BACKUP_DIR}gallery_{img.pk}.{ext}'
        if default_storage.exists(path):
            return path
    return None


def _sync_primary_gallery(product) -> None:
    """🐛 [FIX]: الاستوديو كان بيغيّر Product.image بس، والصورة الأساسية في معرض الصور
    (ProductImage.is_primary) فضلت القديمة — فصفحة تعديل القطعة/المعرض بتعرض الخلفية القديمة.
    update() مباشرة عشان ما نعديش على save() بتاع ProductImage (بيعيد ضغط الصورة)."""
    try:
        product.images.filter(is_primary=True).update(image=product.image.name)
    except Exception:  # noqa: BLE001 — المعرض تكميلي؛ فشله ما يوقفش العملية
        logger.warning('[IMAGE STUDIO] primary gallery sync failed for #%s', product.pk)


def apply_preview(product, preview_path: str, preset_key: str = '', image_id=None) -> dict[str, Any]:
    """يطبّق معاينة سبق توليدها كصورة رسمية للقطعة، مع نسخة احتياطية للأصل.

    يتحقق أن preview_path تحت PREVIEW_DIR (حماية) وأن الملف موجود فعلاً.
    """
    if (not preview_path or not preview_path.startswith(PREVIEW_DIR)
            or '..' in preview_path):
        return {'ok': False, 'error': 'invalid_preview_path',
                'detail': 'مسار المعاينة غير صالح.'}
    if not default_storage.exists(preview_path):
        return {'ok': False, 'error': 'preview_missing',
                'detail': 'انتهت صلاحية المعاينة. أعد التوليد.'}

    preview_bytes = None
    try:
        with default_storage.open(preview_path, 'rb') as fh:
            preview_bytes = fh.read()
    except Exception as exc:  # noqa: BLE001
        logger.warning('[IMAGE STUDIO] preview read failed: %s', exc)
    if not preview_bytes:
        return {'ok': False, 'error': 'preview_unreadable',
                'detail': 'تعذّر قراءة صورة المعاينة.'}

    gallery = _gallery_image(product, image_id)
    if gallery is not None:
        # صورة إضافية في المعرض: نسخة احتياطية للأصل (مرة واحدة) باسم ثابت عشان الاسترجاع
        if not _find_gallery_backup(gallery):
            orig = _read_field_bytes(gallery.image)
            if orig:
                default_storage.save(_gallery_backup_path(gallery), ContentFile(orig))
        saved = default_storage.save(
            f'products/gallery/{product.pk}_bg_{uuid.uuid4().hex}.png', ContentFile(preview_bytes))
        # update() مباشرة عشان save() بتاع ProductImage بيعيد ضغط الصورة
        type(gallery).objects.filter(pk=gallery.pk).update(image=saved)
        try:
            default_storage.delete(preview_path)
        except Exception:  # noqa: BLE001
            pass
        return {'ok': True, 'image_url': default_storage.url(saved)}

    # نسخة احتياطية للأصل — مرة واحدة فقط (أول معالجة). لو اتعمل apply تاني
    # على قطعة معالجة قبل كده، بنحافظ على الأصل الحقيقي الأول.
    if product.image and not product.image_original_backup:
        orig_bytes = _read_field_bytes(product.image)
        if orig_bytes:
            ext = (product.image.name.rsplit('.', 1)[-1] or 'jpg')[:4]
            backup_name = f'{product.pk}_{uuid.uuid4().hex}.{ext}'
            product.image_original_backup.save(
                backup_name, ContentFile(orig_bytes), save=False)

    new_name = f'{product.pk}_bg_{uuid.uuid4().hex}.png'
    product.image.save(new_name, ContentFile(preview_bytes), save=False)
    product.image_ai_bg_applied = True
    product.image_ai_bg_preset = (preset_key or '')[:40]
    product.save(update_fields=[
        'image', 'image_original_backup', 'image_ai_bg_applied',
        'image_ai_bg_preset',
    ])
    _sync_primary_gallery(product)

    # تنظيف ملف المعاينة بعد التطبيق (مش محتاجينه تاني).
    try:
        default_storage.delete(preview_path)
    except Exception:  # noqa: BLE001
        pass

    return {'ok': True, 'image_url': product.image.url}


def revert(product, image_id=None) -> dict[str, Any]:
    """يرجّع الصورة الأصلية المحفوظة قبل معالجة الـ AI."""
    gallery = _gallery_image(product, image_id)
    if gallery is not None:
        backup = _find_gallery_backup(gallery)
        if not backup:
            return {'ok': False, 'error': 'no_backup', 'detail': 'مفيش نسخة أصلية محفوظة للصورة دي.'}
        type(gallery).objects.filter(pk=gallery.pk).update(image=backup)
        return {'ok': True, 'image_url': default_storage.url(backup)}
    if not product.image_original_backup:
        return {'ok': False, 'error': 'no_backup',
                'detail': 'لا توجد نسخة أصلية محفوظة لهذه القطعة.'}

    orig_bytes = _read_field_bytes(product.image_original_backup)
    if not orig_bytes:
        return {'ok': False, 'error': 'backup_unreadable',
                'detail': 'تعذّر قراءة النسخة الأصلية.'}

    ext = (product.image_original_backup.name.rsplit('.', 1)[-1] or 'jpg')[:4]
    restored_name = f'{product.pk}_restored_{uuid.uuid4().hex}.{ext}'
    product.image.save(restored_name, ContentFile(orig_bytes), save=False)
    product.image_ai_bg_applied = False
    product.image_ai_bg_preset = ''
    product.save(update_fields=[
        'image', 'image_ai_bg_applied', 'image_ai_bg_preset',
    ])
    _sync_primary_gallery(product)
    return {'ok': True, 'image_url': product.image.url}
