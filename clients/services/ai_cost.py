"""💸 تكلفة الذكاء الاصطناعي لكل شركة — صف لكل نداء (AILimitTracker «llm_text») وحسبته بالدولار.

* ``record()``: النداء بيتسجّل على الشركة اللي الكود شغال جوه schema بتاعتها (طلب أو schema_context).
  مابيوقفش النداء أبداً، ونداءات الـ public مابتتسجّلش.
* ``usd()``: سعر النداء — موديلات جيميناي بسعر الداخل والخارج لكل موديل (والتوكنز اللي جت من الكاش
  بعُشر السعر)، وباقي المزوّدين بسعر واحد للمليون توكن. الأسعار في الإعدادات (AI_COST_*).
* ``robot_month()``: استهلاك موس (النداءات اللي caller بتاعها «robot:…») لكل شركة في شهر —
  كام سؤال، وبكام، والسؤال الواحد بكام. ده اللي بيتحدد عليه سعر اشتراك موس.
* 🎙️ جيميناي لايف (``live`` في البيانات): الصوت غالي عن الكلام (الداخل ×٤ والخارج ×~٣) — فكل نوع بسعره
  (LIVE_RATES). ولو جوجل مابعتش التقسيم، الكل بيتحسب بسعر الصوت (الأغلى: مانقلّلش التكلفة على نفسنا).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal

logger = logging.getLogger('mouss_tec_core')

ROBOT = 'robot:'
ROBOT_QUESTION = 'robot:understand'     # موس بيفهم كل جملة اتقالتله مرة — يعني عدّاد أسئلة

# جيميناي بسعر كل موديل: (جزء من اسم الموديل، دولار للمليون داخل، دولار للمليون خارج) — أول واحد يطابق.
# أسعار جوجل العادية من يناير 2027 (الافتتاحي لحد آخر 2026 نصّها). الإعدادات (AI_COST_GEMINI_MODELS) تغطّي عليها.
GEMINI_MODELS = (
    ('tts', 1.00, 18.00),
    ('2.5-flash-lite', 0.10, 0.40),
    ('flash-lite', 0.30, 2.50),
    ('2.5-flash', 0.30, 2.50),
    ('flash', 1.50, 7.50),
)
CACHED_RATIO = 0.1                      # التوكنز اللي جت من الكاش بعُشر السعر
# 🎙️ جيميناي لايف (gemini-3.8-live): دولار للمليون لكل نوع — الإعدادات (AI_COST_GEMINI_LIVE) تغطّي عليها.
LIVE_RATES = {'text_in': 0.75, 'audio_in': 3.00, 'video_in': 1.00, 'text_out': 4.50, 'audio_out': 12.00}
PROVIDER_RATES = {'together': 0.88, 'gemini': 0.30, 'openai': 0.30}   # دولار للمليون (داخل+خارج) لو مفيش موديل


def record(provider, model, tokens_in, tokens_out, *, caller, cached=0, detail=None):
    tokens_in, tokens_out, cached = int(tokens_in or 0), int(tokens_out or 0), int(cached or 0)
    if not (tokens_in or tokens_out):
        return
    try:
        from django.db import connection

        from clients.models import AILimitTracker, Client
        schema = getattr(connection, 'schema_name', 'public')
        if schema == 'public':
            return
        tenant = getattr(connection, 'tenant', None)
        if not getattr(tenant, 'pk', None) or getattr(tenant, 'schema_name', schema) != schema:
            tenant = Client.objects.filter(schema_name=schema).first()   # schema_context: FakeTenant من غير pk
        if tenant is None:
            return
        meta = {'provider': provider, 'model': str(model or ''), 'tokens_in': tokens_in,
                'tokens_out': tokens_out, 'caller': caller}
        if cached:
            meta['cached'] = cached
        if isinstance(detail, dict):
            meta.update({k: v for k, v in detail.items() if k not in meta})
        AILimitTracker.objects.create(tenant=tenant, action_type='llm_text', metadata=meta)
    except Exception:  # noqa: BLE001 — التسجيل مايبوّظش الرد
        logger.debug("[AI USAGE] record failed", exc_info=True)


def usd(meta, settings=None) -> float:
    """تكلفة نداء واحد بالدولار من بياناته (المزوّد، الموديل، التوكنز)."""
    if settings is None:
        from django.conf import settings
    meta = meta or {}
    tokens_in, tokens_out = int(meta.get('tokens_in') or 0), int(meta.get('tokens_out') or 0)
    provider, model = meta.get('provider'), str(meta.get('model') or '').lower()
    if meta.get('live'):
        return _live_usd(meta, tokens_in, tokens_out, settings)
    if provider == 'gemini' and model:
        for needle, price_in, price_out in getattr(settings, 'AI_COST_GEMINI_MODELS', GEMINI_MODELS):
            if needle in model:
                cached = min(int(meta.get('cached') or 0), tokens_in)
                ratio = float(getattr(settings, 'AI_COST_CACHED_RATIO', CACHED_RATIO))
                return ((tokens_in - cached) * price_in + cached * price_in * ratio
                        + tokens_out * price_out) / 1_000_000
    rate = float({**PROVIDER_RATES, **getattr(settings, 'AI_COST_USD_PER_MTOK', {})}.get(provider, 0.88))
    return (tokens_in + tokens_out) / 1_000_000 * rate


def _live_usd(meta, tokens_in, tokens_out, settings) -> float:
    rates = {**LIVE_RATES, **getattr(settings, 'AI_COST_GEMINI_LIVE', {})}
    if not meta.get('split'):                       # مفيش تقسيم من جوجل: كله بسعر الصوت
        return (tokens_in * rates['audio_in'] + tokens_out * rates['audio_out']) / 1_000_000
    cached = min(int(meta.get('cached') or 0), tokens_in)
    audio_in = min(int(meta.get('in_audio') or 0), tokens_in - cached)
    video_in = min(int(meta.get('in_video') or 0), tokens_in - cached - audio_in)
    text_in = tokens_in - cached - audio_in - video_in
    audio_out = min(int(meta.get('out_audio') or 0), tokens_out)
    ratio = float(getattr(settings, 'AI_COST_CACHED_RATIO', CACHED_RATIO))
    return (text_in * rates['text_in'] + cached * rates['text_in'] * ratio + audio_in * rates['audio_in']
            + video_in * rates['video_in'] + audio_out * rates['audio_out']
            + (tokens_out - audio_out) * rates['text_out']) / 1_000_000


def fx(settings=None) -> Decimal:
    if settings is None:
        from django.conf import settings
    return Decimal(str(getattr(settings, 'AI_COST_USD_TO_EGP', 55.0)))


def is_question(meta) -> bool:
    """جملة اتقالت لموس: فهمها (robot:understand)، أو 🎙️ جملة لايف مااتعلّمش منها (اللي اتعلّم منها اتعدّت هناك)."""
    meta = meta or {}
    return meta.get('caller') == ROBOT_QUESTION or bool(meta.get('question'))


def robot_month(year, month, tenant_ids=None) -> dict:
    """{tenant_id: {'questions', 'calls', 'usd', 'egp', 'per_question'}} لنداءات موس في الشهر."""
    from clients.models import AILimitTracker

    qs = AILimitTracker.objects.filter(action_type='llm_text', used_at__year=year, used_at__month=month,
                                       metadata__caller__startswith=ROBOT)
    if tenant_ids is not None:
        qs = qs.filter(tenant_id__in=tenant_ids)
    rows = defaultdict(lambda: {'questions': 0, 'calls': 0, 'usd': 0.0})
    for tenant_id, meta in qs.values_list('tenant_id', 'metadata').iterator(chunk_size=2000):
        r = rows[tenant_id]
        r['calls'] += 1
        r['usd'] += usd(meta)
        if is_question(meta):
            r['questions'] += 1
    rate = fx()
    out = {}
    for tenant_id, r in rows.items():
        egp = (Decimal(str(r['usd'])) * rate).quantize(Decimal('0.01'))
        per = (egp / r['questions']).quantize(Decimal('0.01')) if r['questions'] else None
        out[tenant_id] = {**r, 'egp': egp, 'per_question': per}
    return out
