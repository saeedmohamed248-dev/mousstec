"""🛡️ حماية الوصلة: التحقق من التوكن، حدود الطلبات، وسجل المراجعة."""
from __future__ import annotations

import logging
import os
import time

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

from erp_core.client_ip import client_ip

logger = logging.getLogger('mouss_tec_core')

# حدود الطلبات (عدد، ثواني) — بتتعدّ في الكاش (Redis في الإنتاج)
LIMITS = {
    'call': (120, 60),          # أي نداء MCP لكل توكن: ١٢٠ في الدقيقة
    'write': (30, 3600),        # عمليات بتغيّر بيانات لكل توكن: ٣٠ في الساعة
    'chat': (200, 3600),        # رسايل الشات ومساحة الفريق لكل توكن: ٢٠٠ في الساعة
    'register': (10, 3600),     # تسجيل عميل OAuth لكل IP: ١٠ في الساعة
    'token': (30, 60),          # endpoint التوكن لكل IP: ٣٠ في الدقيقة
    'bad_token': (20, 300),     # توكن غلط لكل IP: ٢٠ كل ٥ دقايق ⇒ بعدها 429
}


# ⚙️ الإعدادات هنا مش في settings.py (عشان حد حجم الملف) — كلها اختيارية ومفيش secrets.
#   CLAUDE_CONNECTOR_ENABLED=0 بيقفل الوصلة كلها.
#   CLAUDE_CONNECTOR_BASE_URL — افتراضياً https://<BASE_DOMAIN>
#   CLAUDE_CONNECTOR_REDIRECT_URIS — روابط الرجوع المسموحة (Claude بس)، مفصولة بفاصلة
#   CLAUDE_CONNECTOR_USERS — فاضي = أي سوبر أدمن؛ أو أسماء/إيميلات معيّنة مفصولة بفاصلة
DEFAULT_REDIRECT_URIS = ['https://claude.ai/api/mcp/auth_callback',
                         'https://claude.com/api/mcp/auth_callback']


def _env_list(name):
    return [x.strip() for x in os.getenv(name, '').split(',') if x.strip()]


def conf(name, default=None):
    """قيمة الإعداد: من settings لو متحدّدة (الاختبارات بتستخدم override_settings) وإلا من env."""
    if hasattr(settings, name):
        return getattr(settings, name)
    if name == 'CLAUDE_CONNECTOR_ENABLED':
        return os.getenv(name, '1').strip().lower() not in ('0', 'false', 'no', 'off', '')
    if name == 'CLAUDE_CONNECTOR_REDIRECT_URIS':
        return _env_list(name) or list(DEFAULT_REDIRECT_URIS)
    if name == 'CLAUDE_CONNECTOR_USERS':
        return _env_list(name)
    return os.getenv(name, default if default is not None else '')


def enabled() -> bool:
    return bool(conf('CLAUDE_CONNECTOR_ENABLED'))


def on_public_schema() -> bool:
    return getattr(connection, 'schema_name', 'public') == 'public'


def base_url() -> str:
    return (conf('CLAUDE_CONNECTOR_BASE_URL') or '').rstrip('/') or \
        f"https://{getattr(settings, 'BASE_DOMAIN', 'mousstec.com')}"


def ip_of(request):
    try:
        return client_ip(request) or None
    except Exception:
        return None


def hit(bucket: str, key) -> bool:
    """بيعدّ طلب — False لو الحد اتعدّى (يبقى 429)."""
    limit, window = LIMITS[bucket]
    slot = int(time.time() // window)
    k = f'claude_mcp:rl:{bucket}:{key}:{slot}'
    try:
        if cache.add(k, 1, window + 5):
            return True
        return cache.incr(k) <= limit
    except Exception:   # الكاش واقع ⇒ مانقفلش الخدمة عشانه
        logger.warning('claude_connector: rate-limit cache unavailable')
        return True


def is_limited(bucket: str, key) -> bool:
    """من غير ما يعدّ — الحد اتعدّى؟"""
    limit, window = LIMITS[bucket]
    slot = int(time.time() // window)
    try:
        return (cache.get(f'claude_mcp:rl:{bucket}:{key}:{slot}') or 0) >= limit
    except Exception:
        return False


def user_allowed(user) -> bool:
    """مين يقدر يدّي Claude صلاحية: سوبر أدمن شغال على الدومين الرئيسي (ولو فيه قايمة، منها بس)."""
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if not user.is_active or not user.is_superuser or not on_public_schema():
        return False
    allowed = [a.strip().lower() for a in conf('CLAUDE_CONNECTOR_USERS') if a.strip()]
    if allowed:
        return (user.get_username() or '').lower() in allowed or (user.email or '').lower() in allowed
    return True


def bearer_token(request):
    """التوكن الصالح من هيدر Authorization — أو None."""
    from .models import AccessToken, token_hash
    header = request.headers.get('Authorization', '')
    if not header.lower().startswith('bearer '):
        return None
    raw = header[7:].strip()
    if not raw:
        return None
    tok = (AccessToken.objects.select_related('user', 'client')
           .filter(access_hash=token_hash(raw)).first())
    if tok is None or not tok.access_valid or not user_allowed(tok.user):
        return None
    now = timezone.now()
    if not tok.last_used_at or (now - tok.last_used_at).total_seconds() > 60:
        type(tok).objects.filter(pk=tok.pk).update(last_used_at=now)
    return tok


def _clip(value, depth=0):
    """نسخة مختصرة من المدخلات للسجل (نص طويل بيتقص)."""
    if depth > 3:
        return '…'
    if isinstance(value, dict):
        return {str(k)[:60]: _clip(v, depth + 1) for k, v in list(value.items())[:20]}
    if isinstance(value, (list, tuple)):
        return [_clip(v, depth + 1) for v in list(value)[:20]]
    if isinstance(value, str):
        return value[:500]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def audit(request, action, *, token=None, user=None, arguments=None, ok=True, summary='', is_write=False):
    from .models import AuditLog
    try:
        AuditLog.objects.create(
            token=token, user=user or (token.user if token else None), action=action[:60],
            is_write=is_write, arguments=_clip(arguments or {}), ok=ok, summary=str(summary)[:300],
            ip_address=ip_of(request) if request is not None else None)
    except Exception:   # السجل مايوقّعش العملية — بس لازم يبان في اللوج
        logger.exception('claude_connector: audit write failed (%s)', action)
