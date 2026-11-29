"""🤖 تجهيز متجر الروبوتات بعد النشر — بيتشغّل لوحده في deploy/entrypoint.migrate.sh، وآمن يتكرر.

1. المحل التجريبي بتاع «جرّب موس» (mouss-demo): أصناف قطع غيار بأسعار وأرصدة عشان موس يرد منها.
   أول مرة بس بيتعمل وبيتربط في إعدادات المتجر — لو قفلت التجربة بعد كده من السوبر أدمن مابيفتحهاش تاني.
   الحسابات اللي جواه بكلمة سر عشوائية محدش يعرفها: المحل ده للروبوت بس.
2. صور موس الكلاسيك (الصورة الأساسية والمعرض وصورة الديزاين): بتترفع مرة واحدة —
   لو مسحتها من اللوحة مابترجعش مع النشر الجاي.

    python manage.py setup_robot_store
"""
import secrets
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django_tenants.utils import schema_context

DEMO_SUB = 'mouss-demo'
DEMO_SCHEMA = DEMO_SUB.replace('-', '_')
DEMO_NAME = 'محل موس التجريبي'
MEDIA_MARK = 'robots/bundled/mouss-classic-v1.done'
APP = Path(__file__).resolve().parents[2]
RIG_FULL = APP / 'static' / 'robot_store' / 'rigs' / 'mouss-classic' / 'full.webp'
GALLERY = ('gallery-shop.webp', 'gallery-34.webp', 'gallery-side.webp', 'gallery-back.webp', 'gallery-head.webp')

# (رقم القطعة، الاسم، الماركة، الموديلات، سعر البيع، التكلفة، الرصيد) — الصفر مقصود: «خلصانة»
CATALOG = (
    ('MD-OIL-5W30', 'زيت محرك 5W30 فل سينثتك ٤ لتر', 'Castrol', '', '1450', '1050', 30),
    ('MD-OIL-5W40', 'زيت محرك 5W40 ٥ لتر', 'Mobil 1', '', '1650', '1200', 18),
    ('MD-FO-N20', 'فلتر زيت BMW N20', 'MANN', 'BMW F30 F10 X3', '420', '290', 25),
    ('MD-FO-N14', 'فلتر زيت MINI N14 N18', 'MANN', 'MINI R56 R55 R60', '380', '260', 20),
    ('MD-FA-F30', 'فلتر هواء BMW F30', 'MANN', 'BMW F30', '650', '450', 12),
    ('MD-FC-CARB', 'فلتر تكييف كربون', 'Bosch', 'BMW F30 F10', '480', '320', 15),
    ('MD-SP-IRID', 'طقم بوجيهات إيريديوم (٤)', 'NGK', 'BMW MINI', '2200', '1600', 10),
    ('MD-COIL-N20', 'موبينة BMW N20', 'Bosch', 'BMW F30 F10', '2900', '2100', 6),
    ('MD-PAD-F30-F', 'تيل فرامل أمامي BMW F30', 'Brembo', 'BMW F30', '2400', '1700', 8),
    ('MD-PAD-R56-R', 'تيل فرامل خلفي MINI R56', 'ATE', 'MINI R56', '1650', '1150', 7),
    ('MD-DISC-F30-F', 'طنبورة فرامل أمامي BMW F30 (الواحدة)', 'Brembo', 'BMW F30', '3800', '2800', 4),
    ('MD-BATT-80', 'بطارية ٨٠ أمبير AGM', 'Varta', '', '6800', '5600', 5),
    ('MD-WIPER-24', 'طقم مساحات ٢٤ بوصة', 'Bosch', '', '750', '480', 14),
    ('MD-COOL-1L', 'مياه ردياتير (كولانت) لتر', 'BMW', '', '320', '210', 30),
    ('MD-TSTAT-N20', 'ثرموستات BMW N20', 'Wahler', 'BMW F30 F10', '3200', '2400', 3),
    ('MD-WP-N14', 'طلمبة مياه MINI N14', 'Pierburg', 'MINI R56', '4500', '3400', 2),
    ('MD-BELT-N20', 'سير مجموعة BMW N20', 'Contitech', 'BMW F30 F10', '1300', '900', 6),
    ('MD-BULB-H7', 'لمبة H7 (اتنين)', 'Osram', '', '350', '220', 20),
    ('MD-ATF-1L', 'زيت فتيس أوتوماتيك لتر', 'ZF', '', '650', '470', 24),
    ('MD-MOUNT-F30', 'قاعدة موتور يمين BMW F30', 'Lemförder', 'BMW F30', '2700', '1900', 0),
)


class Command(BaseCommand):
    help = "المحل التجريبي بتاع «جرّب موس» + صور موس — مرة واحدة، وآمن يتكرر مع كل نشر"

    def add_arguments(self, parser):
        parser.add_argument('--base-domain', default=getattr(settings, 'BASE_DOMAIN', 'mousstec.com'))

    def handle(self, *args, **o):
        self._demo_shop(o['base_domain'])
        self._media()

    # ── 1. المحل التجريبي ──────────────────────────────────────────────
    def _demo_shop(self, base):
        from clients.models import Client
        from robot_store.models import RobotStoreSettings

        first_time = not Client.objects.filter(schema_name=DEMO_SCHEMA).exists()
        if first_time:
            self.stdout.write(f"🏪 بنعمل {DEMO_NAME} لتجربة موس (أول مرة بس — ممكن ياخد دقيقة)…")
            call_command('seed_demo', base_domain=base, sub=DEMO_SUB, password=secrets.token_urlsafe(24),
                         stdout=self.stdout, stderr=self.stderr)
        # تجربة طويلة جداً: مافيش تذكير «تجربتك بتخلص» ولا قفل تأكيد إيميل
        Client.objects.filter(schema_name=DEMO_SCHEMA).update(
            name=DEMO_NAME, trial_ends_at=timezone.localdate() + timedelta(days=3650),
            email_verify_deadline=None, business_type_confirmed=True)
        with schema_context(DEMO_SCHEMA):
            added = self._catalog()
        if added:
            self.stdout.write(self.style.SUCCESS(f"✅ اتضاف {added} صنف لمحل التجربة"))

        s = RobotStoreSettings.load()
        if first_time and not Client.objects.filter(schema_name=s.demo_schema or '-').exists():
            s.demo_schema, s.demo_enabled = DEMO_SCHEMA, True
            s.save(update_fields=['demo_schema', 'demo_enabled'])
            self.stdout.write(self.style.SUCCESS("✅ «جرّب موس» شغالة على محل التجربة"))
        else:
            self.stdout.write(f"ℹ️ محل التجربة جاهز ({DEMO_SCHEMA}) — التجربة {'شغالة' if s.demo_enabled else 'مقفولة'}")

    @staticmethod
    def _catalog():
        """أصناف قطع غيار عشان موس يرد بالسعر والرصيد — اللي موجود مابيتكررش (ولا بيتغيّر لو عدّلته)."""
        from inventory.models import Branch, Product
        from inventory.services.inventory_service import set_branch_stock

        branch = Branch.objects.order_by('pk').first()
        have = set(Product.objects.filter(part_number__startswith='MD-').values_list('part_number', flat=True))
        added = 0
        with transaction.atomic():
            for part, name, brand, models_, price, cost, qty in CATALOG:
                if part in have:
                    continue
                p = Product.objects.create(
                    part_number=part, name=name, brand=brand, car_model=models_,
                    retail_price=Decimal(price), purchase_price=Decimal(cost))
                if qty and branch is not None:
                    set_branch_stock(p, branch, qty, unit_cost=Decimal(cost),
                                     reference_type='DemoSeed', note='رصيد افتتاحي تجريبي', opening=True)
                added += 1
        return added

    # ── 2. صور موس ─────────────────────────────────────────────────────
    def _media(self):
        from robot_store.models import RobotDesign, RobotImage, RobotProduct

        if default_storage.exists(MEDIA_MARK):
            return
        full = RIG_FULL.read_bytes()
        p = RobotProduct.objects.filter(slug='mouss').first()
        if p is not None:
            if not p.hero_image:
                p.hero_image.save('mouss-classic.webp', ContentFile(full), save=True)
            if not p.images.exists():
                for i, name in enumerate(GALLERY):
                    im = RobotImage(product=p, sort_order=i)
                    im.image.save(f'mouss-{name}', ContentFile((APP / 'bundled' / 'mouss' / name).read_bytes()),
                                  save=True)
        for d in RobotDesign.objects.filter(rig='mouss-classic'):
            if not d.image:
                d.image.save('mouss-classic.webp', ContentFile(full), save=True)
        default_storage.save(MEDIA_MARK, ContentFile(b'1'))
        self.stdout.write(self.style.SUCCESS("🖼️ صور موس اترفعت (الصورة الأساسية + المعرض + الديزاين)"))
