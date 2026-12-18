"""🔐 OAuth 2.1 لوصلة Claude — بيانات السيرفر، تسجيل العميل، صفحة الموافقة، والتوكن.

الخطوات زي مواصفات MCP (authorization):
1. Claude بيقرا ``/.well-known/oauth-protected-resource`` و ``/.well-known/oauth-authorization-server``.
2. بيسجّل نفسه في ``/mcp/oauth/register`` — روابط الرجوع لازم تكون من القايمة المسموحة (Claude بس).
3. بيفتح ``/mcp/oauth/authorize`` في متصفح صاحب المنصة: لازم يكون داخل بحساب سوبر أدمن
   (بالتحقق بخطوتين لو مفعّل) ويدوس «اسمح» بنفسه.
4. بيبدّل الكود بتوكن في ``/mcp/oauth/token`` (PKCE S256 إجباري). التوكن ساعة، والتجديد ٦٠ يوم
   وبيتبدّل كل مرة. «إلغاء» التوكن من لوحة الأدمن بيقفل الوصلة فوراً.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import security
from .models import AccessToken, AuthorizationCode, OAuthClient, new_secret, token_hash

SCOPE = 'mousstec.ops'
CODE_TTL = timedelta(minutes=5)
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=60)
LOGIN_URL = '/secure-portal/login/'


def _guard():
    if not security.enabled() or not security.on_public_schema():
        raise Http404


def _cors(resp):
    # بيانات الاكتشاف والتوكن ممكن تتقري من متصفح (MCP Inspector) — مفيش كوكيز فيها
    resp['Access-Control-Allow-Origin'] = '*'
    resp['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, Mcp-Protocol-Version'
    resp['Cache-Control'] = 'no-store'
    return resp


def _err(error, description='', status=400):
    return _cors(JsonResponse({'error': error, 'error_description': description}, status=status))


def mcp_resource_url():
    return f"{security.base_url()}/mcp/"


@never_cache
def protected_resource_metadata(request, suffix=''):
    """RFC 9728 — السيرفر ده محمي بأنهي authorization server."""
    _guard()
    return _cors(JsonResponse({
        'resource': mcp_resource_url(),
        'authorization_servers': [security.base_url()],
        'scopes_supported': [SCOPE],
        'bearer_methods_supported': ['header'],
        'resource_name': 'Mouss Tec',
    }))


@never_cache
def authorization_server_metadata(request, suffix=''):
    """RFC 8414."""
    _guard()
    base = security.base_url()
    return _cors(JsonResponse({
        'issuer': base,
        'authorization_endpoint': f'{base}/mcp/oauth/authorize/',
        'token_endpoint': f'{base}/mcp/oauth/token/',
        'registration_endpoint': f'{base}/mcp/oauth/register/',
        'revocation_endpoint': f'{base}/mcp/oauth/revoke/',
        'response_types_supported': ['code'],
        'grant_types_supported': ['authorization_code', 'refresh_token'],
        'code_challenge_methods_supported': ['S256'],
        'token_endpoint_auth_methods_supported': ['none', 'client_secret_post', 'client_secret_basic'],
        'scopes_supported': [SCOPE],
    }))


def _allowed_redirect(uri: str) -> bool:
    allowed = [u.strip() for u in getattr(settings, 'CLAUDE_CONNECTOR_REDIRECT_URIS', []) if u.strip()]
    return bool(uri) and uri in allowed


def _json_body(request):
    try:
        data = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


@csrf_exempt
@never_cache
@require_http_methods(['POST', 'OPTIONS'])
def register(request):
    """RFC 7591 — Dynamic Client Registration (روابط الرجوع بتاعة Claude بس)."""
    _guard()
    if request.method == 'OPTIONS':
        return _cors(JsonResponse({}))
    ip = security.ip_of(request)
    if not security.hit('register', ip or '-'):
        return _err('slow_down', 'Too many registrations.', 429)
    data = _json_body(request)
    if data is None:
        return _err('invalid_client_metadata', 'Body must be a JSON object.')
    uris = data.get('redirect_uris') or []
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
        return _err('invalid_redirect_uri', 'redirect_uris is required.')
    bad = [u for u in uris if not _allowed_redirect(u)]
    if bad:
        security.audit(request, 'oauth.register', ok=False, arguments={'redirect_uris': uris},
                       summary='redirect_uri not allowed')
        return _err('invalid_redirect_uri', 'This redirect_uri is not allowed on this server.')
    method = data.get('token_endpoint_auth_method') or 'none'
    if method not in ('none', 'client_secret_post', 'client_secret_basic'):
        return _err('invalid_client_metadata', 'Unsupported token_endpoint_auth_method.')
    secret = new_secret() if method != 'none' else ''
    client = OAuthClient.objects.create(
        client_id=new_secret(18), client_secret_hash=token_hash(secret) if secret else '',
        client_name=str(data.get('client_name') or '')[:120], redirect_uris=uris, created_ip=ip)
    security.audit(request, 'oauth.register', arguments={'client_name': client.client_name},
                   summary=f'client {client.client_id}')
    body = {
        'client_id': client.client_id,
        'client_id_issued_at': int(client.created_at.timestamp()),
        'client_name': client.client_name,
        'redirect_uris': uris,
        'grant_types': ['authorization_code', 'refresh_token'],
        'response_types': ['code'],
        'token_endpoint_auth_method': method,
    }
    if secret:
        body['client_secret'] = secret
        body['client_secret_expires_at'] = 0
    return _cors(JsonResponse(body, status=201))


def _redirect_with(uri, **params):
    sep = '&' if urlsplit(uri).query else '?'
    return HttpResponseRedirect(f"{uri}{sep}{urlencode({k: v for k, v in params.items() if v})}")


@never_cache
@require_http_methods(['GET', 'POST'])
def authorize(request):
    """صفحة «اسمح لـ Claude» — لازم سوبر أدمن داخل بنفسه ويوافق بإيده."""
    _guard()
    p = request.POST if request.method == 'POST' else request.GET
    client = OAuthClient.objects.filter(client_id=p.get('client_id', '')).first()
    redirect_uri = p.get('redirect_uri', '')
    # عميل أو رابط رجوع غلط ⇒ مابنرجعش لأي رابط (ممكن يكون فخ) — صفحة خطأ بس
    if client is None or redirect_uri not in (client.redirect_uris or []) or not _allowed_redirect(redirect_uri):
        return render(request, 'claude_connector/authorize.html', {'error': True}, status=400)
    state = p.get('state', '')
    if p.get('response_type') != 'code':
        return _redirect_with(redirect_uri, error='unsupported_response_type', state=state)
    challenge, method = p.get('code_challenge', ''), p.get('code_challenge_method', '')
    if not challenge or method != 'S256' or not 43 <= len(challenge) <= 128:
        return _redirect_with(redirect_uri, error='invalid_request',
                              error_description='PKCE S256 is required', state=state)
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), LOGIN_URL)
    if not security.user_allowed(request.user):
        security.audit(request, 'oauth.authorize', user=request.user, ok=False, summary='user not allowed')
        return render(request, 'claude_connector/authorize.html', {'forbidden': True}, status=403)

    params = {k: p.get(k, '') for k in ('client_id', 'redirect_uri', 'response_type', 'state',
                                        'code_challenge', 'code_challenge_method', 'scope', 'resource')}
    if request.method == 'GET':
        return render(request, 'claude_connector/authorize.html', {
            'client': client, 'params': params, 'redirect_host': urlsplit(redirect_uri).hostname,
        })
    if p.get('decision') != 'allow':
        security.audit(request, 'oauth.authorize', user=request.user, ok=False, summary='denied by user')
        return _redirect_with(redirect_uri, error='access_denied', state=state)
    raw = new_secret()
    AuthorizationCode.objects.create(
        code_hash=token_hash(raw), client=client, user=request.user, redirect_uri=redirect_uri,
        code_challenge=challenge, scope=SCOPE, resource=p.get('resource', '')[:300],
        expires_at=timezone.now() + CODE_TTL)
    security.audit(request, 'oauth.authorize', user=request.user, summary=f'approved {client.client_id}')
    return _redirect_with(redirect_uri, code=raw, state=state)


def _client_from_request(request):
    """العميل + هل اتحقق من الـ secret (لو عنده واحد)."""
    cid, secret = request.POST.get('client_id', ''), request.POST.get('client_secret', '')
    auth = request.headers.get('Authorization', '')
    if auth.lower().startswith('basic '):
        try:
            cid, _, secret = base64.b64decode(auth[6:]).decode().partition(':')
        except Exception:
            return None
    client = OAuthClient.objects.filter(client_id=cid).first()
    if client is None:
        return None
    if client.client_secret_hash and not hmac.compare_digest(client.client_secret_hash, token_hash(secret)):
        return None
    return client


def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not verifier or not 43 <= len(verifier) <= 128:
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    return hmac.compare_digest(digest, challenge)


def _issue(client, user, scope):
    access, refresh = new_secret(), new_secret()
    now = timezone.now()
    tok = AccessToken.objects.create(
        access_hash=token_hash(access), refresh_hash=token_hash(refresh), client=client, user=user,
        scope=scope, access_expires_at=now + ACCESS_TTL, refresh_expires_at=now + REFRESH_TTL)
    return tok, {'access_token': access, 'token_type': 'Bearer',
                 'expires_in': int(ACCESS_TTL.total_seconds()), 'refresh_token': refresh, 'scope': scope}


@csrf_exempt
@never_cache
@require_http_methods(['POST', 'OPTIONS'])
def token(request):
    _guard()
    if request.method == 'OPTIONS':
        return _cors(JsonResponse({}))
    if not security.hit('token', security.ip_of(request) or '-'):
        return _err('slow_down', 'Too many requests.', 429)
    client = _client_from_request(request)
    if client is None:
        return _err('invalid_client', 'Unknown client or bad secret.', 401)
    grant = request.POST.get('grant_type', '')
    now = timezone.now()
    if grant == 'authorization_code':
        with transaction.atomic():
            code = (AuthorizationCode.objects.select_for_update().select_related('user')
                    .filter(code_hash=token_hash(request.POST.get('code', '')), client=client).first())
            if code is None or code.used or code.expires_at <= now:
                if code is not None and code.used:
                    # كود اتستخدم مرتين ⇒ غالباً اتسرق: نلغي التوكنات اللي طلعت منه
                    AccessToken.objects.filter(client=client, user=code.user, created_at__gte=code.created_at
                                               ).update(revoked=True)
                security.audit(request, 'oauth.token', ok=False, summary='bad or used code')
                return _err('invalid_grant', 'Code is invalid, expired or already used.')
            if code.redirect_uri != request.POST.get('redirect_uri', code.redirect_uri):
                return _err('invalid_grant', 'redirect_uri mismatch.')
            if not _pkce_ok(request.POST.get('code_verifier', ''), code.code_challenge):
                security.audit(request, 'oauth.token', user=code.user, ok=False, summary='PKCE failed')
                return _err('invalid_grant', 'PKCE verification failed.')
            code.used = True
            code.save(update_fields=['used'])
            if not security.user_allowed(code.user):
                return _err('invalid_grant', 'User is no longer allowed.')
            tok, body = _issue(client, code.user, code.scope)
        security.audit(request, 'oauth.token', token=tok, summary='issued')
        return _cors(JsonResponse(body))
    if grant == 'refresh_token':
        with transaction.atomic():
            old = (AccessToken.objects.select_for_update().select_related('user')
                   .filter(refresh_hash=token_hash(request.POST.get('refresh_token', '')), client=client).first())
            if old is None or old.revoked or old.refresh_expires_at <= now or not security.user_allowed(old.user):
                security.audit(request, 'oauth.refresh', ok=False, summary='bad refresh token')
                return _err('invalid_grant', 'Refresh token is invalid or expired.')
            old.revoked = True
            old.save(update_fields=['revoked'])
            tok, body = _issue(client, old.user, old.scope)
        security.audit(request, 'oauth.refresh', token=tok, summary='rotated')
        return _cors(JsonResponse(body))
    return _err('unsupported_grant_type', 'Use authorization_code or refresh_token.')


@csrf_exempt
@never_cache
@require_http_methods(['POST'])
def revoke(request):
    """RFC 7009 — Claude (أو أي حد معاه التوكن) يقدر يلغيه."""
    _guard()
    client = _client_from_request(request)
    raw = request.POST.get('token', '')
    if client is not None and raw:
        h = token_hash(raw)
        n = AccessToken.objects.filter(client=client).filter(access_hash=h).update(revoked=True) + \
            AccessToken.objects.filter(client=client).filter(refresh_hash=h).update(revoked=True)
        if n:
            security.audit(request, 'oauth.revoke', summary='revoked by client')
    return _cors(JsonResponse({}))
