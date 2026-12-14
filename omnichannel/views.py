"""
Central Omnichannel webhook (Deliverable 2).

A single public endpoint receives EVERY subscribed tenant's WhatsApp + Messenger
traffic (Meta calls the platform domain, not tenant subdomains). We:

  GET  → answer Meta's subscription handshake (hub.challenge) when hub.verify_token
         matches the platform token *or* any tenant's configured verify token.
  POST → parse the payload, route each message to its owning tenant, verify the
         per-tenant HMAC signature, and hand off to Celery. We always ack Meta
         with 200 within a few milliseconds so we never hit its ~20s timeout.
"""
from __future__ import annotations

import hmac
import json
import logging

from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .services import meta_api
from .services.routing import extract_comment_events, extract_inbound_messages, resolve_target

logger = logging.getLogger("mouss_tec_core")


def _first_delivery(kind: str, event_id: str) -> bool:
    """True the first time Meta delivers this message/comment id.

    Meta retries webhooks and can deliver the same event more than once; without
    this every re-delivery produced a second AI reply to the customer (and a
    second paid LLM call). If the cache is down we never drop a real message.
    """
    if not event_id:
        return True
    from django.core.cache import cache
    try:
        return bool(cache.add(f"omnichannel:seen:{kind}:{event_id}", 1, timeout=60 * 60 * 24))
    except Exception:  # noqa: BLE001
        return True


def _signature_accepted(target, raw_body: bytes, signature: str, kind: str) -> bool:
    """🐛 [FIX]: الشركة اللي مالهاش App Secret كانت إشعاراتها بتتقبل من غير توقيع — أي حد يعرف
    رقم الواتساب/الصفحة يقدر يبعت رسالة مزيّفة «من» أي رقم، فرقم الشركة يرد عليه بالذكاء
    الاصطناعي ويتخصم من رصيدها (وكمان التعليقات العامة). في الإنتاج: من غير App Secret = مرفوض."""
    schema = target.config.tenant.schema_name
    if target.app_secret:
        if meta_api.verify_signature(target.app_secret, raw_body, signature):
            return True
        logger.warning("omnichannel: bad signature for %s tenant=%s — dropping", kind, schema)
        return False
    if getattr(settings, "META_WEBHOOK_ALLOW_UNSIGNED", False):
        logger.warning("omnichannel: tenant=%s has no app secret — unsigned %s accepted (dev only)",
                       schema, kind)
        return True
    logger.error("omnichannel: tenant=%s has no app secret — unsigned %s rejected; "
                 "add the Meta App Secret in the channel settings", schema, kind)
    return False


@method_decorator(csrf_exempt, name="dispatch")
class OmnichannelWebhookView(View):
    http_method_names = ["get", "post"]

    # ── GET: Meta verification handshake ──────────────────────────────
    def get(self, request, *args, **kwargs):
        mode = request.GET.get("hub.mode")
        token = request.GET.get("hub.verify_token") or ""
        challenge = request.GET.get("hub.challenge", "")

        if mode == "subscribe" and token and self._verify_token_valid(token):
            logger.info("omnichannel: webhook verified by Meta")
            return HttpResponse(challenge, content_type="text/plain")

        logger.warning("omnichannel: webhook verification rejected (mode=%s)", mode)
        return HttpResponse("Verification failed", status=403)

    def _verify_token_valid(self, token: str) -> bool:
        platform = getattr(settings, "OMNICHANNEL_VERIFY_TOKEN", "")
        if platform and hmac.compare_digest(token, platform):
            return True
        # Fall back to a per-tenant token match.
        from .models import TenantChannelConfig
        return TenantChannelConfig.objects.filter(webhook_verify_token=token).exists()

    # ── POST: inbound messages ────────────────────────────────────────
    def post(self, request, *args, **kwargs):
        raw_body = request.body
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return HttpResponseBadRequest("Invalid JSON")

        signature = request.headers.get("X-Hub-Signature-256", "")

        for message in extract_inbound_messages(payload):
            try:
                self._route_and_dispatch(message, raw_body, signature)
            except Exception:  # one bad message must not drop the whole batch
                logger.exception("omnichannel: failed to dispatch a message")

        # 💬 Public post comments (FB feed / IG comments) → auto-reply.
        for comment in extract_comment_events(payload):
            try:
                self._route_and_dispatch_comment(comment, raw_body, signature)
            except Exception:  # one bad comment must not drop the whole batch
                logger.exception("omnichannel: failed to dispatch a comment")

        # Ack immediately — real work happens in Celery.
        return JsonResponse({"status": "ok"})

    def _route_and_dispatch(self, message, raw_body: bytes, signature: str) -> None:
        target = resolve_target(message)
        if target is None:
            logger.info(
                "omnichannel: no tenant for %s route_key=%s (unconfigured/disabled)",
                message.channel, message.route_key,
            )
            return
        config = target.config

        # Per-number signature verification. If an app secret is configured we
        # REQUIRE a valid signature.
        if not _signature_accepted(target, raw_body, signature, "message"):
            return

        # Gate on subscription + AI toggle + a usable token for this number.
        if not (config.subscription_is_valid and config.ai_enabled and target.access_token):
            logger.info(
                "omnichannel: tenant=%s not operational — ignoring inbound",
                config.tenant.schema_name,
            )
            return

        if not _first_delivery("msg", message.message_id):
            logger.info("omnichannel: duplicate delivery of %s — already handled", message.message_id)
            return

        from .tasks import process_inbound_message
        process_inbound_message.delay(
            config_id=config.pk,
            channel=message.channel,
            sender_id=message.sender_id,
            text=message.text,
            message_id=message.message_id,
            sender_name=message.sender_name,
            access_token=target.access_token,
            phone_number_id=target.phone_number_id,
            media_type=message.media_type,
            media_id=message.media_id,
            media_url=message.media_url,
            media_mime=message.media_mime,
        )

    def _route_and_dispatch_comment(self, comment, raw_body: bytes, signature: str) -> None:
        """Route a public comment to its tenant and dispatch an auto-reply."""
        target = resolve_target(comment)  # InboundComment has .channel + .route_key
        if target is None:
            logger.info(
                "omnichannel: no tenant for comment %s route_key=%s",
                comment.channel, comment.route_key,
            )
            return
        config = target.config

        if not _signature_accepted(target, raw_body, signature, "comment"):
            return

        if not (config.subscription_is_valid and config.ai_enabled and target.access_token):
            return

        if not _first_delivery("comment", comment.comment_id):
            logger.info("omnichannel: duplicate delivery of comment %s — skipped", comment.comment_id)
            return

        from .tasks import process_comment
        process_comment.delay(
            config_id=config.pk,
            channel=comment.channel,
            comment_id=comment.comment_id,
            text=comment.text,
            from_id=comment.from_id,
            from_name=comment.from_name,
            post_id=comment.post_id,
            access_token=target.access_token,
        )
