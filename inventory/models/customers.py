from django.db import models, transaction, connection
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from simple_history.models import HistoricalRecords
from django.utils.translation import gettext_lazy as _
from decimal import Decimal
from datetime import timedelta
from django.contrib.auth.models import User
from django.db.models import F, Sum, Q, ExpressionWrapper, DecimalField

import uuid
import logging

logger = logging.getLogger('mouss_tec_core')

# Customers, vehicles, fleet contracts.

from .organization import *  # noqa: F401, F403

# 🚶 «عميل نقدي» المشترك — كل بيع من غير رقم موبايل بيتسجّل على الصف ده.
WALK_IN_PHONE = "0000000000"


class Customer(models.Model):
    name = models.CharField(max_length=200, verbose_name=_("اسم العميل أو الشركة"))
    phone = models.CharField(max_length=20, unique=True, verbose_name=_("رقم الهاتف"))
    is_b2b_company = models.BooleanField(default=False, verbose_name=_("حساب شركة (B2B Fleet)")) 
    tax_id = models.CharField(max_length=50, blank=True, null=True, verbose_name=_("الرقم الضريبي"))
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0.00, verbose_name=_("الرصيد / المديونية"))
    loyalty_points = models.IntegerField(default=0, verbose_name=_("نقاط الولاء"))
    # 💳 حد الائتمان (0 = من غير حد) — البيع الآجل اللي يعدّي بالمديونية الحد بيترفض.
    credit_limit = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, verbose_name=_("حد الائتمان"),
        help_text=_("أقصى مديونية مسموحة على العميل. صفر = من غير حد."))
    # 🧾 عنوان العميل الشركة — مطلوب في الفاتورة الإلكترونية (ETA) لما يكون ليه رقم ضريبي
    eta_governate = models.CharField(max_length=100, blank=True, default='', verbose_name=_("المحافظة"))
    eta_region_city = models.CharField(max_length=100, blank=True, default='', verbose_name=_("المدينة / الحي"))
    eta_street = models.CharField(max_length=200, blank=True, default='', verbose_name=_("الشارع"))
    eta_building_number = models.CharField(max_length=50, blank=True, default='', verbose_name=_("رقم المبنى"))
    national_id = models.CharField(max_length=20, blank=True, default='', verbose_name=_("الرقم القومي"),
                                   help_text=_("مطلوب في الفاتورة الإلكترونية للأفراد لو الفاتورة ٥٠ ألف أو أكتر"))
    date_added = models.DateTimeField(auto_now_add=True)

    def credit_limit_error(self, extra_due):
        """رسالة لو البيع الآجل ده (extra_due) هيعدّي بالمديونية حد الائتمان، وإلا None."""
        from decimal import Decimal
        limit = self.credit_limit or Decimal('0')
        if limit <= 0 or not extra_due or extra_due <= 0:
            return None
        current = type(self).objects.filter(pk=self.pk).values_list('balance', flat=True).first() or Decimal('0')
        if current + extra_due <= limit:
            return None
        return (f"العميل «{self.name}» هيعدّي حد الائتمان: المديونية {current:,.2f} + الآجل ده "
                f"{extra_due:,.2f} والحد {limit:,.2f}. حصّل دفعة أو ارفع الحد الأول.")

    @property
    def vip_tier(self):
        if self.is_b2b_company: return "🏢 حساب شركة"
        # Defensive: loyalty_points may be a CombinedExpression (F()) right after
        # save() with F() updates — refresh from DB if so to get the real int.
        pts = self.loyalty_points
        try:
            pts = int(pts)
        except (TypeError, ValueError):
            try:
                self.refresh_from_db(fields=['loyalty_points'])
                pts = int(self.loyalty_points)
            except Exception:
                return "🥉 عادي"
        if pts > 5000: return "💎 VIP"
        elif pts > 2000: return "🥇 ذهبي"
        elif pts > 500: return "🥈 فضي"
        return "🥉 عادي"

    class Meta:
        verbose_name = _("عميل / شركة")
        verbose_name_plural = _("سجل العملاء والشركات (CRM)")

    @staticmethod
    def normalize_phone(raw):
        """Apply the same phone normalization that .save() uses, so callers
        that want to look up a record by phone get the same form that's
        actually stored. Without this, code that does
        ``Customer.objects.get_or_create(phone=raw)`` misses the existing row
        and crashes on the UNIQUE constraint.
        """
        if not raw:
            return raw
        import re as _re
        phone = _re.sub(r'[\s\-\(\)]+', '', str(raw))
        if phone.startswith('00'):
            phone = '+' + phone[2:]
        elif phone.startswith('0') and not phone.startswith('+'):
            # 🐛 [FIX]: كود دولة المحل مش مصر دايماً — «0501234567» في محل في دبي كان بيتحفظ «+20501234567»
            #    (رقم مصري غلط: واتساب والتنبيهات بتروح لحد تاني). مصر: «+2» + الرقم زي الأول بالظبط.
            #    «عميل نقدي» (أصفار) بيفضل على صيغته القديمة في كل البلاد عشان يتلاقي.
            code = Customer._local_code()
            phone = ('+2' + phone) if code == '+20' or not phone.strip('0') else code + phone[1:]
        return phone

    @staticmethod
    def _local_code():
        """+20 / +971 …: the shop's own country (Client.country ⇒ erp_core.localization)."""
        from erp_core.localization import country_config, resolve_tenant_localization

        try:
            country = resolve_tenant_localization(getattr(connection, 'tenant', None))['country']
        except Exception:
            return '+20'
        return country_config(country).get('phone_code') or '+20'

    @classmethod
    def _legacy_phone(cls, digits):
        """What a local number was saved as before the shop's own code (always «+2…»): still found."""
        return ('+2' + digits) if digits.startswith('0') and cls._local_code() != '+20' else ''

    @classmethod
    def phone_candidates(cls, raw):
        """Every stored form a typed/scanned phone can match ('010…', '+2010…',
        '2010…'). Callers that strip to digits lose the '+' the stored form has."""
        if not raw:
            return []
        raw = str(raw).strip()
        digits = ''.join(ch for ch in raw if ch.isdigit())
        out = []
        for cand in (cls.normalize_phone(raw), cls.normalize_phone(digits),
                     '+' + digits if digits else '', raw, cls._legacy_phone(digits)):
            if cand and cand not in out:
                out.append(cand)
        return out

    @classmethod
    def find_by_phone(cls, raw):
        cands = cls.phone_candidates(raw)
        return cls.objects.filter(phone__in=cands).first() if cands else None

    @classmethod
    def get_or_create_by_phone(cls, raw, defaults=None):
        """get_or_create keyed on the *normalized* phone (the unique column).

        🐛 get_or_create(phone=raw) misses the stored '+2010…' row and the
        create then dies on the UNIQUE constraint — the second walk-in robot
        sale, a returning website customer, …
        """
        found = cls.find_by_phone(raw)
        if found is not None:
            return found, False
        return cls.objects.get_or_create(phone=cls.normalize_phone(str(raw).strip()),
                                         defaults=defaults or {})

    @property
    def is_walk_in(self):
        return self.phone == self.normalize_phone(WALK_IN_PHONE)

    def save(self, *args, **kwargs):
        self.phone = self.normalize_phone(self.phone) if self.phone else self.phone
        super().save(*args, **kwargs)

    def __str__(self): return f"{self.name} - {self.vip_tier}"

class MaintenanceContract(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, limit_choices_to={'is_b2b_company': True}, related_name='contracts')
    contract_code = models.CharField(max_length=50, unique=True, default=uuid.uuid4)
    start_date = models.DateField(default=timezone.now, verbose_name=_("بداية العقد"))
    end_date = models.DateField(verbose_name=_("نهاية العقد"))
    total_value = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_("قيمة العقد السنوية"))
    is_active = models.BooleanField(default=True, verbose_name=_("ساري المفعول"))
    class Meta: verbose_name_plural = _("عقود صيانة الشركات (B2B)")
    def __str__(self): return f"عقد {self.customer.name} - {self.contract_code[:6]}"

class Vehicle(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='vehicles', verbose_name=_("المالك"))
    chassis_number = models.CharField(max_length=17, unique=True, verbose_name=_("رقم الشاسيه (VIN)"))
    car_plate = models.CharField(max_length=20, blank=True, null=True, verbose_name=_("رقم اللوحة"))
    brand = models.CharField(max_length=50, default="BMW", verbose_name=_("ماركة السيارة"))
    model_name = models.CharField(max_length=50, blank=True, null=True, verbose_name=_("الموديل"))
    color = models.CharField(max_length=50, blank=True, null=True, verbose_name=_("لون السيارة"))
    transmission = models.CharField(max_length=20, choices=(('Auto', 'أوتوماتيك'), ('Manual', 'مانيوال')), default='Auto', verbose_name=_("نوع الفتيس"))
    last_mileage = models.IntegerField(default=0, verbose_name=_("آخر قراءة للعداد (كم)"))
    estimated_next_visit = models.DateField(blank=True, null=True, verbose_name=_("موعد الصيانة المتوقع"))
    
    ai_health_score = models.IntegerField(default=100, verbose_name=_("مؤشر صحة المركبة بالـ AI (%)"))
    predicted_failure_notes = models.TextField(blank=True, null=True, verbose_name=_("الأعطال المتوقعة قريباً (AI)"))

    class Meta:
        verbose_name = _("مركبة")
        verbose_name_plural = _("سجل المركبات")
    def __str__(self): return f"{self.car_plate or 'بدون لوحة'} - {self.chassis_number[-6:]}"

class VehicleTelemetryLog(models.Model):
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name='telemetry_logs')
    dtc_codes_found = models.CharField(max_length=255, blank=True, null=True, verbose_name=_("أكواد الأعطال المرصودة"))
    battery_voltage = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True, verbose_name=_("فولتية البطارية"))
    raw_json_data = models.JSONField(blank=True, null=True, verbose_name=_("البيانات الخام من جهاز الفحص"))
    requires_immediate_attention = models.BooleanField(default=False, verbose_name=_("تحذير: عطل حرج يتطلب تدخلاً فورياً"))
    timestamp = models.DateTimeField(auto_now_add=True)
    class Meta: verbose_name_plural = _("سجل الفحوصات الرقمية الحية (IoT)")

