"""
🖨️ موديلات سوق المطابع (public schema — مشتركة بين كل الشركات).

دورة الطلب:
    requested ─(المطبعة تقدّم عرض)→ offered ─(العميل يقبل)→ awaiting_payment
    ─(العميل يرفع إيصال)→ payment_review ─(Mouss Tec تأكّد)→ paid
    ─(المطبعة تسلّم)→ delivered ─(العميل يأكّد الاستلام، أو تلقائي بعد PRINT_MARKET_AUTO_CONFIRM_DAYS)→ completed
    paid أو delivered ─(العميل «عندي مشكلة»)→ disputed ─(Mouss Tec تحكم)→
        للمطبعة: completed (لو اتسلّم) أو يرجع paid (لو لسه ماتسلّمش — المطبعة تكمّل) / للعميل: cancelled (استرداد)
    العميل يرفض العرض ← يرجع requested والمطبعة تقدّم عرض جديد.
    الإلغاء مسموح قبل الدفع بس.

الفلوس: العميل بيدفع لـ Mouss Tec بس (إنستاباي / فودافون كاش) = سعر العرض + رسوم التحويل.
مفيش عمولة. Mouss Tec بتحوّل للمطبعة بعد تأكيد الاستلام.
"""
import os
import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.deconstruct import deconstructible
from django.utils.translation import gettext_lazy as _

IMAGE_EXT = ('png', 'jpg', 'jpeg', 'webp', 'gif')
VIDEO_EXT = ('mp4', 'webm', 'mov', 'm4v')
PROOF_EXT = IMAGE_EXT + VIDEO_EXT + ('pdf',)
ATTACH_EXT = IMAGE_EXT + ('pdf', 'ai', 'psd', 'eps', 'svg', 'zip', 'cdr')
# 🐛 [FIX]: صور الموبايل (آيفون) بتترفع HEIC — كانت بتترفض فالعميل مايعرفش يرفع صوره
ORDER_IMAGE_EXT = IMAGE_EXT + ('heic', 'heif', 'pdf')
LOGO_EXT = IMAGE_EXT + ('heic', 'heif', 'svg', 'pdf', 'ai', 'eps', 'psd', 'cdr')


def _ext(name):
    return (name or '').lower().rsplit('.', 1)[-1] if '.' in (name or '') else ''


@deconstructible
class _rand_path:
    """اسم ملف عشوائي (مش الاسم الأصلي) — الملفات الخاصة مابتتخمّنش."""
    def __init__(self, prefix):
        self.prefix = prefix

    def __call__(self, instance, filename):
        return f'{self.prefix}/{timezone.now():%Y/%m}/{uuid.uuid4().hex}.{_ext(filename) or "bin"}'

    def __eq__(self, other):
        return isinstance(other, _rand_path) and other.prefix == self.prefix


product_image_path = _rand_path('print_market_pub/products')
logo_path = _rand_path('print_market_pub/logos')
attachment_path = _rand_path('print_market/attachments')
order_file_path = _rand_path('print_market/order_files')
proof_path = _rand_path('print_market/proofs')
receipt_path = _rand_path('print_market/receipts')


def _q(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def transfer_fee(amount, method):
    """رسوم التحويل (الحاجة الوحيدة اللي بتتزوّد على السعر) — من الإعدادات."""
    cfg = settings.PRINT_MARKET_TRANSFER_FEES.get(method)
    if cfg is None:
        raise ValidationError(_('طريقة دفع غير صالحة.'))
    amount = Decimal(amount)
    fee = amount * Decimal(str(cfg['pct'])) / Decimal('100')
    fee = max(fee, Decimal(str(cfg['min'])))
    if cfg.get('max'):
        fee = min(fee, Decimal(str(cfg['max'])))
    return _q(fee)


class MarketAccount(models.Model):
    """حساب في السوق — مطبعة (مجاني) أو عميل. الدخول بالإيميل وكلمة سر."""
    ROLE_SHOP, ROLE_CUSTOMER = 'shop', 'customer'
    ROLE_CHOICES = ((ROLE_SHOP, _('مطبعة')), (ROLE_CUSTOMER, _('عميل')))
    PAYOUT_CHOICES = (('instapay', _('إنستاباي')), ('vodafone_cash', _('فودافون كاش')))

    role = models.CharField(max_length=10, choices=ROLE_CHOICES, db_index=True, verbose_name=_('النوع'))
    email = models.EmailField(unique=True, verbose_name=_('الإيميل'))
    password = models.CharField(max_length=128, editable=False)
    name = models.CharField(max_length=120, verbose_name=_('الاسم'))
    city = models.CharField(max_length=60, blank=True, verbose_name=_('المحافظة'))
    # للمطابع بس
    about = models.TextField(blank=True, max_length=1000, verbose_name=_('نبذة عن المطبعة'))
    logo = models.ImageField(upload_to=logo_path, blank=True, verbose_name=_('اللوجو'))
    # بيانات التحويل للمطبعة — بيشوفها صاحب المنصة بس (مابتظهرش للعميل أبداً)
    payout_method = models.CharField(max_length=20, choices=PAYOUT_CHOICES, blank=True,
                                     verbose_name=_('طريقة استلام الفلوس'))
    payout_account = models.CharField(max_length=100, blank=True, verbose_name=_('رقم/عنوان الاستلام'))
    # 📲 واتساب المطبعة — لإشعارات الطلبات من رقم المنصة بس (مابيظهرش للعميل أبداً)
    whatsapp = models.CharField(max_length=20, blank=True, verbose_name=_('واتساب الإشعارات'))
    is_active = models.BooleanField(default=True, verbose_name=_('مفعّل'),
                                    help_text=_('اقفله لو الحساب خالف القواعد.'))
    blocked_attempts = models.PositiveIntegerField(default=0, editable=False,
                                                   verbose_name=_('محاولات بعت وسيلة تواصل'))
    session_key = models.UUIDField(default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('تاريخ التسجيل'))

    class Meta:
        verbose_name = _('حساب في سوق المطابع')
        verbose_name_plural = _('حسابات سوق المطابع')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.get_role_display()})'

    @property
    def is_shop(self):
        return self.role == self.ROLE_SHOP

    def set_password(self, raw):
        self.password = make_password(raw)

    def check_password(self, raw):
        return check_password(raw, self.password)

    def rotate_session(self):
        """يطلّع الحساب من كل الأجهزة (خروج / تغيير كلمة السر)."""
        self.session_key = uuid.uuid4()
        self.save(update_fields=['session_key'])

    # 🗑️ حذف الحساب (شرط Google Play: أي تطبيق فيه تسجيل لازم يتيح حذف الحساب)
    def deletion_blockers(self):
        """الأسباب اللي بتمنع حذف الحساب دلوقتي — فاضية = ينفع يتحذف."""
        reasons = []
        active = MarketOrder.ACTIVE
        if self.orders.filter(status__in=active).exists() or self.shop_orders.filter(status__in=active).exists():
            reasons.append(_('عندك طلبات لسه شغالة — خلّصها أو الغيها الأول.'))
        if self.is_shop and self.shop_orders.filter(status='completed', payout_done_at__isnull=True).exists():
            reasons.append(_('لسه ليك فلوس على المنصة من طلبات مكتملة — هنحوّلهالك الأول.'))
        if any(o.refund_due() for o in self.orders.filter(status='cancelled', refund_done_at__isnull=True)):
            reasons.append(_('لسه ليك فلوس مرتجعة على المنصة — هنرجّعهالك الأول.'))
        return reasons

    def anonymize(self):
        """بيمسح البيانات الشخصية ويقفل الحساب — الطلبات القديمة بتفضل (حسابات وضرايب) باسم «حساب محذوف»."""
        if self.logo:
            self.logo.delete(save=False)
        self.name = str(_('حساب محذوف'))
        self.email = f'deleted-{self.pk}-{uuid.uuid4().hex[:10]}@deleted.invalid'
        self.password = make_password(None)
        self.city = self.about = self.payout_method = self.payout_account = self.whatsapp = ''
        self.is_active = False
        self.session_key = uuid.uuid4()   # يطلّع من كل الأجهزة
        self.save()
        if self.is_shop:
            self.products.update(is_active=False)

    def save(self, *args, **kwargs):
        self.email = (self.email or '').strip().lower()
        super().save(*args, **kwargs)


class MarketProduct(models.Model):
    """منتج بتعرضه المطبعة في السوق."""
    CATEGORY_CHOICES = (
        ('cards', _('كروت شخصية')),
        ('flyers', _('فلايرز وبروشورات')),
        ('banners', _('بنرات ورول أب')),
        ('stickers', _('ستيكرز وليبل')),
        ('packaging', _('علب وتغليف')),
        ('gifts', _('هدايا ومطبوعات دعائية')),
        ('apparel', _('طباعة على الملابس')),
        ('stationery', _('مطبوعات مكتبية')),
        ('other', _('أخرى')),
    )
    shop = models.ForeignKey(MarketAccount, on_delete=models.CASCADE, related_name='products',
                             limit_choices_to={'role': 'shop'}, verbose_name=_('المطبعة'))
    title = models.CharField(max_length=150, verbose_name=_('اسم المنتج'))
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='other',
                                db_index=True, verbose_name=_('القسم'))
    description = models.TextField(blank=True, max_length=2000, verbose_name=_('الوصف'))
    price_from = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                     verbose_name=_('السعر يبدأ من'))
    unit = models.CharField(max_length=40, blank=True, verbose_name=_('الوحدة'),
                            help_text=_('مثال: ١٠٠٠ كارت'))
    image = models.ImageField(upload_to=product_image_path, blank=True, verbose_name=_('الصورة'))
    is_active = models.BooleanField(default=True, db_index=True, verbose_name=_('ظاهر في السوق'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('منتج في سوق المطابع')
        verbose_name_plural = _('منتجات سوق المطابع')
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class MarketOrder(models.Model):
    """طلب عميل لمطبعة — من منتج أو طلب خاص."""
    STATUS_CHOICES = (
        ('requested', _('مستني عرض المطبعة')),
        ('offered', _('وصل عرض — مستني ردّك')),
        ('awaiting_payment', _('مستني الدفع')),
        ('payment_review', _('بنراجع التحويل')),
        ('paid', _('اتدفع — جاري التنفيذ')),
        ('delivered', _('اتسلّم — مستني تأكيد العميل')),
        ('completed', _('مكتمل')),
        ('disputed', _('فيه مشكلة — Mouss Tec بتراجع')),
        ('cancelled', _('ملغي')),
    )
    ACTIVE = ('requested', 'offered', 'awaiting_payment', 'payment_review', 'paid', 'delivered', 'disputed')
    CANCELLABLE = ('requested', 'offered', 'awaiting_payment')

    code = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    customer = models.ForeignKey(MarketAccount, on_delete=models.PROTECT, related_name='orders',
                                 limit_choices_to={'role': 'customer'}, verbose_name=_('العميل'))
    shop = models.ForeignKey(MarketAccount, on_delete=models.PROTECT, related_name='shop_orders',
                             limit_choices_to={'role': 'shop'}, verbose_name=_('المطبعة'))
    product = models.ForeignKey(MarketProduct, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='orders', verbose_name=_('المنتج'))
    title = models.CharField(max_length=150, verbose_name=_('عنوان الطلب'))
    details = models.TextField(max_length=3000, verbose_name=_('التفاصيل'))
    quantity = models.PositiveIntegerField(default=1, verbose_name=_('الكمية'))
    attachment = models.FileField(upload_to=attachment_path, blank=True, verbose_name=_('ملف مرفق'))
    company_name = models.CharField(max_length=150, blank=True, verbose_name=_('اسم الشركة / البراند'))
    print_text = models.TextField(max_length=1500, blank=True, verbose_name=_('النصوص المطلوبة على التصميم'))
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='requested',
                              db_index=True, verbose_name=_('الحالة'))
    payout_done_at = models.DateTimeField(null=True, blank=True, verbose_name=_('اتحوّل للمطبعة في'))
    # 🐛 [FIX — دورة ناقصة]: الحكم للعميل في مشكلة بيلغي الطلب و«رجّع الفلوس يدوي» — بس مكانش فيه
    #    أي مكان يتسجّل فيه إن الفلوس رجعت، ولا قايمة بالمبالغ اللي لسه على المنصة للعملاء
    #    (عكس التحويل للمطبعة اللي ليه payout_done_at). فلوس العميل كانت بتتنسي بسهولة.
    refund_done_at = models.DateTimeField(null=True, blank=True, verbose_name=_('اترجّع للعميل في'))
    # ⏰ اتبلّغ الطرفين إن التسليم اتأخر عن مدة العرض (مرة واحدة)
    late_notified_at = models.DateTimeField(null=True, blank=True, verbose_name=_('اتبلّغ بالتأخير في'))
    delivered_at = models.DateTimeField(null=True, blank=True, verbose_name=_('اتسلّم في'))
    auto_completed = models.BooleanField(default=False, verbose_name=_('اتأكّد تلقائي'))
    dispute_reason = models.TextField(blank=True, max_length=2000, verbose_name=_('سبب المشكلة'))
    disputed_at = models.DateTimeField(null=True, blank=True, verbose_name=_('تاريخ فتح المشكلة'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('تاريخ الطلب'))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('طلب في سوق المطابع')
        verbose_name_plural = _('طلبات سوق المطابع')
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.title} — {self.customer.name} ← {self.shop.name}'

    PAID_STATUSES = ('paid', 'delivered', 'completed', 'disputed')

    @property
    def print_text_visible_to_shop(self):
        """النصوص ممكن تبقى فيها أرقام العميل ⇒ تظهر للمطبعة بعد الدفع بس (مايتواصلوش برّه المنصة)."""
        return self.status in self.PAID_STATUSES

    @property
    def accepted_offer(self):
        return self.offers.filter(status='accepted').first()

    @property
    def pending_offer(self):
        return self.offers.filter(status='pending').first()

    @property
    def latest_proof(self):
        return self.proofs.order_by('-version').first()

    def _locked(self):
        return MarketOrder.objects.select_for_update().get(pk=self.pk)

    def _set_status(self, order, status):
        order.status = status
        order.save(update_fields=['status', 'updated_at'])
        self.refresh_from_db()

    def cancel(self, by):
        with transaction.atomic():
            order = self._locked()
            if by.pk not in (order.customer_id, order.shop_id):
                raise ValidationError(_('مش مسموح.'))
            if order.status not in self.CANCELLABLE:
                raise ValidationError(_('الطلب ماينفعش يتلغي بعد الدفع — كلّم الدعم من المنصة.'))
            order.offers.filter(status='pending').update(status='rejected')
            self._set_status(order, 'cancelled')

    def mark_delivered(self, shop):
        with transaction.atomic():
            order = self._locked()
            if shop.pk != order.shop_id:
                raise ValidationError(_('مش مسموح.'))
            if order.status != 'paid':
                raise ValidationError(_('التسليم بيتسجّل بعد ما الدفع يتأكّد.'))
            proof = order.proofs.order_by('-version').first()
            if proof and proof.status != 'approved':
                raise ValidationError(_('آخر بروفة لسه العميل ماوافقش عليها.'))
            order.delivered_at = timezone.now()
            order.save(update_fields=['delivered_at'])
            self._set_status(order, 'delivered')

    @property
    def confirmed_payment(self):
        return self.payments.filter(status='confirmed').order_by('-reviewed_at').first()

    @property
    def refund_due(self):
        """المبلغ اللي لسه على المنصة للعميل: طلب اتلغى بعد ما دفعه اتأكّد ولسه ماترجّعش."""
        if self.status != 'cancelled' or self.refund_done_at:
            return None
        pay = self.confirmed_payment
        return pay.total if pay else None

    @classmethod
    def refunds_due(cls):
        return cls.objects.filter(status='cancelled', refund_done_at__isnull=True,
                                  payments__status='confirmed').distinct()

    # 🐛 [FIX — دورة ناقصة]: مفيش أي مهلة على الطلبات — المطبعة اللي اتدفعلها وماسلّمتش في المدة
    #    اللي هي كتبتها في العرض محدش بيعرف، وطلب مستني دفع/عرض/رد بيفضل مفتوح للأبد. سوق قطع
    #    الغيار بيرجّع الفلوس تلقائي بعد ٥ أيام من غير شحن؛ هنا الطباعة شغل مخصوص فالتأخير بيتبلّغ
    #    للطرفين ولصاحب المنصة (والعميل يقدر يفتح «عندي مشكلة»)، والطلبات المهجورة قبل الدفع بتتلغي.
    STALE_DAYS = {'requested': 30, 'offered': 14, 'awaiting_payment': 7}

    @property
    def paid_at(self):
        pay = self.confirmed_payment
        return pay.reviewed_at if pay else None

    @property
    def delivery_due_at(self):
        """ميعاد التسليم = تأكيد الدفع + مدة التنفيذ اللي في العرض المقبول."""
        offer, paid = self.accepted_offer, self.paid_at
        if offer is None or paid is None:
            return None
        return paid + timezone.timedelta(days=offer.delivery_days)

    @property
    def is_late(self):
        due = self.delivery_due_at if self.status == 'paid' else None
        return due is not None and timezone.now() > due

    @classmethod
    def flag_late_orders(cls, now=None):
        """الطلبات المدفوعة اللي عدّت ميعاد تسليمها ولسه مااتبلّغش عنها — بتتعلّم مرة واحدة."""
        now = now or timezone.now()
        late = []
        for order in cls.objects.filter(status='paid', late_notified_at__isnull=True).select_related(
                'customer', 'shop')[:500]:
            due = order.delivery_due_at
            if due is None or now <= due:
                continue
            if cls.objects.filter(pk=order.pk, status='paid', late_notified_at__isnull=True).update(
                    late_notified_at=now):
                late.append(order)
        return late

    @classmethod
    def cancel_abandoned(cls, now=None):
        """طلبات قبل الدفع ماحدش اتحرّك فيها من مدة طويلة ⇒ ملغية (مفيش فلوس اتدفعت)."""
        now = now or timezone.now()
        done = []
        for status, days in cls.STALE_DAYS.items():
            cutoff = now - timezone.timedelta(days=days)
            for order in cls.objects.filter(status=status, updated_at__lte=cutoff).select_related(
                    'customer', 'shop')[:500]:
                with transaction.atomic():
                    locked = cls.objects.select_for_update().get(pk=order.pk)
                    if locked.status != status or locked.updated_at > cutoff:
                        continue
                    locked.offers.filter(status='pending').update(status='rejected', responded_at=now)
                    locked.status = 'cancelled'
                    locked.save(update_fields=['status', 'updated_at'])
                order.stale_status = status
                done.append(order)
        return done

    @property
    def auto_confirm_at(self):
        if self.status != 'delivered' or not self.delivered_at:
            return None
        return self.delivered_at + timezone.timedelta(days=settings.PRINT_MARKET_AUTO_CONFIRM_DAYS)

    def open_dispute(self, customer, reason):
        """العميل «عندي مشكلة» — بيوقف التأكيد التلقائي والتحويل للمطبعة لحد ما Mouss Tec تحكم."""
        reason = (reason or '').strip()
        if not reason:
            raise ValidationError(_('اكتب المشكلة بالتفصيل عشان نقدر نساعدك.'))
        with transaction.atomic():
            order = self._locked()
            if customer.pk != order.customer_id:
                raise ValidationError(_('مش مسموح.'))
            # 🐛 [FIX — دورة ناقصة]: العميل اللي دفع والمطبعة ماسلّمتش ماكانش ليه أي مخرج
            #    (الإلغاء مقفول بعد الدفع و«عندي مشكلة» بعد التسليم بس) ⇒ مسموح من بعد الدفع.
            if order.status not in ('paid', 'delivered'):
                raise ValidationError(_('المشكلة بتتفتح بعد ما الدفع يتأكّد وقبل تأكيد الاستلام.'))
            order.dispute_reason = reason[:2000]
            order.disputed_at = timezone.now()
            order.save(update_fields=['dispute_reason', 'disputed_at'])
            self._set_status(order, 'disputed')

    def resolve_dispute(self, for_shop):
        """صاحب المنصة بيحكم: للعميل ← ملغي (استرداد يدوي للعميل). للمطبعة ← مكتمل (يتحوّلها) لو كانت
        سلّمت، ولو المشكلة اتفتحت قبل التسليم الطلب بيرجع «اتدفع — جاري التنفيذ» والمطبعة تكمّل."""
        with transaction.atomic():
            order = self._locked()
            if order.status != 'disputed':
                raise ValidationError(_('الطلب ده مافيهوش مشكلة مفتوحة.'))
            if not for_shop:
                status = 'cancelled'
            else:
                status = 'completed' if order.delivered_at else 'paid'
            self._set_status(order, status)

    @classmethod
    def auto_complete_due(cls):
        """الطلبات اللي اتسلّمت من أكتر من PRINT_MARKET_AUTO_CONFIRM_DAYS والعميل لا أكّد ولا اعترض.
        بترجع الطلبات اللي اتقفلت (عشان نبعت إشعارات)."""
        cutoff = timezone.now() - timezone.timedelta(days=settings.PRINT_MARKET_AUTO_CONFIRM_DAYS)
        done = []
        for pk in cls.objects.filter(status='delivered').filter(
                models.Q(delivered_at__lte=cutoff) | models.Q(delivered_at__isnull=True, updated_at__lte=cutoff)
        ).values_list('pk', flat=True):
            with transaction.atomic():
                order = cls.objects.select_for_update().get(pk=pk)
                if order.status != 'delivered':   # العميل أكّد أو اعترض في نفس اللحظة
                    continue
                order.status = 'completed'
                order.auto_completed = True
                order.save(update_fields=['status', 'auto_completed', 'updated_at'])
            done.append(order)
        return done

    def confirm_received(self, customer):
        with transaction.atomic():
            order = self._locked()
            if customer.pk != order.customer_id:
                raise ValidationError(_('مش مسموح.'))
            if order.status != 'delivered':
                raise ValidationError(_('المطبعة لسه ماسجّلتش التسليم.'))
            self._set_status(order, 'completed')


class MarketOffer(models.Model):
    """عرض سعر من المطبعة على الطلب."""
    STATUS_CHOICES = (('pending', _('مستني رد العميل')), ('accepted', _('مقبول')), ('rejected', _('مرفوض')))

    order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, related_name='offers',
                              verbose_name=_('الطلب'))
    price = models.DecimalField(max_digits=12, decimal_places=2, verbose_name=_('السعر (ج.م)'))
    delivery_days = models.PositiveSmallIntegerField(default=3, verbose_name=_('مدة التنفيذ (أيام)'))
    note = models.CharField(max_length=500, blank=True, verbose_name=_('ملاحظات'))
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True,
                              verbose_name=_('الحالة'))
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _('عرض سعر')
        verbose_name_plural = _('عروض الأسعار')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.price} ج.م — {self.order.title}'

    @classmethod
    def submit(cls, order, shop, price, delivery_days, note=''):
        price = Decimal(price)
        if price <= 0:
            raise ValidationError(_('السعر لازم يكون أكبر من صفر.'))
        if not 1 <= int(delivery_days) <= 365:
            raise ValidationError(_('مدة التنفيذ لازم تكون من يوم لـ ٣٦٥ يوم.'))
        with transaction.atomic():
            locked = MarketOrder.objects.select_for_update().get(pk=order.pk)
            if shop.pk != locked.shop_id:
                raise ValidationError(_('مش مسموح.'))
            if locked.status not in ('requested', 'offered'):
                raise ValidationError(_('الطلب ده مابقاش مستني عروض.'))
            # عرض جديد بيلغي القديم اللي لسه ماترّدش عليه
            locked.offers.filter(status='pending').update(status='rejected', responded_at=timezone.now())
            offer = cls.objects.create(order=locked, price=_q(price), delivery_days=int(delivery_days),
                                       note=note)
            locked.status = 'offered'
            locked.save(update_fields=['status', 'updated_at'])
        order.refresh_from_db()
        return offer

    def respond(self, customer, accept):
        with transaction.atomic():
            order = MarketOrder.objects.select_for_update().get(pk=self.order_id)
            offer = MarketOffer.objects.select_for_update().get(pk=self.pk)
            if customer.pk != order.customer_id:
                raise ValidationError(_('مش مسموح.'))
            if offer.status != 'pending' or order.status != 'offered':
                raise ValidationError(_('العرض ده اترد عليه قبل كده.'))
            offer.status = 'accepted' if accept else 'rejected'
            offer.responded_at = timezone.now()
            offer.save(update_fields=['status', 'responded_at'])
            order.status = 'awaiting_payment' if accept else 'requested'
            order.save(update_fields=['status', 'updated_at'])
        self.refresh_from_db()
        return self


class MarketPayment(models.Model):
    """تحويل العميل لـ Mouss Tec — بيتأكّد يدوي من صاحب المنصة."""
    METHOD_CHOICES = (('instapay', _('إنستاباي')), ('vodafone_cash', _('فودافون كاش')))
    STATUS_CHOICES = (('pending', _('بنراجعه')), ('confirmed', _('اتأكّد')), ('rejected', _('مرفوض')))

    order = models.ForeignKey(MarketOrder, on_delete=models.PROTECT, related_name='payments',
                              verbose_name=_('الطلب'))
    method = models.CharField(max_length=20, choices=METHOD_CHOICES, verbose_name=_('طريقة الدفع'))
    amount = models.DecimalField(max_digits=12, decimal_places=2, editable=False, verbose_name=_('سعر العرض'))
    fee = models.DecimalField(max_digits=12, decimal_places=2, editable=False, verbose_name=_('رسوم التحويل'))
    total = models.DecimalField(max_digits=12, decimal_places=2, editable=False, verbose_name=_('الإجمالي'))
    reference = models.CharField(max_length=100, verbose_name=_('رقم العملية / اسم المحوِّل'))
    receipt = models.ImageField(upload_to=receipt_path, verbose_name=_('صورة الإيصال'))
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True,
                              verbose_name=_('الحالة'))
    review_note = models.CharField(max_length=300, blank=True, verbose_name=_('ملاحظة المراجعة'))
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name='+', editable=False)
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('تاريخ الرفع'))

    class Meta:
        verbose_name = _('دفعة في سوق المطابع')
        verbose_name_plural = _('مدفوعات سوق المطابع')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.total} ج.م — {self.order.title}'

    @classmethod
    def submit(cls, order, customer, method, reference, receipt):
        with transaction.atomic():
            locked = MarketOrder.objects.select_for_update().get(pk=order.pk)
            if customer.pk != locked.customer_id:
                raise ValidationError(_('مش مسموح.'))
            if locked.status != 'awaiting_payment':
                raise ValidationError(_('الطلب ده مش مستني دفع.'))
            offer = locked.offers.filter(status='accepted').first()
            if offer is None:
                raise ValidationError(_('مفيش عرض مقبول على الطلب.'))
            fee = transfer_fee(offer.price, method)
            pay = cls.objects.create(order=locked, method=method, amount=offer.price, fee=fee,
                                     total=offer.price + fee, reference=reference.strip()[:100],
                                     receipt=receipt)
            locked.status = 'payment_review'
            locked.save(update_fields=['status', 'updated_at'])
        order.refresh_from_db()
        return pay

    def review(self, user, confirm, note=''):
        """صاحب المنصة بيأكّد التحويل (الطلب يتدفع) أو يرفضه (العميل يرفع تاني)."""
        with transaction.atomic():
            pay = MarketPayment.objects.select_for_update().get(pk=self.pk)
            order = MarketOrder.objects.select_for_update().get(pk=pay.order_id)
            if pay.status != 'pending':
                raise ValidationError(_('الدفعة دي اتراجعت قبل كده.'))
            pay.status = 'confirmed' if confirm else 'rejected'
            pay.review_note = (note or '')[:300]
            pay.reviewed_by = user
            pay.reviewed_at = timezone.now()
            pay.save(update_fields=['status', 'review_note', 'reviewed_by', 'reviewed_at'])
            if order.status == 'payment_review':
                order.status = 'paid' if confirm else 'awaiting_payment'
                order.save(update_fields=['status', 'updated_at'])
        self.refresh_from_db()
        return self


class MarketOrderFile(models.Model):
    """ملفات العميل على الطلب — اللوجو وصور التصميم (أكتر من ملف)."""
    KIND_CHOICES = (('logo', _('اللوجو')), ('image', _('صورة')))
    MAX_IMAGES = 6
    order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, related_name='files',
                              verbose_name=_('الطلب'))
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='image', verbose_name=_('النوع'))
    file = models.FileField(upload_to=order_file_path, verbose_name=_('الملف'))
    original_name = models.CharField(max_length=200, blank=True, verbose_name=_('اسم الملف'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-kind', 'pk')   # اللوجو الأول ('logo' > 'image')
        verbose_name = _('ملف طلب')
        verbose_name_plural = _('ملفات الطلب')

    def __str__(self):
        return self.original_name or basename(self.file)

    @property
    def is_image(self):
        return _ext(self.file.name) in IMAGE_EXT


class MarketProof(models.Model):
    """بروفة (صورة / PDF / فيديو) — العميل بيوافق أو يطلب تعديل."""
    STATUS_CHOICES = (
        ('pending', _('مستني رد العميل')),
        ('approved', _('العميل وافق')),
        ('changes_requested', _('العميل طلب تعديل')),
    )
    order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, related_name='proofs',
                              verbose_name=_('الطلب'))
    version = models.PositiveSmallIntegerField(default=1, editable=False, verbose_name=_('رقم النسخة'))
    file = models.FileField(upload_to=proof_path, verbose_name=_('ملف البروفة'))
    note = models.CharField(max_length=500, blank=True, verbose_name=_('ملاحظات للعميل'))
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True,
                              verbose_name=_('الحالة'))
    customer_comment = models.TextField(blank=True, max_length=2000, verbose_name=_('تعليق العميل'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('تاريخ الإرسال'))
    responded_at = models.DateTimeField(null=True, blank=True, verbose_name=_('تاريخ الرد'))

    OPEN_ORDER_STATUSES = ('awaiting_payment', 'payment_review', 'paid')

    class Meta:
        verbose_name = _('بروفة في سوق المطابع')
        verbose_name_plural = _('بروفات سوق المطابع')
        ordering = ['-version']
        constraints = [models.UniqueConstraint(fields=['order', 'version'], name='pm_proof_order_version')]

    def __str__(self):
        return f'بروفة {self.version} — {self.order.title}'

    @property
    def kind(self):
        ext = _ext(self.file.name)
        if ext in VIDEO_EXT:
            return 'video'
        if ext in IMAGE_EXT:
            return 'image'
        return 'pdf'

    @classmethod
    def submit(cls, order, shop, file, note=''):
        with transaction.atomic():
            locked = MarketOrder.objects.select_for_update().get(pk=order.pk)
            if shop.pk != locked.shop_id:
                raise ValidationError(_('مش مسموح.'))
            if locked.status not in cls.OPEN_ORDER_STATUSES:
                raise ValidationError(_('البروفة بتتبعت بعد ما العميل يقبل العرض ولحد التسليم.'))
            last = locked.proofs.aggregate(v=models.Max('version'))['v'] or 0
            # البروفة الجديدة بتلغي أي بروفة قديمة لسه مستنية
            locked.proofs.filter(status='pending').update(status='changes_requested')
            proof = cls.objects.create(order=locked, version=last + 1, file=file, note=note)
            locked.save(update_fields=['updated_at'])
        return proof

    def respond(self, customer, approve, comment=''):
        with transaction.atomic():
            proof = MarketProof.objects.select_for_update().get(pk=self.pk)
            order = MarketOrder.objects.select_for_update().get(pk=proof.order_id)
            if customer.pk != order.customer_id:
                raise ValidationError(_('مش مسموح.'))
            # 🐛 [FIX]: الموافقة على بروفة كانت ماشية حتى على طلب اتلغى أو اتقفل — الرد بيتسجّل
            #    والمطبعة بتوصلها «العميل وافق» على شغل مابقاش موجود.
            if order.status not in self.OPEN_ORDER_STATUSES:
                raise ValidationError(_('الطلب مابقاش مفتوح للبروفات.'))
            if proof.status != 'pending':
                raise ValidationError(_('البروفة دي اترد عليها قبل كده.'))
            if not approve and not (comment or '').strip():
                raise ValidationError(_('اكتب التعديل اللي محتاجه عشان المطبعة تفهمك.'))
            proof.status = 'approved' if approve else 'changes_requested'
            proof.customer_comment = (comment or '').strip()[:2000]
            proof.responded_at = timezone.now()
            proof.save(update_fields=['status', 'customer_comment', 'responded_at'])
        self.refresh_from_db()
        return self


class MarketMessage(models.Model):
    """رسالة جوه الطلب — التواصل الوحيد المسموح بين العميل والمطبعة."""
    order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, related_name='messages')
    sender = models.ForeignKey(MarketAccount, on_delete=models.CASCADE, related_name='+')
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('رسالة في سوق المطابع')
        verbose_name_plural = _('رسائل سوق المطابع')
        ordering = ['created_at']


class MarketReview(models.Model):
    """تقييم العميل للمطبعة — مرة واحدة لكل طلب مكتمل."""
    order = models.OneToOneField(MarketOrder, on_delete=models.CASCADE, related_name='review',
                                 verbose_name=_('الطلب'))
    shop = models.ForeignKey(MarketAccount, on_delete=models.CASCADE, related_name='reviews',
                             verbose_name=_('المطبعة'))
    customer = models.ForeignKey(MarketAccount, on_delete=models.CASCADE, related_name='+',
                                 verbose_name=_('العميل'))
    rating = models.PositiveSmallIntegerField(verbose_name=_('التقييم'))
    comment = models.CharField(max_length=1000, blank=True, verbose_name=_('التعليق'))
    is_visible = models.BooleanField(default=True, verbose_name=_('ظاهر'),
                                     help_text=_('اقفله لو التقييم فيه إساءة.'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('التاريخ'))

    class Meta:
        verbose_name = _('تقييم في سوق المطابع')
        verbose_name_plural = _('تقييمات سوق المطابع')
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.rating}★ — {self.shop.name}'

    @classmethod
    def submit(cls, order, customer, rating, comment=''):
        try:
            rating = int(rating)
        except (TypeError, ValueError):
            rating = 0
        if not 1 <= rating <= 5:
            raise ValidationError(_('اختار تقييم من 1 لـ 5 نجوم.'))
        with transaction.atomic():
            locked = MarketOrder.objects.select_for_update().get(pk=order.pk)
            if customer.pk != locked.customer_id:
                raise ValidationError(_('مش مسموح.'))
            if locked.status != 'completed':
                raise ValidationError(_('التقييم بيتعمل بعد ما الطلب يكتمل.'))
            if cls.objects.filter(order=locked).exists():
                raise ValidationError(_('انت قيّمت الطلب ده قبل كده.'))
            return cls.objects.create(order=locked, shop_id=locked.shop_id, customer=customer, rating=rating,
                                      comment=(comment or '').strip()[:1000])


class MarketNotification(models.Model):
    """إشعار جوه السوق (جرس الإشعارات) — بيتعمل مع كل إيميل/واتساب."""
    account = models.ForeignKey(MarketAccount, on_delete=models.CASCADE, related_name='notifications')
    order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    title = models.CharField(max_length=150)
    body = models.CharField(max_length=500)
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('إشعار في سوق المطابع')
        verbose_name_plural = _('إشعارات سوق المطابع')
        ordering = ['-created_at']
        indexes = [models.Index(fields=['account', 'is_read'], name='pm_notif_unread')]


def file_size_ok(f, max_mb):
    return getattr(f, 'size', 0) <= max_mb * 1024 * 1024


def check_upload(f, allowed_ext, max_mb):
    """يتأكّد من نوع وحجم الملف المرفوع."""
    if not f:
        return
    if _ext(f.name) not in allowed_ext:
        raise ValidationError(_('نوع الملف ده مش مسموح.'))
    if not file_size_ok(f, max_mb):
        raise ValidationError(_('الملف أكبر من المسموح (%(mb)s ميجا).') % {'mb': max_mb})


def basename(f):
    return os.path.basename(getattr(f, 'name', '') or '')


class SupplierPrice(models.Model):
    """📒 دفتر أسعار الموردين — لصاحب المنصة بس (طلب سعيد).

    كل سطر = سعر واحد من مورد لصنف بمواصفات وشريحة كمية. السعر القديم مابيتمسحش:
    تعديل السعر بيعمل سطر جديد والقديم يفضل كتاريخ. ومن شاشة طلب التسعير بنلاقي
    أقرب سعر ساري بدل ما نسأل المطبعة تاني، وسعر العميل = سعر المورد + ٢٠٪.
    """
    SOURCE_CHOICES = (('whatsapp', _('واتساب')), ('phone', _('تليفون')), ('written', _('عرض مكتوب')),
                      ('email', _('إيميل')), ('other', _('غير كده')))
    UNIT_CHOICES = (('piece', _('قطعة')), ('meter', _('متر طولي')), ('sqm', _('متر مربع')),
                    ('sheet', _('فرخ')), ('set', _('طقم')))
    MARKUP = Decimal('1.20')
    PRICE_FIELDS = ('unit_price', 'currency', 'unit', 'min_qty', 'max_qty', 'quoted_on')

    shop = models.ForeignKey(MarketAccount, on_delete=models.SET_NULL, null=True, blank=True,
                             limit_choices_to={'role': MarketAccount.ROLE_SHOP}, related_name='supplier_prices',
                             verbose_name=_('المورد (مطبعة على السوق)'))
    supplier_name = models.CharField(max_length=120, blank=True, verbose_name=_('اسم المورد'),
                                     help_text=_('لو المورد مش متسجل على السوق.'))
    supplier_phone = models.CharField(max_length=30, blank=True, verbose_name=_('تليفون المورد'))
    category = models.CharField(max_length=80, db_index=True, verbose_name=_('الفئة'),
                                help_text=_('مثال: كروت، فلاير، DTF، بنر، ماج'))
    item = models.CharField(max_length=200, verbose_name=_('الصنف'))
    size = models.CharField(max_length=60, blank=True, verbose_name=_('المقاس'))
    material = models.CharField(max_length=120, blank=True, verbose_name=_('الخامة'))
    paper_gsm = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name=_('وزن الورق (جم)'))
    colors = models.CharField(max_length=40, blank=True, verbose_name=_('الألوان'),
                              help_text=_('مثال: 4/4، 4/0، أبيض وأسود'))
    finishing = models.CharField(max_length=150, blank=True, verbose_name=_('التشطيب'))
    roll_width_cm = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                        verbose_name=_('عرض الرول (سم)'))
    unit = models.CharField(max_length=10, choices=UNIT_CHOICES, default='piece', verbose_name=_('الوحدة'))
    min_qty = models.PositiveIntegerField(default=1, verbose_name=_('من كمية'))
    max_qty = models.PositiveIntegerField(null=True, blank=True, verbose_name=_('لحد كمية'),
                                          help_text=_('فاضية = أي كمية أكبر.'))
    unit_price = models.DecimalField(max_digits=12, decimal_places=3, verbose_name=_('سعر الوحدة من المورد'))
    currency = models.CharField(max_length=3, default='EGP', verbose_name=_('العملة'))
    quoted_on = models.DateField(default=timezone.localdate, verbose_name=_('تاريخ السعر'))
    valid_until = models.DateField(null=True, blank=True, verbose_name=_('صالح لحد'),
                                   help_text=_('بعد التاريخ ده السعر بيتعلّم «منتهي» ومابيتقترحش.'))
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='whatsapp', verbose_name=_('المصدر'))
    notes = models.TextField(blank=True, verbose_name=_('ملاحظات'))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   editable=False, related_name='+', verbose_name=_('سجّله'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('اتسجّل'))

    class Meta:
        verbose_name = _('سعر مورد')
        verbose_name_plural = _('📒 دفتر أسعار الموردين')
        ordering = ['-quoted_on', '-id']

    def __str__(self):
        return f'{self.item} — {self.supplier_display}'

    @property
    def supplier_display(self):
        return self.shop.name if self.shop_id else (self.supplier_name or '—')

    @property
    def is_valid(self):
        return self.valid_until is None or self.valid_until >= timezone.localdate()

    @property
    def customer_unit_price(self):
        return (self.unit_price * self.MARKUP).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def specs(self):
        parts = [self.size, self.material, f'{self.paper_gsm} جم' if self.paper_gsm else '', self.colors,
                 self.finishing, f'رول {self.roll_width_cm.normalize()} سم' if self.roll_width_cm else '']
        return ' · '.join(p for p in parts if p)

    def clean(self):
        super().clean()
        if not self.shop_id and not (self.supplier_name or '').strip():
            raise ValidationError({'supplier_name': _('اختار المطبعة أو اكتب اسم المورد.')})
        if self.max_qty is not None and self.max_qty < self.min_qty:
            raise ValidationError({'max_qty': _('«لحد كمية» لازم تبقى أكبر من «من كمية».')})
        if self.valid_until and self.quoted_on and self.valid_until < self.quoted_on:
            raise ValidationError({'valid_until': _('تاريخ الصلاحية قبل تاريخ السعر.')})
        if self.unit_price is not None and self.unit_price <= 0:
            raise ValidationError({'unit_price': _('السعر لازم يبقى أكبر من صفر.')})
