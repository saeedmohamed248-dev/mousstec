"""robot/brain/gemlive.py — «🎙️ جيميناي لايف» على مخ موس: الجملة بصوتها لجوجل، وجوجل بيرد بصوته.

الطريقة العادية: الصوت ← السيرفر ← سمع ← فهم ← المخ ← صوت الرد ← مخ موس (كذا نداء ورا بعض).
هنا: websocket مفتوح على Gemini Live (تذكرة من السيرفر — المفتاح مبيجيش هنا): الجملة اللي اتقالت للروبوت
(اسمه أو جوه محادثة — مخ موس هو اللي بيقطّعها زي الأول) بتطلع صوت، والرد بيرجع صوت (٢٤ كيلوهرتز) ومعاه
الكلام مكتوب. لما جوجل يحتاج حاجة من السيستم (سعر، مخزون، فاتورة، مسودة، أغنية) بينادي أداة، والأداة بتشتغل
على السيرفر (/live/tool/) بالصلاحيات زي ما هي.

* الرقم السري مبيروحش لجوجل: أداة سألت عليه ⇒ الجملة الجاية /voice/ العادي (السمع هنا والقواعد هناك).
* أي حاجة وقعت (النت، جوجل، الجلسة خلصت) ⇒ نفس الجملة /voice/ زي الأول — الزبون مبيحسش.
* الجلسة بتفضل مفتوحة بين الجمل (جوجل فاكر الكلام كله)، وبتتجدد قبل ١٥ دقيقة (حد جوجل للصوت).
* 💸 جوجل بيحاسب كل جملة على كل اللي في الجلسة من الأول (صوت الكلام اللي فات بيتعاد حسابه كل مرة)، فـ:
  الجلسة بتتقفل لو المحل سكت دقيقتين (زبون جديد = جلسة جديدة من غير كلام اللي قبله)، والسيرفر بيقصّ
  الكلام القديم لو طوّل (contextWindowCompression)، وتوكنز كل جملة بتطلع للسيرفر (usageMetadata) فالتكلفة
  الحقيقية بتظهر في «تكلفة الذكاء الاصطناعي» ومخ موس المركزي.
* الصوت مبيروحش لجوجل غير وقت الجملة نفسها (مخ موس هو اللي بيسمع اسمه): السكوت مش بيتحسب.

بيتشغّل من brain.ini:  [live]  gemini = yes
"""

from __future__ import annotations

import base64
import json
import threading
import time
from typing import Optional

import numpy as np

from . import wavs
from .server import Answer

IN_RATE = 16000                    # اللي جوجل بياخده: PCM 16 بت 16 كيلوهرتز
OUT_RATE = 24000                   # اللي جوجل بيرد بيه دايماً
CHUNK_BYTES = IN_RATE // 4 * 2     # ربع ثانية في كل رسالة
TURN_S = 25                        # أطول وقت لرد واحد (بأدواته)
SESSION_S = 14 * 60                # جوجل بيقفل جلسة الصوت بعد ١٥ دقيقة: جديدة قبلها
REST_S = 300                       # 🐛 الجلسة مافتحتش (السيرفر/جوجل رفض): /voice/ على طول ٥ دقايق، مش كل جملة تستنى
IDLE_S = 120                       # 💸 المحل ساكت دقيقتين: الجلسة تتقفل (اللي جاي زبون تاني — والكلام القديم بيتحسب)
CONNECT_S = 8
TOOL_RESULT_MOST = 1500


class LiveFailed(Exception):
    """Gemini Live didn't answer this sentence: /voice/ answers it. `rest`: no session to be had — /voice/ for a while."""

    def __init__(self, message: str = "", *, rest: bool = False):
        super().__init__(message)
        self.rest = rest


def _connect(url: str, token: str, timeout: float):
    """websocket-client to Google: the ticket in the header (never the URL — logs keep URLs)."""
    import websocket

    options = {}
    try:
        import certifi
        options["sslopt"] = {"ca_certs": certifi.where()}
    except ImportError:
        pass
    return websocket.create_connection(url, timeout=timeout, header=[f"Authorization: Token {token}"], **options)


class GeminiLive:
    """The robot's Server, with /voice/ answered by Gemini Live when it can — everything else the server's."""

    def __init__(self, server, *, log=print, connect=None, clock=time.monotonic):
        self.server = server
        self.log = log
        self._connect = connect or _connect
        self._clock = clock
        self._ws = None
        self._opened = 0.0
        self._resting = 0.0                # لحد إمتى /voice/ من غير ما نجرّب لايف (REST_S)
        self._used = 0.0                   # آخر جملة خلصت في الجلسة دي
        self._lock = threading.Lock()
        self.secret = False                # the PIN is next: not to Google
        self._missed: list = []            # what the robot said meanwhile (/voice/): told to the session after

    def __getattr__(self, name):           # catalog, speak…: the server's
        return getattr(self.server, name)

    def heartbeat(self, *args, **kw):
        """The server's — and a session quiet for IDLE_S is closed meanwhile (never in the middle of a sentence)."""
        if self._ws is not None and self._lock.acquire(blocking=False):
            try:
                if self._ws is not None and self._idle():
                    self.log(f"[GLIVE] quiet {int(self._clock() - self._used)} s — session closed")
                    self.close()
            finally:
                self._lock.release()
        return self.server.heartbeat(*args, **kw)

    def _idle(self) -> bool:
        return self._clock() - max(self._used, self._opened) >= IDLE_S

    # ---- /voice/
    def voice(self, **kw) -> Answer:
        wav, transcript = kw.get("wav"), kw.get("transcript")
        live = (wav is not None and transcript and kw.get("reply_audio", "ulaw") and not self.secret
                and self._clock() >= self._resting)
        if not live:
            answer = self.server.voice(**kw)
            if self.secret:                                   # the PIN went over /voice/: still asked again?
                self.secret = "الرقم السري" in (answer.reply or "")
                if answer.reply:
                    self._missed.append(answer.reply)
            return answer
        with self._lock:
            for attempt in (1, 2):
                try:
                    return self._turn(wav, kw)
                except LiveFailed as exc:
                    self.close()
                    if attempt == 1 and getattr(exc, "fresh", False):
                        continue                              # the session had ended: a new one, once
                    if getattr(exc, "rest", False):
                        self._resting = self._clock() + REST_S
                    self.log(f"[GLIVE] {exc} — /voice/ as before" + (f" ({REST_S // 60} min)" if exc.rest else ""))
                    break
        return self.server.voice(**kw)

    # ---- the session
    def _session(self):
        if self._ws is not None and self._clock() - self._opened < SESSION_S and not self._idle():
            return self._ws
        self.close()
        # 🐛 [FIX]: 503 من السيرفر (جوجل رفض التذكرة) كان بيطلع ServerDown: الروبوت يفتكر السيرفر واقع ويرد
        # «معلش مسمعتكش» من غير ما يجرّب /voice/. دلوقتي: /voice/ زي الأول، ولايف يرتاح REST_S.
        try:
            got = self.server.live_session()
        except Exception as exc:  # noqa: BLE001 — ServerDown/timeout: the sentence still goes to /voice/
            raise LiveFailed(f"no session from the server: {exc}", rest=True) from exc
        if not got or not got.get("token"):
            raise LiveFailed("no session from the server (live off there, or no Gemini)", rest=True)
        try:
            ws = self._connect(str(got["url"]), str(got["token"]), CONNECT_S)
            ws.send(json.dumps({"setup": got["setup"]}))
            while "setupComplete" not in self._read(ws):
                pass
        except LiveFailed:
            raise
        except Exception as exc:  # noqa: BLE001 — websocket's own errors, a refused ticket
            raise LiveFailed(f"couldn't open: {type(exc).__name__}: {exc}") from exc
        self._ws, self._opened = ws, self._clock()
        self.log(f"[GLIVE] session open ({got.get('model', '')})")
        if self._missed:
            # 🐛 ما اتقالش لجوجل (الرقم السري وبعده): يعرف إيه اللي الروبوت قاله وهو مش سامع — من غير الرقم نفسه
            note = "(وانت مش سامع، الروبوت قال: " + " / ".join(self._missed[-3:])[:600] + ")"
            self._send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": note}]}], "turnComplete": False}})
            self._missed = []
        return ws

    def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    def _send(self, message: dict) -> None:
        try:
            self._ws.send(json.dumps(message))
        except Exception as exc:  # noqa: BLE001
            failed = LiveFailed(f"send: {type(exc).__name__}")
            failed.fresh = True
            raise failed from exc

    @staticmethod
    def _read(ws) -> dict:
        try:
            raw = ws.recv()
        except Exception as exc:  # noqa: BLE001
            raise LiveFailed(f"receive: {type(exc).__name__}") from exc
        if not raw:
            raise LiveFailed("closed by Google")
        try:
            got = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise LiveFailed("not JSON") from exc
        return got if isinstance(got, dict) else {}

    # ---- one sentence
    def _turn(self, wav: bytes, kw: dict) -> Answer:
        parsed = wavs.parse(wav)
        if not parsed:
            raise LiveFailed("not a WAV")
        _tag, rate, samples = parsed
        if rate != IN_RATE:
            samples = np.clip(wavs.resample(samples, rate, IN_RATE), -32768, 32767).astype(np.int16)
        ws = self._session()
        started = self._clock()
        pcm = np.asarray(samples, dtype="<i2").tobytes()
        self._send({"realtimeInput": {"activityStart": {}}})
        for at in range(0, len(pcm), CHUNK_BYTES):
            self._send({"realtimeInput": {"audio": {"data": base64.b64encode(pcm[at:at + CHUNK_BYTES]).decode("ascii"),
                                                    "mimeType": f"audio/pcm;rate={IN_RATE}"}}})
        self._send({"realtimeInput": {"activityEnd": {}}})
        audio, heard, said, tools, media, usage = [], [], [], [], "", {}
        while True:
            if self._clock() - started > TURN_S:
                raise LiveFailed(f"no answer in {TURN_S} s")
            try:
                msg = self._read(ws)
            except LiveFailed as exc:
                exc.fresh = not (audio or tools or any(heard) or any(said))   # an ended session: nothing came back
                raise
            usage = _bigger(usage, msg.get("usageMetadata"))
            if msg.get("toolCall"):
                answers = []
                for call in msg["toolCall"].get("functionCalls") or []:
                    name, args = str(call.get("name") or ""), call.get("args") or {}
                    got = self.server.live_tool(name, args, caps=kw.get("caps", "")) or {}
                    media = got.get("media") or media
                    self.secret = self.secret or bool(got.get("secret"))
                    result = got.get("result") if isinstance(got.get("result"), dict) else {"error": "no answer"}
                    tools.append({"name": name, "args": args,
                                  "result": json.dumps(result, ensure_ascii=False)[:TOOL_RESULT_MOST]})
                    self.log(f"[GLIVE] 🔧 {name} {json.dumps(args, ensure_ascii=False)[:120]}")
                    answers.append({"id": call.get("id"), "name": name, "response": result})
                self._send({"toolResponse": {"functionResponses": answers}})
                continue
            if msg.get("goAway"):
                self._opened = -SESSION_S                     # this answer, then a new session
            content = msg.get("serverContent") or {}
            for part in (content.get("modelTurn") or {}).get("parts") or []:
                data = (part.get("inlineData") or {}).get("data")
                if data:
                    audio.append(base64.b64decode(data))
            heard.append(str((content.get("inputTranscription") or {}).get("text") or ""))
            said.append(str((content.get("outputTranscription") or {}).get("text") or ""))
            if content.get("turnComplete"):
                break
        reply = " ".join("".join(said).split())
        transcript = " ".join("".join(heard).split()) or str(kw.get("transcript") or "")
        body = b"".join(audio)
        if not body and not reply:
            raise LiveFailed("said nothing")
        self._used = self._clock()
        ms = int((self._used - started) * 1000)
        tokens = f", {usage.get('totalTokenCount')} tokens" if usage.get("totalTokenCount") else ""
        self.log(f"[GLIVE] «{transcript}» → «{reply}» ({ms} ms{', ' + str(len(tools)) + ' tools' if tools else ''}"
                 f"{tokens})")
        threading.Thread(target=self._keep, args=(transcript, reply, tools, wav, str(kw.get("transcript") or ""),
                                                  usage), daemon=True).start()
        samples = np.frombuffer(body[:len(body) // 2 * 2], dtype="<i2")
        return Answer(wav=wavs.pcm_wav(samples, OUT_RATE) if len(samples) else None, reply=reply,
                      transcript=transcript, addressed=True, intent="live", media=media, timing=f"live={ms}",
                      heard_by="gemini-live", taught=transcript, meant=f"«{transcript}» (gemini live {ms} ms)")

    def _keep(self, heard: str, said: str, tools: list, wav: bytes = b"", ears: str = "", usage=None) -> None:
        """The sentence and its answer, for the robot's log, its memory and our model's lessons — with its
        recording and what these ears wrote of it: our own ears and our meaning model learn from it too.
        💸 And what Google counted for it (usage): the shop's real cost."""
        try:
            self.server.live_turn(heard, said, tools, wav=wav, ears=ears, usage=usage or {})
        except Exception as exc:  # noqa: BLE001 — the answer was said; the log can miss one
            self.log(f"[GLIVE] not logged: {type(exc).__name__}")


def _bigger(have: dict, got) -> dict:
    """💸 The turn's usageMetadata: Google may send it more than once as the answer grows — the last, biggest
    count is the turn's (the counts only grow)."""
    if not isinstance(got, dict):
        return have
    return got if int(got.get("totalTokenCount") or 0) >= int(have.get("totalTokenCount") or 0) else have


def wrap(server, cfg, log) -> Optional[GeminiLive]:
    """The server, answered live when brain.ini says so ([live] gemini = yes)."""
    return GeminiLive(server, log=log) if getattr(cfg, "gemini_live", False) else None
