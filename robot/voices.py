"""robot/voices.py — «🔊 بنك صوت Gemini»: the robot keeps Gemini's Egyptian voice.

Azure's Shakir (the voice when Gemini is busy or down) reads Arabic as a newsreader would; Gemini
speaks the shop's Egyptian. Shakir can't be taught — it's Microsoft's — so the robot keeps every
sentence Gemini said (RobotVoice, for good, not three days) and says it in that voice again:
* a sentence said before is Gemini's voice at once (no request, no Shakir);
* Gemini busy: each piece of the reply said before is Gemini's, only the new ones Shakir's;
* a piece Shakir said is voiced again by Gemini in the background (robot.tasks.revoice_pending),
  so Shakir doesn't say it twice.
The bank leaves the shop with what the robot learned (manage.py robot_knowledge export).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Optional

logger = logging.getLogger("mouss_tec_core")

MOST = 8000                 # sentences kept (~60 KB each at 16 kHz); the least used of late go
REDO_KEY = "robot:voices:redo"
REDO_MOST = 300
REDO_A_TURN = 20            # voiced by Gemini each turn of the task (its per-minute limit)
SHORTEST, LONGEST = 2, 400  # characters worth keeping


def key(text: str, rate: int) -> str:
    return hashlib.sha1(f"{rate}|{' '.join(text.split())}".encode("utf-8")).hexdigest()


def get(text: str, rate: int) -> Optional[bytes]:
    """Gemini's voice for these words (16-bit PCM at `rate`), or None."""
    from django.db.models import F
    from django.utils import timezone

    from .models import RobotVoice

    try:
        row = RobotVoice.objects.filter(key=key(text, rate)).only("pk", "pcm").first()
        if row is None:
            return None
        RobotVoice.objects.filter(pk=row.pk).update(uses=F("uses") + 1, last_used=timezone.now())
        return bytes(row.pcm)
    except Exception:
        logger.warning("robot voices: the bank couldn't be read", exc_info=True)
        return None


def keep(text: str, rate: int, pcm: bytes) -> None:
    """Gemini just said it: kept for good."""
    from .models import RobotVoice

    text = " ".join((text or "").split())
    if not pcm or not SHORTEST <= len(text) <= LONGEST:
        return
    try:
        _, made = RobotVoice.objects.get_or_create(key=key(text, rate),
                                                   defaults={"text": text, "rate": rate, "pcm": pcm})
        if made and RobotVoice.objects.count() > MOST:
            old = RobotVoice.objects.order_by("last_used").values_list("pk", flat=True)[:200]
            RobotVoice.objects.filter(pk__in=list(old)).delete()
    except Exception:
        logger.warning("robot voices: not kept", exc_info=True)


def redo(text: str, rate: int) -> None:
    """Shakir said it: Gemini says it again later, in the background."""
    from django.core.cache import cache

    text = " ".join((text or "").split())
    if not SHORTEST <= len(text) <= LONGEST:
        return
    try:
        todo = list(cache.get(REDO_KEY) or [])
        if [text, rate] not in todo:
            cache.set(REDO_KEY, (todo + [[text, rate]])[-REDO_MOST:], 7 * 24 * 3600)
    except Exception:
        pass


def revoice_pending() -> int:
    """What Shakir said, voiced by Gemini now and kept. How many were."""
    from django.core.cache import cache

    from . import audio
    from .models import RobotVoice

    todo = list(cache.get(REDO_KEY) or [])
    if not todo or not audio._gemini_tts_ready():
        return 0
    done, left = 0, []
    for i, (text, rate) in enumerate(todo):
        if i >= REDO_A_TURN:
            left.append([text, rate])
            continue
        if RobotVoice.objects.filter(key=key(text, rate)).exists():
            continue
        pcm = audio._gemini_pcm(text, rate)
        if pcm:
            keep(text, rate, pcm)
            done += 1
        else:
            left.append([text, rate])        # busy again: next turn
    cache.set(REDO_KEY, left, 7 * 24 * 3600)
    return done
