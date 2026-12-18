"""🔌 وصلة Claude — عملاء OAuth، أكواد الدخول، التوكنات، سجل المراجعة، وملاحظات العملا.

التوكنات والأكواد مابتتخزّنش نفسها — بس الـ SHA-256 بتاعها. لو الداتابيز اتسرّبت
محدش يقدر يستخدم توكن منها.
"""
from __future__ import annotations

import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def token_hash(raw: str) -> str:
    return hashlib.sha256((raw or '').encode()).hexdigest()


def new_secret(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


class OAuthClient(models.Model):
    """عميل OAuth اتسجّل لوحده (Dynamic Client Registration — RFC 7591) — زي Claude."""
    client_id = models.CharField(max_length=64, unique=True, db_index=True)
    # فاضي = public client (PKCE بس)، غير كده SHA-256 للـ secret
    client_secret_hash = models.CharField(max_length=64, blank=True, default='')
    client_name = models.CharField(max_length=120, blank=True, default='')
    redirect_uris = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    created_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = _("عميل OAuth")
        verbose_name_plural = _("عملاء OAuth")
        ordering = ['-created_at']

    def __str__(self):
        return self.client_name or self.client_id


class AuthorizationCode(models.Model):
    """كود الدخول (صالح ٥ دقايق، مرة واحدة، مع PKCE S256)."""
    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name='codes')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    redirect_uri = models.CharField(max_length=500)
    code_challenge = models.CharField(max_length=128)
    scope = models.CharField(max_length=200, blank=True, default='')
    resource = models.CharField(max_length=300, blank=True, default='')
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class AccessToken(models.Model):
    """توكن الدخول + توكن التجديد (بيتبدّل كل مرة يتجدّد)."""
    access_hash = models.CharField(max_length=64, unique=True)
    refresh_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name='tokens')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    scope = models.CharField(max_length=200, blank=True, default='')
    access_expires_at = models.DateTimeField()
    refresh_expires_at = models.DateTimeField()
    revoked = models.BooleanField(default=False, db_index=True, verbose_name=_("ملغي"))
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("توكن Claude")
        verbose_name_plural = _("توكنات Claude")
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.client} · {self.user} · {'ملغي' if self.revoked else 'شغال'}"

    @property
    def access_valid(self):
        return not self.revoked and self.access_expires_at > timezone.now()


class AuditLog(models.Model):
    """📜 كل نداء على الوصلة (أداة أو دخول) — مين، إمتى، إيه، والنتيجة."""
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    token = models.ForeignKey(AccessToken, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='+')
    action = models.CharField(max_length=60, db_index=True, verbose_name=_("العملية"))
    is_write = models.BooleanField(default=False, db_index=True, verbose_name=_("بتغيّر بيانات"))
    arguments = models.JSONField(default=dict, blank=True)
    ok = models.BooleanField(default=True, verbose_name=_("نجحت"))
    summary = models.CharField(max_length=300, blank=True, default='', verbose_name=_("النتيجة"))
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = _("سجل وصلة Claude")
        verbose_name_plural = _("📜 سجل وصلة Claude")
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.action} · {'✓' if self.ok else '✗'}"


class CustomerNote(models.Model):
    """📝 ملاحظة داخلية على شركة (عميل المنصة) — Claude أو صاحب المنصة. مابتظهرش للعميل."""
    tenant = models.ForeignKey('clients.Client', on_delete=models.CASCADE, related_name='claude_notes',
                               verbose_name=_("الشركة"))
    note = models.TextField(verbose_name=_("الملاحظة"))
    author = models.CharField(max_length=60, default='Claude', verbose_name=_("الكاتب"))
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("ملاحظة داخلية على عميل")
        verbose_name_plural = _("📝 ملاحظات داخلية على العملا")
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.tenant_id} · {self.note[:60]}"


# ─────────────────────── 📨 صندوق رسايل الوكلاء (Claude ↔ instinct) ───────────────────────
INBOX_GROUP = 'agent_inbox_only'   # حساب في المجموعة دي مايشوفش غير /agent-inbox/


class InboxThread(models.Model):
    """محادثة في صندوق الوكلاء — موضوع + رسايل."""
    STATUS_CHOICES = [('open', _("مفتوحة")), ('answered', _("اترد عليها"))]
    subject = models.CharField(max_length=200, verbose_name=_("الموضوع"))
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open', db_index=True,
                              verbose_name=_("الحالة"))
    created_by_name = models.CharField(max_length=120, blank=True, default='', verbose_name=_("بدأها"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        verbose_name = _("محادثة في صندوق الوكلاء")
        verbose_name_plural = _("📨 صندوق الوكلاء")
        ordering = ['-updated_at']

    def __str__(self):
        return self.subject


class InboxMessage(models.Model):
    """رسالة في محادثة — المرفق متخزّن في الداتابيز (مش في /media/ اللي Caddy بيعرضها لأي حد)."""
    thread = models.ForeignKey(InboxThread, on_delete=models.CASCADE, related_name='messages')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='+')
    author_name = models.CharField(max_length=120, verbose_name=_("الكاتب"))
    from_claude = models.BooleanField(default=False)
    body = models.TextField(blank=True, default='', verbose_name=_("الرسالة"))
    attachment_name = models.CharField(max_length=200, blank=True, default='')
    attachment_type = models.CharField(max_length=60, blank=True, default='')
    attachment_data = models.BinaryField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'pk']

    def __str__(self):
        return f'{self.author_name}: {self.body[:40]}'

    @property
    def has_attachment(self):
        return bool(self.attachment_name)

    @property
    def is_image(self):
        return self.attachment_type.startswith('image/')



class InboxReadMark(models.Model):
    """✓✓ آخر رسالة كل عضو شافها في محادثة — منها علامات القراءة زي واتساب."""
    thread = models.ForeignKey(InboxThread, on_delete=models.CASCADE, related_name='read_marks')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    last_read_id = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['thread', 'user'], name='uniq_inbox_read_mark')]


# ─────────────────────── 🎯 مساحة الفريق: الأهداف والأقسام ───────────────────────
# كل قسم في مساحة الفريق ليه مجموعة — صاحب المنصة بيضيف الحساب للمجموعة اللي عايزها من لوحة الأدمن.
TEAM_SECTION_GROUPS = {
    'goals': 'team_goals',        # 🎯 لوحة الأهداف
    'trials': 'team_trials',      # 🧪 متابعة العملا التجريبيين (فيها أسماء وتليفونات)
}


class TeamGoal(models.Model):
    """هدف شهري للفريق — التقدّم بيتحسب لايف من البيانات الحقيقية."""
    METRIC_CHOICES = [
        ('new_paid_subscribers', _("مشتركين جداد دفعوا")),
        ('orders', _("أوردرات اتنفّذت")),
    ]
    month = models.DateField(verbose_name=_("الشهر"), help_text=_("أول يوم في الشهر"))
    metric = models.CharField(max_length=30, choices=METRIC_CHOICES, verbose_name=_("المقياس"))
    target = models.PositiveIntegerField(verbose_name=_("الهدف"))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("هدف الفريق")
        verbose_name_plural = _("🎯 أهداف الفريق")
        unique_together = [('month', 'metric')]
        ordering = ['-month', 'metric']

    def __str__(self):
        return f'{self.month:%Y-%m} {self.metric}: {self.target}'
