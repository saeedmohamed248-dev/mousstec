"""
robot/audio.py — speech-to-text (mic) and text-to-speech (amp) for the robot.

The INMP441 mic streams PCM/audio up; the MAX98357A amp plays synthesized
speech. Both are behind pluggable providers so the system runs without heavy
deps and upgrades by installing a library or setting an API key.

  * transcribe(audio_bytes, language) → text ("" if unavailable)
  * synthesize(text, language)        → audio bytes (mp3) or None

Providers (env `ROBOT_STT_PROVIDER` / `ROBOT_TTS_PROVIDER`):
  STT: "gemini" (the ERP Gemini key, over the Gemini REST API) | "none"
  TTS: "azure" (the same Microsoft neural voices over Azure's API, with the
         ROBOT_AZURE_SPEECH_KEY the teachers use — the fastest)
       | "edge" (Microsoft neural voices, an Egyptian one for Arabic; no key)
       | "gtts" (Google Translate's voice, Arabic without the Egyptian accent)
       | "none". "auto" tries azure (when its key is set), then edge, then gtts.

If a provider isn't available the functions degrade gracefully: `/voice/` still
works when the caller posts a ready `transcript`, and `/speak/` returns 204.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import struct
from typing import Optional

from . import health

logger = logging.getLogger(__name__)

STT_PROVIDER = os.getenv("ROBOT_STT_PROVIDER", "auto").lower()
TTS_PROVIDER = os.getenv("ROBOT_TTS_PROVIDER", "auto").lower()


# ---------------------------------------------------------------------------
# G.711 µ-law — what the robot sends and plays over a slow line
# ---------------------------------------------------------------------------
# One byte a sample instead of two: the question going up and the answer
# coming down are half the size, at the quality the bridge's DAC path already
# played replies at. Bit-for-bit the firmware's muEncode/muDecode
# (robot/tests/test_firmware_codec.py compiles those and compares).

ULAW = "ulaw"
PCM = "pcm"
_WAV_PCM, _WAV_ULAW = 1, 7


def _ulaw_decode_table():
    table = []
    for u in range(256):
        u = ~u & 0xFF
        exp, mant = (u >> 4) & 7, u & 0x0F
        v = (((mant << 3) + 0x84) << exp) - 0x84
        table.append(-v if u & 0x80 else v)
    return table


_ULAW_DECODE = _ulaw_decode_table()


def ulaw_encode(pcm: bytes) -> bytes:
    """16-bit little-endian PCM → µ-law bytes."""
    import numpy as np

    s = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.int32)
    sign = np.where(s < 0, 0x80, 0)
    v = np.minimum(np.abs(s), 32635) + 0x84
    exp = np.frexp(v.astype(np.float64))[1] - 8          # highest bit − 7, exact
    mant = (v >> (exp + 3)) & 0x0F
    return (~(sign | (exp << 4) | mant) & 0xFF).astype(np.uint8).tobytes()


def ulaw_decode(data: bytes) -> bytes:
    """µ-law bytes → 16-bit little-endian PCM."""
    import numpy as np

    table = np.array(_ULAW_DECODE, dtype="<i2")
    return table[np.frombuffer(data, dtype=np.uint8)].tobytes()


def make_wav(samples: bytes, rate: int = 16000, codec: str = PCM) -> bytes:
    """A mono WAV around `samples` (16-bit PCM, or µ-law bytes)."""
    tag, bits = (_WAV_ULAW, 8) if codec == ULAW else (_WAV_PCM, 16)
    align = bits // 8
    return (b"RIFF" + struct.pack("<I", 36 + len(samples)) + b"WAVE"
            + b"fmt " + struct.pack("<IHHIIHH", 16, tag, 1, rate, rate * align, align, bits)
            + b"data" + struct.pack("<I", len(samples)) + samples)


def wav_parts(data: bytes):
    """(format tag, sample rate, sample bytes) of a WAV, or None."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    fmt, pos = None, 12
    while pos + 8 <= len(data):
        chunk, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if chunk == b"data" and (size == 0 or pos + 8 + size > len(data)):
            size = len(data) - pos - 8      # ffmpeg writing to a pipe can't fill sizes in
        body = data[pos + 8:pos + 8 + size]
        if chunk == b"fmt " and len(body) >= 16:
            fmt = struct.unpack("<HHIIHH", body[:16])
        elif chunk == b"data" and fmt:
            return fmt[0], fmt[2], body
        pos += 8 + size + (size & 1)
    return None


def as_pcm_wav(data: bytes) -> bytes:
    """A µ-law WAV from the robot as the 16-bit PCM WAV speech-to-text takes;
    anything else unchanged."""
    parts = wav_parts(data)
    if parts and parts[0] == _WAV_ULAW:
        return make_wav(ulaw_decode(parts[2]), parts[1], PCM)
    return data


def _peak_normalized(pcm: bytes, target: float = 0.85, max_gain: float = 4.0) -> bytes:
    """Loudest sample at `target` of full scale (gain capped). The bridge used
    to do this after downloading the whole reply; done here, it can start
    playing the first bytes that arrive."""
    import numpy as np

    s = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    peak = float(np.abs(s).max()) if s.size else 0.0
    if peak < 1:
        return pcm
    gain = min(max_gain, target * 32767 / peak)
    return np.clip(s * gain, -32768, 32767).astype("<i2").tobytes()


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------

class SttUnavailable(Exception):
    """Speech-to-text couldn't run: no key, or Gemini unreachable / erroring."""


def transcribe(audio_bytes: bytes, language: str = "ar", *, name: str = "موس",
               strict: bool = False, hints: Optional[list] = None, budget: float = 0) -> str:
    """Transcribe spoken audio to text. Returns '' when no provider is available.

    `name` is the robot's wake name: told to the model, it spells it the way
    the wake-name check expects instead of a near miss («موز», "Moose").
    `strict` raises SttUnavailable instead of returning '' when speech-to-text
    itself failed, so a clip recorded offline is kept and retried rather than
    taken for silence. `hints`: what the shop sells, spelled as the shop
    spells it («فلتر زيت», «E90»), so it's written so when it's said.
    `budget`: seconds for every model together (speech-to-text's own by default).
    """
    if not audio_bytes:
        return ""
    provider = STT_PROVIDER
    if provider in ("auto", "gemini") and _gemini_key():
        return _gemini_transcribe(audio_bytes, language, name or "موس", strict=strict, hints=hints,
                                  budget=budget) or ""
    # 🐛 [FIX]: من غير مفتاح كان الروبوت بيطرش في صمت — ولا سطر في اللوج يقول ليه،
    # فـ `logs web | grep "robot STT"` كان بيطلع فاضي زي ما يكون كل حاجة تمام.
    logger.warning("robot STT: no speech-to-text provider (GEMINI_API_KEY is empty, "
                   "ROBOT_STT_PROVIDER=%s): the robot can't hear", provider)
    if strict:
        raise SttUnavailable("no speech-to-text provider configured")
    return ""


def _gemini_key() -> str:
    try:
        from django.conf import settings
        return str(getattr(settings, "GEMINI_API_KEY", "") or "").strip()
    except Exception:
        return ""


def gemini_key() -> str:
    """The Gemini key, '' when there's none (robot/teachers.py: the last teacher)."""
    return _gemini_key()


_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_STT_TIMEOUT = 6           # per model; a hung one used to hold the answer 15 s
# 🐛 [FIX]: 20 s all together while «مخ موس» waits 15 s for /voice/: it gave up
# («Read timed out») before the server did. Under its wait, with room to answer.
_STT_BUDGET = 10
_STT_PROMPT = (
    "Transcribe this audio verbatim. Reply with ONLY the transcription "
    "text, no quotes, no commentary. The speaker is in an Egyptian car-parts "
    "shop and speaks Egyptian Arabic or English, often mixing both: write "
    "Arabic speech in Arabic script and English speech in English letters. "
    "The robot listening is called «{name}»: people call it with «يا {name}» "
    "(\"Hey …\" in English). Whenever its name is said, write it exactly as "
    "«{name}», in Arabic letters."
)


def _stt_models() -> list[str]:
    """Models to try, in order. A retired model answers 404 and the next one
    is tried, so one model being withdrawn doesn't make the robot deaf: the
    old hard-coded "gemini-2.0-flash" did exactly that.
    """
    try:
        from django.conf import settings
        platform = str(getattr(settings, "OMNICHANNEL_GEMINI_MODEL", "") or "").strip()
    except Exception:
        platform = ""
    # flash-lite: the fastest, and its own free quota when the others' is used up.
    candidates = [os.getenv("ROBOT_STT_MODEL", "").strip(), platform,
                  "gemini-3.6-flash", "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash"]
    models: list[str] = []
    for model in candidates:
        if model and model not in models:
            models.append(model)
    return models


# Models that refused thinking off (a "thinking only" model answers 400):
# asked without it from then on.
_THINKING_REQUIRED: set = set()
# ⚡ Models that refused budget 0 but think lightly («thinkingLevel»: Gemini 3): the lightest level
#    they took. Full thinking costs seconds before every answer; minimal is near no thinking.
_THINKING_LEVEL: dict = {}
_LEVELS = ("minimal", "low")

# ⚡ One kept-alive connection to Google for every call: a fresh TLS handshake to Google before
#    each sentence (STT, understanding, the answer, the voice) cost ~0.3–1 s each from Egypt.
_SESSION = None
_REAL_POST = None


def _post(*args, **kwargs):
    """requests.post over the shared keep-alive session (tests that patch requests.post still see it)."""
    global _SESSION, _REAL_POST
    import requests
    if _REAL_POST is None:
        _REAL_POST = requests.post
    if requests.post is not _REAL_POST:           # patched: a test is watching the calls
        return requests.post(*args, **kwargs)
    if _SESSION is None:
        _SESSION = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=8)
        _SESSION.mount("https://", adapter)
    return _SESSION.post(*args, **kwargs)

# Model health, per process. In the shop's logs every sentence went
# gemini-3.6-flash → 429/503, gemini-flash-latest → 503 or no answer for 15 s,
# and only then to the model that worked: seconds before every answer. So the
# model that answered last is asked first, and one that just failed rests
# (it's still tried, last, if nothing else is left).
_REST_SECONDS = {404: 6 * 3600, 429: 600, "timeout": 300}
_REST_DEFAULT = 120                  # 5xx: overloaded, try again soon
_model_rest: dict = {}               # model → time.monotonic() it may be tried again
_last_ok = {"model": ""}


def _forget_model_health():
    _THINKING_LEVEL.clear()
    _model_rest.clear()
    _last_ok["model"] = ""


def _rest(model: str, reason, body: str = "") -> None:
    import re
    import time

    seconds = _REST_SECONDS.get(reason, _REST_DEFAULT)
    if reason == 429:                # Google says when the quota frees up
        m = re.search(r'"retryDelay"\s*:\s*"(\d+)(?:\.\d+)?s"', body or "")
        if m:
            seconds = min(max(int(m.group(1)), 30), 3600)
    _model_rest[model] = time.monotonic() + seconds


def _models_in_order() -> list:
    import time

    models = _stt_models()
    if _last_ok["model"] in models:
        models.remove(_last_ok["model"])
        models.insert(0, _last_ok["model"])
    now = time.monotonic()
    awake = [m for m in models if _model_rest.get(m, 0) <= now]
    return awake + [m for m in models if m not in awake]


def note_usage(what: str, model: str, data) -> None:
    """🧾 نداء جيميناي اتحسب على المحل (clients/services/ai_cost.py) — صفحة «تكلفة الذكاء الاصطناعي»
    وتبويب الاشتراكات في متجر الروبوتات. الموديل الحقيقي من modelVersion (الـ latest بيتغيّر). مايوقفش الروبوت أبداً."""
    try:
        meta = (data or {}).get("usageMetadata") or {}
        if not meta:
            return
        from clients.services.ai_cost import record
        record("gemini", str((data or {}).get("modelVersion") or model), meta.get("promptTokenCount"),
               int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0),
               caller=f"robot:{(what or 'stt').lower()}", cached=meta.get("cachedContentTokenCount"))
    except Exception:  # noqa: BLE001
        logger.debug("robot: usage not recorded", exc_info=True)


def gemini_generate(parts: list, *, what: str = "STT", strict: bool = False,
                    tools: Optional[list] = None, sources: Optional[list] = None,
                    timeout: float = 0, budget: float = 0, prefer: str = "", json_out: bool = False) -> str:
    """Text Gemini answers for `parts` (a prompt, audio, …), or '' when it
    can't (`strict`: raise SttUnavailable instead). Tries each of
    `_stt_models()` in turn.

    `tools=[{"google_search": {}}]` lets it look things up on the internet;
    the pages it read are added to `sources` ([{"title", "uri"}]).
    `timeout` (one model) and `budget` (all of them), in seconds: tighter
    than speech-to-text's for an answer a customer stands waiting for.
    `prefer`: a model asked first while it isn't resting (ROBOT_REPLY_MODEL
    for the robot's answers). `json_out`: the answer is JSON (robot/understand.py).

    Plain REST like the rest of the ERP's Gemini calls: the robot used the
    google-generativeai SDK, which isn't in the image, so every clip came
    back empty and the robot never answered anyone.

    Thinking is switched off: writing down what was said, translating one
    reply or a two-line answer gains nothing from it, and it cost seconds
    before every answer the robot gave.
    """
    import requests

    key = _gemini_key()
    if not key:
        if strict:
            raise SttUnavailable("no Gemini key")
        return ""
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        # Room for a model that thinks anyway (it spends tokens before the text).
        "generationConfig": {"temperature": 0, "maxOutputTokens": 2048,
                             **({"responseMimeType": "application/json"} if json_out else {})},
    }
    if tools:
        payload["tools"] = tools
    fast = {**payload, "generationConfig": {**payload["generationConfig"],
                                            "thinkingConfig": {"thinkingBudget": 0}}}
    import time
    started = time.monotonic()
    failed = []                          # «gemini-x 429» — what to tell when all of them fail
    models = _models_in_order()
    if prefer and _model_rest.get(prefer, 0) <= time.monotonic():
        models = [prefer] + [m for m in models if m != prefer]
    if budget:
        # 🐛 [FIX]: موديل مبيقبلش يقفل التفكير بياخد ثواني يفكر قبل الرد، فبيعدّي المهلة القصيرة
        # والرد بيضيع. لما المهلة ضيقة (رد والزبون واقف) هو الأخير.
        slow = {m for m in _THINKING_REQUIRED if m not in _THINKING_LEVEL}   # (light thinking isn't slow)
        models = [m for m in models if m not in slow] + [m for m in models if m in slow]
    for model in models:
        if time.monotonic() - started > (budget or _STT_BUDGET):
            break
        url = _GEMINI_URL.format(model=model)
        try:
            if model in _THINKING_LEVEL:
                body = _leveled(payload, _THINKING_LEVEL[model])
            else:
                body = payload if model in _THINKING_REQUIRED else fast
            resp = _post(url, params={"key": key}, json=body, timeout=timeout or _STT_TIMEOUT)
            if resp.status_code == 400 and body is fast and "thinking" in resp.text.lower():
                # ⚡ مش بيقفل التفكير؟ جرّب أخف مستوى تفكير قبل التفكير الكامل (ثواني قبل كل رد).
                _THINKING_REQUIRED.add(model)
                for level in _LEVELS:
                    resp = _post(url, params={"key": key}, json=_leveled(payload, level),
                                 timeout=timeout or _STT_TIMEOUT)
                    if resp.status_code != 400:
                        _THINKING_LEVEL[model] = level
                        break
                else:
                    resp = _post(url, params={"key": key}, json=payload, timeout=timeout or _STT_TIMEOUT)
        except requests.ConnectionError as exc:
            # No route to Google at all: the next model won't fare better.
            # (The URL in the message has the key in it: scrubbed, like every log of it here.)
            logger.warning("robot %s: Gemini unreachable (%s): %s", what, model, health.scrub(exc))
            health.note("gemini", False, code="network", detail=f"{model}: {exc}")
            if strict:
                raise SttUnavailable(health.scrub(exc)) from exc
            return ""
        except requests.Timeout as exc:
            # 🐛 [FIX]: a model that doesn't answer in time is overloaded, not
            # the internet: it used to end the whole try (the robot "heard
            # nothing") although the next model was answering fine.
            logger.warning("robot %s: %s didn't answer in time, trying the next: %s", what, model,
                           health.scrub(exc))
            _rest(model, "timeout")
            failed.append(f"{model} timeout")
            continue
        except requests.RequestException as exc:
            logger.warning("robot %s: Gemini unreachable (%s): %s", what, model, health.scrub(exc))
            health.note("gemini", False, code="network", detail=f"{model}: {exc}")
            if strict:
                raise SttUnavailable(health.scrub(exc)) from exc
            return ""
        if resp.status_code != 200:
            logger.warning("robot %s: %s answered %s: %s", what, model, resp.status_code,
                           resp.text[:200])
            if resp.status_code in (404, 429) or resp.status_code >= 500:
                _rest(model, resp.status_code if resp.status_code in (404, 429) else "5xx", resp.text)
            failed.append(f"{model} {resp.status_code}")
            continue
        try:
            data = resp.json()
            candidate = data["candidates"][0]
            reply_parts = candidate["content"]["parts"]
        except (ValueError, KeyError, IndexError, TypeError):
            logger.warning("robot %s: unexpected reply from %s: %s", what, model, resp.text[:200])
            continue
        note_usage(what, model, data)
        _last_ok["model"] = model
        _model_rest.pop(model, None)
        health.note("gemini", True, detail=model)
        if sources is not None:
            sources.extend(_grounding_sources(candidate))
        return " ".join(p.get("text", "") for p in reply_parts if not p.get("thought")).strip()
    if failed:
        # What the owner can act on first: the quota, then a model gone, then the rest.
        codes = [f.rsplit(" ", 1)[-1] for f in failed]
        code = "429" if "429" in codes else "404" if set(codes) == {"404"} else codes[-1]
        health.note("gemini", False, code=code, detail=", ".join(failed))
    if strict:
        raise SttUnavailable("every Gemini model failed: " + (", ".join(failed) or "out of time"))
    return ""


def _leveled(payload: dict, level: str) -> dict:
    return {**payload, "generationConfig": {**payload["generationConfig"],
                                            "thinkingConfig": {"thinkingLevel": level}}}


def _grounding_sources(candidate) -> list:
    """The web pages a Google-Search-grounded answer was built from."""
    meta = (candidate or {}).get("groundingMetadata") or {}
    out = []
    for chunk in meta.get("groundingChunks") or []:
        web = (chunk or {}).get("web") or {}
        title, uri = str(web.get("title") or "").strip(), str(web.get("uri") or "").strip()
        if (title or uri) and all(o["uri"] != uri or o["title"] != title for o in out):
            out.append({"title": title, "uri": uri})
    return out


_STT_HINTS = ("\nWhat this shop sells, spelled the way the shop spells it — when one of "
              "these is said, write it exactly so: {names}")
_STT_HINTS_MOST = 120                # names: a page of text, a fraction of a cent


def _gemini_transcribe(audio_bytes: bytes, language: str, name: str = "موس",
                       strict: bool = False, hints: Optional[list] = None, budget: float = 0) -> str:
    """Transcribe a WAV clip with Gemini (it understands audio inline).

    The robot sends µ-law to halve the upload; Gemini gets 16-bit PCM."""
    audio_bytes = as_pcm_wav(audio_bytes)
    prompt = _STT_PROMPT.format(name=name)
    names = [" ".join(str(h).split())[:60] for h in (hints or []) if str(h).strip()][:_STT_HINTS_MOST]
    if names:
        prompt += _STT_HINTS.format(names=" · ".join(names))
    return gemini_generate([
        {"text": prompt},
        {"inline_data": {"mime_type": "audio/wav",
                         "data": base64.b64encode(audio_bytes).decode("ascii")}},
    ], strict=strict, budget=budget, timeout=min(budget, _STT_TIMEOUT) if budget else 0)


# ---------------------------------------------------------------------------
# Text-to-speech
# ---------------------------------------------------------------------------

def synthesize(text: str, language: str = "ar") -> Optional[bytes]:
    """Synthesize speech audio (mp3 bytes) for the amp, or None if unavailable."""
    return _synthesize_with(text, language)[0]


def _synthesize_with(text: str, language: str = "ar"):
    """(mp3 bytes or None, the provider that made them)."""
    if not text:
        return None, ""
    from .language import detect, egyptian_numbers, speakable
    if detect(text) == "ar":
        text = egyptian_numbers(speakable(text))
    provider = TTS_PROVIDER
    if provider in ("auto", "edge"):
        audio = _edge_synthesize(text)
        if audio:
            return audio, "edge"
    if provider in ("auto", "gtts"):
        audio = _gtts_synthesize(text, language)
        if audio:
            return audio, "gtts"
    return None, ""


# Egyptian Arabic and English neural voices (Shakir / Salma are the Egyptian
# ones; `edge-tts --list-voices` lists the rest).
_EDGE_VOICES = {"ar": ("ROBOT_TTS_VOICE_AR", "ar-EG-ShakirNeural"),
                "en": ("ROBOT_TTS_VOICE_EN", "en-US-GuyNeural")}
_EDGE_TIMEOUT = 12          # then gTTS gets its turn; the robot waits 30 s in all


def _edge_synthesize(text: str) -> Optional[bytes]:
    """Edge's neural voice for the text's language as mp3, or None.

    Run on a worker thread with its own event loop and a hard deadline: the
    library's own stream_sync() waits forever when the connection fails, and
    the robot must fall back to gTTS rather than hang.
    """
    try:
        import edge_tts
    except ImportError:
        return None
    import asyncio
    import concurrent.futures
    from .language import detect

    env, default = _EDGE_VOICES[detect(text)]
    voice = os.getenv(env, "").strip() or default

    async def collect() -> bytes:
        audio = bytearray()
        speech = edge_tts.Communicate(text, voice, connect_timeout=5, receive_timeout=10)
        async for chunk in speech.stream():
            if chunk["type"] == "audio":
                audio += chunk["data"]
        return bytes(audio)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(asyncio.run, collect()).result(timeout=_EDGE_TIMEOUT) or None
    except Exception as exc:
        logger.warning("robot TTS: edge voice %s failed, using gTTS: %s", voice, exc)
        return None
    finally:
        pool.shutdown(wait=False)


# Azure's own neural voices — the same Shakir / Salma edge-tts reaches — over
# its REST API with the shop's Speech key (the teachers' key, robot/teachers.py),
# straight as PCM at the robot's rate: no MP3, no ffmpeg.
# 🐛 [FIX]: in the shop's log every answer the server voiced took 3–5 s of
# edge-tts («voice=3086», «voice=5046»): a new websocket and TLS handshake per
# piece, then ffmpeg. Azure answers a sentence in well under a second.
_AZURE_TTS_TIMEOUT = 6
_AZURE_TTS_FORMATS = {8000: "raw-8khz-16bit-mono-pcm", 16000: "raw-16khz-16bit-mono-pcm",
                      24000: "raw-24khz-16bit-mono-pcm", 48000: "raw-48khz-16bit-mono-pcm"}
_AZURE_TTS_REST_S = 600              # a wrong key or a used-up month: edge for a while, no wasted trip
_azure_tts_rest = {"until": 0.0}


def _azure_tts_ready() -> bool:
    import time

    # (ROBOT_TTS_PROVIDER=gemini: Azure is its stand-in when Gemini's voice can't)
    return (TTS_PROVIDER in ("auto", "azure", "gemini")
            and bool(os.getenv("ROBOT_AZURE_SPEECH_KEY", "").strip())
            and bool(os.getenv("ROBOT_AZURE_SPEECH_REGION", "").strip())
            and time.monotonic() >= _azure_tts_rest["until"])


def _azure_pcm(text: str, rate: int) -> Optional[bytes]:
    """16-bit PCM at `rate` of `text` in Azure's neural voice, or None (not set
    up, a rate it doesn't make, or it failed — edge then)."""
    fmt = _AZURE_TTS_FORMATS.get(rate)
    if not text or not fmt or not _azure_tts_ready():
        return None
    import time
    from xml.sax.saxutils import escape

    import requests

    from .language import detect, egyptian_numbers, speakable

    lang = detect(text)
    if lang == "ar":
        text = egyptian_numbers(speakable(text))
    env, default = _EDGE_VOICES[lang]
    voice = os.getenv(env, "").strip() or default
    locale = "-".join(voice.split("-")[:2])
    ssml = (f"<speak version='1.0' xml:lang='{escape(locale)}'>"
            f"<voice name='{escape(voice)}'>{escape(text)}</voice></speak>")
    region = os.getenv("ROBOT_AZURE_SPEECH_REGION", "").strip()
    try:
        resp = _post(
            f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
            headers={"Ocp-Apim-Subscription-Key": os.getenv("ROBOT_AZURE_SPEECH_KEY", "").strip(),
                     "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": fmt,
                     "User-Agent": "mouss-robot"},
            data=ssml.encode("utf-8"), timeout=_AZURE_TTS_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning("robot TTS: Azure voice failed, using edge: %s", exc)
        health.note("azure_tts", False, code=health.code_of(exc), detail=str(exc))
        return None
    if resp.status_code == 200 and not resp.content:
        # 🐛 [FIX]: from the shop's log — «Azure — الصوت ✗ 200 · رجّعت خطأ 200»: Azure answered, with
        # no sound for this one sentence, and the card said the voice was down. It isn't: this
        # sentence goes to edge, the voice stays ✓.
        logger.warning("robot TTS: Azure gave no sound for a %d-letter sentence, using edge", len(text))
        return None
    if resp.status_code != 200:
        logger.warning("robot TTS: Azure answered %s, using edge: %s", resp.status_code, resp.text[:200])
        health.note("azure_tts", False, code=resp.status_code, detail=resp.text[:200])
        if resp.status_code in (401, 403, 429):
            _azure_tts_rest["until"] = time.monotonic() + _AZURE_TTS_REST_S
        return None
    health.note("azure_tts", True)
    return resp.content


# Gemini's own voices (ROBOT_TTS_PROVIDER=gemini): more natural Egyptian than Azure's Shakir — the
# style said before the words, in brackets, is how it's said, not words said — with the key the
# robot already hears with. Slower (3–4 s a sentence, Azure's well under one): the pieces of a
# reply are voiced at once, and each is kept (synthesize_wav), so a sentence said before costs nothing.
GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"     # ROBOT_TTS_GEMINI_MODEL another
GEMINI_TTS_VOICE = "Alnilam"                  # ROBOT_TTS_GEMINI_VOICE: the male voice the owner picked by ear (no. 3)
# 🐛 [FIX]: كان فيه «[بالعامية المصرية، بصوت ودود وطبيعي]» قبل كل جملة، والموديل ساعات كان بيقولها بصوت
# («بالعامية المصرية… أهلاً بحضرتك»). النص بيروح لوحده؛ اللي عايز توجيه يحطه في ROBOT_TTS_GEMINI_STYLE.
GEMINI_TTS_STYLE = ""   # ROBOT_TTS_GEMINI_STYLE
_GEMINI_TTS_TIMEOUT = 12
_GEMINI_TTS_REST_S = 600            # a wrong key or a model that isn't there: Azure for a while
# 🐛 [FIX]: 429 = too many voices this minute (Gemini's voice models allow few a minute, even paid):
# it was rested 10 minutes like a wrong key — the shop heard Azure all evening. A minute now.
_GEMINI_TTS_BUSY_S = 60
_gemini_tts_rest = {"until": 0.0}


def _gemini_tts_ready() -> bool:
    import time

    return TTS_PROVIDER == "gemini" and bool(gemini_key()) and time.monotonic() >= _gemini_tts_rest["until"]


def _resampled(pcm: bytes, rate: int, to: int) -> bytes:
    """16-bit mono PCM from `rate` to `to` Hz (Gemini speaks at 24 kHz, the robot plays 16)."""
    if rate == to or not pcm:
        return pcm
    import numpy as np

    s = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32)
    n = max(1, int(len(s) * to / rate))
    out = np.interp(np.linspace(0, len(s) - 1, n), np.arange(len(s)), s)
    return np.clip(out, -32768, 32767).astype("<i2").tobytes()


def _gemini_pcm(text: str, rate: int) -> Optional[bytes]:
    """16-bit PCM at `rate` of `text` in Gemini's voice, or None (not chosen, or it failed: Azure then)."""
    if not text or not _gemini_tts_ready():
        return None
    import time

    import requests

    from .language import detect, egyptian_numbers, speakable

    lang = detect(text)
    if lang == "ar":
        style = (os.getenv("ROBOT_TTS_GEMINI_STYLE", "") or GEMINI_TTS_STYLE).strip()   # empty: the words alone
        text = f"{style} {egyptian_numbers(speakable(text))}".strip()
    model = os.getenv("ROBOT_TTS_GEMINI_MODEL", "").strip() or GEMINI_TTS_MODEL
    voice = os.getenv("ROBOT_TTS_GEMINI_VOICE", "").strip() or GEMINI_TTS_VOICE
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    try:
        resp = _post(_GEMINI_URL.format(model=model), params={"key": gemini_key()}, json=body,
                             timeout=_GEMINI_TTS_TIMEOUT)
    except requests.RequestException as exc:
        logger.warning("robot TTS: Gemini voice failed, using Azure: %s", exc)
        return None
    if resp.status_code != 200:
        logger.warning("robot TTS: Gemini voice answered %s, using Azure: %s", resp.status_code, resp.text[:200])
        if resp.status_code in (401, 403, 404, 429):
            _gemini_tts_rest["until"] = time.monotonic() + (
                _GEMINI_TTS_BUSY_S if resp.status_code == 429 else _GEMINI_TTS_REST_S)
        return None
    try:
        data = resp.json()
        note_usage("tts", model, data)
        found = data["candidates"][0]["content"]["parts"][0]["inlineData"]
        sound = base64.b64decode(found["data"])
    except (ValueError, KeyError, IndexError, TypeError):
        logger.warning("robot TTS: Gemini voice gave no sound, using Azure: %s", resp.text[:200])
        return None
    parts = wav_parts(sound)
    if parts:                           # a whole WAV
        src, pcm = parts[1], parts[2]
    else:                               # bare samples: «audio/L16;codec=pcm;rate=24000»
        m = re.search(r"rate=(\d+)", str(found.get("mimeType") or ""))
        src, pcm = (int(m.group(1)) if m else 24000), sound
    return _resampled(pcm, src, rate) or None


def _gtts_synthesize(text: str, language: str) -> Optional[bytes]:
    """gTTS mp3 bytes (Arabic/English), or None if the lib isn't installed."""
    try:
        import io
        from gtts import gTTS
        from .language import detect
        lang = detect(text)        # mostly English reads in English, one Arabic name or not
        buf = io.BytesIO()
        gTTS(text=text, lang=lang).write_to_fp(buf)
        return buf.getvalue()
    except Exception:
        return None


# Replies the robot says again and again («أهلاً بحضرتك، أقدر أساعدك إزاي؟», the price of a
# part people keep asking about) are kept, so the second time costs no TTS.
# Only Edge's Egyptian voice is kept: a gTTS stand-in for an Edge outage
# would otherwise outlive the outage.
_TTS_CACHE_SECONDS = 3 * 24 * 3600
_TTS_CACHE_VERSION = 3          # 2: part names said aloud cleaned (language.speakable); 3: long numbers digit by digit


def _tts_cache_key(text: str, rate: int, codec: str) -> str:
    voices = "|".join(os.getenv(v, "") for v in ("ROBOT_TTS_VOICE_AR", "ROBOT_TTS_VOICE_EN", "ROBOT_TTS_GEMINI_VOICE",
                                                 "ROBOT_TTS_GEMINI_STYLE", "ROBOT_TTS_GEMINI_MODEL"))
    raw = f"{_TTS_CACHE_VERSION}|{TTS_PROVIDER}|{voices}|{rate}|{codec}|{text}"
    return "robot:tts:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _pieces(text: str, longest: int = 60) -> list:
    """The reply cut where a voice pauses anyway: at the end of each sentence,
    and a long one (a list of parts) at its commas — so the pieces can be
    voiced at the same time."""
    out = []
    for sentence in re.split(r"(?<=[.!?؟])\s+", " ".join(text.split())):
        if len(sentence) <= longest:
            out.append(sentence)
            continue
        part = ""
        for clause in re.split(r"(?<=[،,])\s+", sentence):
            if part and len(part) + 1 + len(clause) > longest:
                out.append(part)
                part = clause
            else:
                part = f"{part} {clause}".strip()
        out.append(part)
    return [piece for piece in out if piece]


def _voiced_pcm(text: str, language: str, rate: int):
    """(16-bit PCM samples at `rate`, the provider) for one piece, or (None, "").
    No Django in here: it runs on worker threads."""
    pcm = _gemini_pcm(text, rate)
    if pcm:
        return pcm, "gemini"
    pcm = _azure_pcm(text, rate)
    if pcm:
        return pcm, "azure"
    mp3, provider = _synthesize_with(text, language)
    if not mp3:
        return None, ""
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None, ""
    try:
        proc = subprocess.run(
            [ffmpeg, "-loglevel", "error", "-i", "pipe:0",
             "-ac", "1", "-ar", str(rate), "-sample_fmt", "s16", "-f", "wav", "pipe:1"],
            input=mp3, capture_output=True, timeout=20, check=True,
        )
    except Exception:
        return None, ""
    parts = wav_parts(proc.stdout or b"")
    return (parts[2], provider) if parts else (None, "")


_PIECE = "piece"            # a piece's bare samples, never mistaken for a whole reply's WAV


def _keepable(provider: str) -> bool:
    # Only the Egyptian neural voice (Azure's or Edge's) is kept: a gTTS
    # stand-in for an outage would otherwise outlive the outage.
    return provider in ("gemini", "azure", "edge") or TTS_PROVIDER == "gtts"


def synthesize_wav(text: str, language: str = "ar", *, rate: int = 16000,
                   codec: str = PCM, providers: Optional[list] = None) -> Optional[bytes]:
    """Speech as a mono WAV at `rate` Hz — what the ESP32 amp plays.

    `codec`: 16-bit PCM, or µ-law (half the bytes to download, loudness
    already evened out so the robot can play it as it arrives).
    The MAX98357A takes raw I2S PCM and the ESP32 has no MP3 decoder to spare,
    so the server converts the voice's MP3 with ffmpeg (installed in the image).
    `providers` (a list) gets which voice said it: "azure", "edge", "gtts" or "cache".
    Returns None when TTS or ffmpeg isn't available.

    🐛 [FIX]: a reply listing three parts took 5.5 s to voice, one long piece
    after another. It's voiced a sentence (or a few list items) at a time, the
    pieces at once, each kept on its own — «تقصد أنهي؟» is voiced once ever.
    """
    if not text:
        return None
    from django.core.cache import cache

    key = _tts_cache_key(text, rate, codec)
    cached = cache.get(key)
    if cached:
        if providers is not None:
            providers.append("cache")
        return cached
    from . import voices

    # 🐛 [FIX]: Gemini's voice: the whole reply in one request — in pieces it was 3–4 requests a reply,
    # at once, and its few-a-minute limit (429) sent the shop to Azure after two sentences.
    whole = " ".join(text.split())
    # «🔊 بنك صوت Gemini» (robot/voices.py): said before in Gemini's voice — that voice again, for good.
    kept = voices.get(whole, rate)
    pieces = [whole] if kept or _gemini_tts_ready() else _pieces(text)
    # The cache is read and written here, never on the workers (its keys
    # follow the request's tenant).
    found = ({0: kept} if kept else
             {i: voices.get(piece, rate) or cache.get(_tts_cache_key(piece, rate, _PIECE))
              for i, piece in enumerate(pieces)})
    todo = [i for i, pcm in found.items() if not pcm]
    voiced = {}
    if len(todo) == 1:
        voiced[todo[0]] = _voiced_pcm(pieces[todo[0]], language, rate)
    elif todo:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
            jobs = {i: pool.submit(_voiced_pcm, pieces[i], language, rate) for i in todo}
            voiced = {i: job.result() for i, job in jobs.items()}
    used = ["cache"] * (len(pieces) - len(todo))
    for i, (pcm, provider) in voiced.items():
        if pcm is None:
            return None
        used.append(provider)
        found[i] = pcm
        if provider == "gemini":
            voices.keep(pieces[i], rate, pcm)
        elif language == "ar":
            voices.redo(pieces[i], rate)          # Shakir said it: Gemini says it later, kept
        if _keepable(provider):
            cache.set(_tts_cache_key(pieces[i], rate, _PIECE), pcm, _TTS_CACHE_SECONDS)
    if providers is not None:
        providers.extend(sorted(set(used)))
    pcm = b"".join(found[i] for i in range(len(pieces)))
    if codec == ULAW:
        wav = make_wav(ulaw_encode(_peak_normalized(pcm)), rate, ULAW)
    else:
        wav = make_wav(pcm, rate, PCM)
    if all(_keepable(p) or p == "cache" for p in used):
        cache.set(key, wav, _TTS_CACHE_SECONDS)
    return wav
