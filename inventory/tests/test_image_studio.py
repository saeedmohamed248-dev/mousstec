"""
🎨 AI Image Studio — tests
=====================================================================
يغطّي:
  • طبقة الخدمة (image_studio): بناء التعليمات، توليد المعاينة، التطبيق،
    الاسترجاع — مع محاكاة (mock) لبوت إزالة الخلفية المحلي (U²-Net) عشان
    الاختبار مايحتاجش onnxruntime ولا ملف الموديل.
  • طبقة الـ views: بوابة الصلاحيات + مسارات generate/apply/revert.

🐛 [FIX]: الاختبارات كانت بتعمل mock لمحرك FLUX.1-Kontext القديم، بس المعاينة
بقت بتتعمل بالبوت المحلي (bg_removal) — فكانت بتفشل على أي جهاز مافيهوش الموديل.
"""
import json
import tempfile
from io import BytesIO

from django.core.files.base import ContentFile
from django.test import RequestFactory, override_settings
from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.auth.middleware import AuthenticationMiddleware
from django.contrib.messages.middleware import MessageMiddleware

from inventory.services import bg_removal
from inventory.services import image_studio as studio
from inventory.views.image_studio import (
    image_studio, image_studio_generate, image_studio_apply, image_studio_revert,
)

from .base import ERPTenantTestCase
from .factories import make_branch, make_employee, make_product


def _png_bytes(color=(200, 30, 30), size=(64, 64)) -> bytes:
    """يولّد بايتات PNG صغيرة حقيقية عبر Pillow (متوفرة في requirements)."""
    from PIL import Image
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


def _fake_process_ok(raw, preset):
    """بديل ناجح للبوت المحلي — يرجّع صورة PNG (بدون موديل)."""
    return _png_bytes(color=(10, 10, 60))


def _fake_process_fail(raw, preset):
    raise RuntimeError('onnx_session_failed')


class _FakeEngine:
    """يبدّل is_available/process في bg_removal طول الاختبار ويرجّعهم بعده."""

    def start(self, process=_fake_process_ok):
        self._orig = (bg_removal.is_available, bg_removal.process)
        bg_removal.is_available = lambda: True
        bg_removal.process = process

    def stop(self):
        bg_removal.is_available, bg_removal.process = self._orig


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ImageStudioServiceTests(ERPTenantTestCase):
    def setUp(self):
        self.branch = make_branch()
        self.product = make_product(part_number='IMG-0001', name='مصباح أمامي')
        self.product.image.save('src.png', ContentFile(_png_bytes()), save=True)
        self._engine = _FakeEngine()
        self._engine.start()

    def tearDown(self):
        self._engine.stop()

    # ── build_instruction ────────────────────────────────────────────
    def test_presets_available(self):
        keys = {p['key'] for p in studio.list_presets()}
        self.assertIn('studio_white', keys)
        self.assertTrue(len(keys) >= 4)

    def test_build_instruction_preset(self):
        ins = studio.build_instruction('studio_white')
        self.assertIn('white', ins.lower())
        self.assertIn('background', ins.lower())

    def test_build_instruction_custom_wraps_keep_subject(self):
        ins = studio.build_instruction('', custom_prompt='خلفية سوداء')
        self.assertIn('خلفية سوداء', ins)
        self.assertIn('Only replace the background', ins)

    def test_build_instruction_empty_returns_none(self):
        self.assertIsNone(studio.build_instruction('nonexistent', ''))

    # ── generate_preview ─────────────────────────────────────────────
    def test_generate_preview_no_image(self):
        p = make_product(part_number='NO-IMG')
        res = studio.generate_preview(p, 'studio_white')
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'no_image')

    def test_generate_preview_ok_saves_under_preview_dir(self):
        res = studio.generate_preview(self.product, 'studio_white')
        self.assertTrue(res['ok'], res)
        self.assertTrue(res['preview_path'].startswith(studio.PREVIEW_DIR))
        from django.core.files.storage import default_storage
        self.assertTrue(default_storage.exists(res['preview_path']))

    def test_generate_preview_provider_failure(self):
        bg_removal.process = _fake_process_fail
        res = studio.generate_preview(self.product, 'studio_white')
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'generation_failed')

    # ── صورة إضافية من المعرض (مش الأساسية) ────────────────────────
    def test_gallery_image_generate_apply_revert(self):
        from django.core.files.storage import default_storage
        from inventory.models import ProductImage
        extra = ProductImage(product=self.product, is_primary=False, sort_order=2)
        extra.image.save('extra.png', ContentFile(_png_bytes(color=(1, 2, 3))), save=False)
        ProductImage.objects.bulk_create([extra])
        extra = ProductImage.objects.get(product=self.product, is_primary=False)
        orig_name = extra.image.name
        primary_before = self.product.image.name

        gen = studio.generate_preview(self.product, 'studio_white', image_id=extra.id)
        self.assertTrue(gen['ok'], gen)
        res = studio.apply_preview(self.product, gen['preview_path'], 'studio_white', image_id=extra.id)
        self.assertTrue(res['ok'], res)
        extra.refresh_from_db()
        self.product.refresh_from_db()
        self.assertNotEqual(extra.image.name, orig_name)
        self.assertEqual(self.product.image.name, primary_before)  # الأساسية ماتلمستش
        self.assertFalse(self.product.image_ai_bg_applied)
        self.assertTrue(default_storage.exists(studio._find_gallery_backup(extra)))

        rev = studio.revert(self.product, image_id=extra.id)
        self.assertTrue(rev['ok'], rev)
        extra.refresh_from_db()
        self.assertTrue(extra.image.name.startswith(studio.GALLERY_BACKUP_DIR))

    # ── apply_preview ────────────────────────────────────────────────
    def test_apply_preview_backs_up_and_applies(self):
        gen = studio.generate_preview(self.product, 'studio_white')
        applied = studio.apply_preview(
            self.product, gen['preview_path'], preset_key='studio_white')
        self.assertTrue(applied['ok'], applied)
        self.product.refresh_from_db()
        self.assertTrue(self.product.image_ai_bg_applied)
        self.assertEqual(self.product.image_ai_bg_preset, 'studio_white')
        self.assertTrue(bool(self.product.image_original_backup))
        # preview file cleaned up after apply
        from django.core.files.storage import default_storage
        self.assertFalse(default_storage.exists(gen['preview_path']))

    def test_apply_preview_rejects_path_outside_preview_dir(self):
        res = studio.apply_preview(self.product, 'products/../../etc/passwd')
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'invalid_preview_path')

    def test_apply_preview_missing_file(self):
        res = studio.apply_preview(
            self.product, studio.PREVIEW_DIR + 'does_not_exist.png')
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'preview_missing')

    # ── revert ───────────────────────────────────────────────────────
    def test_revert_restores_original(self):
        gen = studio.generate_preview(self.product, 'studio_white')
        studio.apply_preview(self.product, gen['preview_path'], 'studio_white')
        self.product.refresh_from_db()
        res = studio.revert(self.product)
        self.assertTrue(res['ok'], res)
        self.product.refresh_from_db()
        self.assertFalse(self.product.image_ai_bg_applied)
        self.assertEqual(self.product.image_ai_bg_preset, '')

    def test_apply_and_revert_sync_primary_gallery_image(self):
        """🐛 [FIX]: الصورة الأساسية في معرض الصور كانت بتفضل القديمة بعد تنظيف الخلفية."""
        from inventory.models import ProductImage
        primary = ProductImage.objects.create(
            product=self.product, image=ContentFile(_png_bytes(), name='g.png'), is_primary=True)
        extra = ProductImage.objects.create(
            product=self.product, image=ContentFile(_png_bytes(), name='g2.png'), sort_order=2)
        extra_name = extra.image.name
        gen = studio.generate_preview(self.product, 'studio_white')
        studio.apply_preview(self.product, gen['preview_path'], 'studio_white')
        self.product.refresh_from_db(); primary.refresh_from_db(); extra.refresh_from_db()
        self.assertEqual(primary.image.name, self.product.image.name)
        self.assertEqual(extra.image.name, extra_name)  # الصور الإضافية ما تتلمسش
        studio.revert(self.product)
        self.product.refresh_from_db(); primary.refresh_from_db()
        self.assertEqual(primary.image.name, self.product.image.name)
        self.assertIn('_restored_', primary.image.name)

    def test_revert_without_backup(self):
        res = studio.revert(self.product)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'no_backup')


def _wire(user, tenant, method='get', path='/', body=None):
    rf = RequestFactory()
    if method == 'post':
        req = rf.post(path, data=json.dumps(body or {}),
                      content_type='application/json')
    else:
        req = rf.get(path)
    SessionMiddleware(lambda r: None).process_request(req)
    req.session.save()
    AuthenticationMiddleware(lambda r: None).process_request(req)
    MessageMiddleware(lambda r: None).process_request(req)
    req.user = user
    req.tenant = tenant
    return req


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ImageStudioViewTests(ERPTenantTestCase):
    def setUp(self):
        self.branch = make_branch()
        self.product = make_product(part_number='V-IMG-1', name='رادياتير')
        self.product.image.save('v.png', ContentFile(_png_bytes()), save=True)
        self._engine = _FakeEngine()
        self._engine.start()

    def tearDown(self):
        self._engine.stop()

    # ── permission gate ──────────────────────────────────────────────
    def test_page_allowed_for_stock_role(self):
        user, _ = make_employee('u_stock', role='stock', branch=self.branch)
        r = image_studio(_wire(user, self.tenant, 'get', '/system/image-studio/'))
        self.assertEqual(r.status_code, 200)

    def test_page_forbidden_for_cashier(self):
        user, _ = make_employee('u_cash', role='cashier', branch=self.branch)
        r = image_studio(_wire(user, self.tenant, 'get', '/system/image-studio/'))
        self.assertEqual(r.status_code, 403)

    # ── فلتر الحالة (لسه/معمولها/من غير صور) ───────────────────────
    def test_status_filter(self):
        user, _ = make_employee('u_filter', role='admin', branch=self.branch)
        done = make_product(part_number='V-IMG-DONE', name='مراية معمولة')
        done.image.save('d.png', ContentFile(_png_bytes()), save=False)
        done.image_ai_bg_applied = True
        done.save()
        make_product(part_number='V-NOIMG', name='كالون من غير صورة')

        def skus(status):
            r = image_studio(_wire(user, self.tenant, 'get', f'/system/image-studio/?status={status}'))
            self.assertEqual(r.status_code, 200)
            return r.content.decode()

        todo = skus('todo')
        self.assertIn('V-IMG-1', todo)
        self.assertNotIn('V-IMG-DONE', todo)
        self.assertNotIn('V-NOIMG', todo)
        d = skus('done')
        self.assertIn('V-IMG-DONE', d)
        self.assertNotIn('V-IMG-1', d)
        noimg = skus('noimg')
        self.assertIn('V-NOIMG', noimg)
        self.assertNotIn('V-IMG-1', noimg)
        self.assertIn('/gallery/', noimg)

    # ── generate → apply → revert happy path ─────────────────────────
    def test_generate_apply_revert_flow(self):
        user, _ = make_employee('u_admin', role='admin', branch=self.branch)

        gen = image_studio_generate(_wire(
            user, self.tenant, 'post', '/system/image-studio/generate/',
            {'product_id': self.product.id, 'preset': 'studio_white'}))
        self.assertEqual(gen.status_code, 200)
        payload = json.loads(gen.content)
        self.assertTrue(payload['preview_path'].startswith(studio.PREVIEW_DIR))

        applied = image_studio_apply(_wire(
            user, self.tenant, 'post', '/system/image-studio/apply/',
            {'product_id': self.product.id, 'preview_path': payload['preview_path'],
             'preset': 'studio_white'}))
        self.assertEqual(applied.status_code, 200)
        self.product.refresh_from_db()
        self.assertTrue(self.product.image_ai_bg_applied)

        reverted = image_studio_revert(_wire(
            user, self.tenant, 'post', '/system/image-studio/revert/',
            {'product_id': self.product.id}))
        self.assertEqual(reverted.status_code, 200)
        self.product.refresh_from_db()
        self.assertFalse(self.product.image_ai_bg_applied)

    def test_generate_unknown_product(self):
        user, _ = make_employee('u_admin2', role='admin', branch=self.branch)
        r = image_studio_generate(_wire(
            user, self.tenant, 'post', '/system/image-studio/generate/',
            {'product_id': 999999, 'preset': 'studio_white'}))
        self.assertEqual(r.status_code, 404)


class BgRemovalCropTests(ERPTenantTestCase):
    """القطعة المتصوّرة من بعيد (صغيرة في الصورة) لازم تتكبّر وتملأ الإطار."""

    def test_small_subject_is_cropped_and_scaled_up(self):
        from PIL import Image
        orig = (bg_removal._get_session, bg_removal._predict_mask)
        try:
            bg_removal._get_session = lambda: None

            def _mask(_session, img):
                m = Image.new('L', img.size, 0)
                w, h = img.size
                m.paste(255, (w // 2 - 20, h // 2 - 10, w // 2 + 20, h // 2 + 10))  # قطعة صغيرة
                m.paste(20, (0, 0, w, 5))  # بواقي خفيفة لازم تتجاهل
                return m
            bg_removal._predict_mask = _mask
            buf = BytesIO()
            Image.new('RGB', (1000, 1000), (90, 90, 90)).save(buf, format='PNG')
            out = Image.open(BytesIO(bg_removal.process(buf.getvalue(), 'studio_white'))).convert('RGB')
        finally:
            bg_removal._get_session, bg_removal._predict_mask = orig
        # لون القطعة (90) لازم يملأ ~٨٢٪ من عرض الإطار
        row = [out.getpixel((x, out.height // 2)) for x in range(out.width)]
        dark = [x for x, px in enumerate(row) if px[0] < 150]
        self.assertGreater(dark[-1] - dark[0], out.width * 0.7)

    def test_background_object_is_dropped(self):
        """عربية ركنة ورا القطعة (جزء منفصل أصغر بكتير) ماتظهرش في النتيجة."""
        from PIL import Image
        m = Image.new('L', (1000, 800), 0)
        m.paste(255, (200, 400, 800, 700))  # القطعة
        m.paste(255, (300, 50, 500, 150))   # حاجة في الخلفية
        out = bg_removal._keep_main_subject(m)
        self.assertEqual(out.getpixel((400, 100)), 0)
        self.assertEqual(out.getpixel((500, 550)), 255)
