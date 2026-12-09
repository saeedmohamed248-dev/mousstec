"""robot/gemini_live.py — «🎙️ جيميناي لايف»: الروبوت بيتكلم مع جوجل صوت لصوت، والمخ معاه أدوات السيستم كلها.

الطريقة العادية (/voice/): الصوت ← سمع ← فهم ← المخ بأدوات ← صوت الرد — كذا نداء ورا بعض (٣–٦ ثواني).
Gemini Live: الجملة بصوتها بتروح لجوجل على websocket مفتوح، وجوجل بيرد بصوته على طول وهو بيفكّر ويستعمل
نفس أدوات المخ (robot/agent.py: القطع، الأرقام، الفواتير، المسودات، الأغاني، البحث) — والأداة بتشتغل هنا
على السيرفر بالصلاحيات زي ما هي.

* المفتاح عمره ما بيروح للروبوت: السيرفر بيطلع «تذكرة» (ephemeral token) لجلسة واحدة لـ ٣٠ دقيقة.
* الرقم السري عمره ما بيتقال لجوجل: أي أداة سألت عليه (wizard.hold) ⇒ «secret» والجملة الجاية بتروح /voice/
  العادي (السمع هنا والقواعد)، وبعدها الكلام يرجع لايف.
* «أيوه» على مسودة، اسم العميل، تصحيح: أداة answer_waiting ⇒ قواعد السيستم نفسها (views._handle_voice).
* كل جملة بتتسجل (live/turn) ودرس لموديلنا زي الطريقة العادية (understand.keep_agent_turn).
* 💸 جوجل بيحاسب كل جملة على الجلسة كلها من أولها (التعليمات والأدوات والصوت اللي فات): الكلام القديم بيتقصّ
  لما يطوّل (contextWindowCompression — التعليمات بتفضل دايماً)، ومخ موس بيقفل الجلسة لو المحل سكت، وتوكنز
  كل جملة (usageMetadata) بتتسجل على المحل بسعر الصوت والكلام (clients/services/ai_cost.py).

بيتشغّل من brain.ini على مخ موس: [live] gemini = yes — والسيرفر ROBOT_LIVE=1 (افتراضي شغال لو المخ شغال).
"""

from __future__ import annotations

import logging
import os
from datetime import timedelta

logger = logging.getLogger("mouss_tec_core")

TOKEN_URL = "https://generativelanguage.googleapis.com/v1beta/auth_tokens"
WS_URL = ("wss://generativelanguage.googleapis.com/ws/"
          "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContentConstrained")
SESSION_MIN = 30           # التذكرة: نص ساعة (جلسة الصوت عند جوجل ١٥ دقيقة وبتتجدد)
START_S = 120              # لازم الجلسة تبدأ في دقيقتين من التذكرة
TOKEN_TIMEOUT_S = 8
# 💸 الكلام اللي فات بيتحسب تاني مع كل جملة: لما الجلسة توصل TRIGGER توكن، جوجل بيشيل القديم لحد TARGET
# (التعليمات والأدوات بتفضل). من غيرها الحد ٨٠٪ من ذاكرة الموديل (مليون توكن تقريباً) — يعني مفيش قصّ أبداً.
TRIGGER_TOKENS = 24000
TARGET_TOKENS = 14000

LIVE_PROMPT = """
— إنت بتتكلم بصوتك مباشرة مع اللي قدامك (صوت لصوت): طبيعي وقصير ودافي، بلغته هو.
— لو الروبوت سأل سؤال مستني رده (مسودة «أسجله؟»، اسم العميل، القطعة إيه، العدد) والشخص رد عليه («أيوه»، «لأ»،
  «الغي»، اسم، رقم، تصحيح): ابعت رده زي ما اتقال بأداة answer_waiting وقول اللي رجع بالظبط.
— الرقم السري عمره ما بيتقال لك: لو أداة رجّعت «قولي الرقم السري» قول الجملة دي بس واسكت.
— لو الكلام مش ليك (ناس بتكلم بعض) أو مش مفهوم: متردش بحاجة طويلة — «معلش مسمعتكش، تقول تاني؟» بس لو كان ليك.
"""

ANSWER_WAITING = {
    "name": "answer_waiting",
    "description": "رد الشخص على سؤال الروبوت المستني (أيوه/لأ/الغي على مسودة، اسم العميل، القطعة، العدد، "
                   "تصحيح): بيروح لخطوات السيستم نفسها وبيرجّع اللي الروبوت المفروض يقوله.",
    "parameters": {"type": "object", "properties": {"said": {"type": "string"}}, "required": ["said"]},
}


class LiveUnavailable(Exception):
    pass


def enabled() -> bool:
    from . import agent

    return agent.flag("ROBOT_LIVE") and agent.enabled()


def model() -> str:
    from . import hq

    return os.getenv("ROBOT_LIVE_MODEL", "").strip() or str(hq.setting("live_model", "gemini-3.8-live"))


def voice() -> str:
    from . import hq

    return os.getenv("ROBOT_LIVE_VOICE", "").strip() or str(hq.setting("live_voice", "Puck"))


def setup(device, employee) -> dict:
    """The session's first message (BidiGenerateContentSetup): the brain's own prompt and tools."""
    from . import agent

    system = agent.system_for(device, employee, agent.person(device, employee), live=True) + LIVE_PROMPT
    return {
        "model": f"models/{model()}",
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice()}}}},
        "systemInstruction": {"parts": [{"text": system}]},
        "tools": [{"functionDeclarations": list(agent.tools_here()[0]["functionDeclarations"]) + [ANSWER_WAITING]}],
        # مخ موس هو اللي بيقطّع الجمل (اسمه، شباك المحادثة): بداية ونهاية كل جملة منه، مش من دوشة المحل
        "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "contextWindowCompression": {"triggerTokens": _tokens("ROBOT_LIVE_TRIGGER_TOKENS", TRIGGER_TOKENS),
                                     "slidingWindow": {"targetTokens": _tokens("ROBOT_LIVE_TARGET_TOKENS",
                                                                               TARGET_TOKENS)}},
    }


def _tokens(env: str, default: int) -> int:
    try:
        return max(4000, int(os.getenv(env, "") or default))
    except ValueError:
        return default


def token() -> str:
    """A one-session ticket to Gemini Live — the shop's key stays here."""
    from django.utils import timezone

    from . import audio

    key = audio.gemini_key()
    if not key:
        raise LiveUnavailable("no Gemini key")
    now = timezone.now()
    body = {"uses": 1, "expireTime": (now + timedelta(minutes=SESSION_MIN)).isoformat(),
            "newSessionExpireTime": (now + timedelta(seconds=START_S)).isoformat(),
            "liveConnectConstraints": {"model": f"models/{model()}"}}
    try:
        resp = audio._post(TOKEN_URL, headers={"x-goog-api-key": key}, json=body, timeout=TOKEN_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        raise LiveUnavailable(f"token: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        logger.warning("robot live: no token (%s): %s", resp.status_code, resp.text[:200])
        raise LiveUnavailable(f"token: {resp.status_code}")
    try:
        name = str(resp.json().get("name") or "")
    except ValueError:
        name = ""
    if not name:
        raise LiveUnavailable("token: empty")
    return name


def session(device, employee) -> dict:
    return {"url": WS_URL, "token": token(), "setup": setup(device, employee), "model": model(),
            "expires_s": SESSION_MIN * 60}


def tool(device, employee, name: str, args: dict, caps) -> dict:
    """One tool Gemini Live called, run here: {"result", "media" (for the player), "secret" (PIN next: not live)}."""
    from robot import views

    from . import agent, assistant, wizard

    agent.note_caps(caps)
    agent.take_done()
    agent._ACTING.said, agent._ACTING.voice = str((args or {}).get("said") or ""), True
    media = ""
    if name == "answer_waiting":
        said = " ".join(str((args or {}).get("said") or "").split())[:300]
        if not said:
            result = {"error": "said?"}
        else:
            _intent, reply, payload = views._handle_voice(said, device, employee, "ar", caps=frozenset(caps))
            result, media = {"said": reply}, assistant.media_header(payload)
    else:
        result = agent.call(name, args or {}, device, employee, agent.person(device, employee))
        done = agent.take_done()
        if done is not None:                     # the robot's own words: a draft read back, a command's step
            result, media = {**result, "said": done[1]}, assistant.media_header(done[2])
    agent.take_plan()
    return {"result": result, "media": media, "secret": wizard.wants_secret(device)}


def turn(device, employee, heard: str, said: str, tools: list, *, wav: bytes = b"", ears: str = "",
         usage=None) -> None:
    """A sentence said live, and its answer: the robot's log, its memory, a lesson for our model.

    🎓 With its recording (`wav`, and what the robot's ears wrote: `ears`) it's learned from as a /voice/
    sentence is: the hearing (understand.hear_and_mean) keeps the recording with its right words — our own
    ears' lesson — and what it meant — our meaning model's lesson. Before, a sentence said live taught our
    model nothing but the brain's tools."""
    from . import agent, memory, understand
    from .models import RobotVoiceInteraction

    heard, said = " ".join(str(heard or "").split())[:500], " ".join(str(said or "").split())[:600]
    ears = " ".join(str(ears or "").split())[:500]
    learned = False
    if not heard and not said:
        note_cost(usage, question=False)
        return
    if wav and not wizard_secret(device) and agent.flag("ROBOT_LIVE_LEARN"):
        try:
            both = understand.hear_and_mean(device, wav, ears, via="robot")
        except Exception:  # noqa: BLE001 — the lesson's lost, the log isn't
            logger.warning("robot live: not learned from", exc_info=True)
            both = None
        learned = both is not None
        if both is not None and both[0]:
            heard = both[0]
    # a sentence is one question: the hearing that learned from it counted it already (robot:understand)
    note_cost(usage, question=not learned)
    tools = [t for t in (tools or []) if isinstance(t, dict)][:8]
    RobotVoiceInteraction.objects.create(device=device, transcript=heard, intent="live", reply_text=said,
                                         employee=employee,
                                         payload={"live": True, "tools": [str(t.get("name") or "") for t in tools]})
    if heard and not wizard_secret(device):
        memory.note_turn(device, heard, said)
        if said:
            understand.keep_agent_turn(device, heard, [], [{"name": str(t.get("name") or ""), "args": t.get("args") or {},
                                                            "result": str(t.get("result") or "")[:1500]}
                                                           for t in tools], said, ears=ears)


def _by_modality(details) -> dict:
    out = {}
    for row in details if isinstance(details, list) else []:
        if isinstance(row, dict):
            kind = str(row.get("modality") or "").lower()
            out[kind] = out.get(kind, 0) + int(row.get("tokenCount") or 0)
    return out


def note_cost(usage, *, question: bool) -> None:
    """💸 What Google counted for a sentence said live (its usageMetadata, from «مخ موس») — on the shop, at the
    audio and text prices each (ai_cost.usd): the page «تكلفة الذكاء الاصطناعي» and the super admin's brain.
    Never stops anything."""
    if not isinstance(usage, dict) or not usage:
        return
    try:
        from clients.services import ai_cost

        prompt, answer = _by_modality(usage.get("promptTokensDetails")), _by_modality(usage.get("responseTokensDetails"))
        tokens_in = int(usage.get("promptTokenCount") or 0) + int(usage.get("toolUsePromptTokenCount") or 0)
        thoughts = int(usage.get("thoughtsTokenCount") or 0)
        tokens_out = int(usage.get("responseTokenCount") or 0) + thoughts
        detail = {"live": True, "split": bool(prompt or answer), "in_audio": prompt.get("audio", 0),
                  "in_video": prompt.get("video", 0) + prompt.get("image", 0), "out_audio": answer.get("audio", 0)}
        if question:
            detail["question"] = True
        ai_cost.record("gemini", model(), tokens_in, tokens_out, caller="robot:live",
                       cached=usage.get("cachedContentTokenCount"), detail=detail)
    except Exception:  # noqa: BLE001
        logger.debug("robot live: cost not recorded", exc_info=True)


def wizard_secret(device) -> bool:
    from . import wizard

    return wizard.wants_secret(device)
