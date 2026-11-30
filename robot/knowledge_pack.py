"""robot/knowledge_pack.py — «📦 الروبوت المتعلّم»: what a shop's robot learned, packed for a new one.

A robot sold to another shop starts knowing what this one learned: Gemini's voice for every
sentence it kept (RobotVoice), what its ears get wrong and what was meant (RobotHeardFix), and the
sentences it learned to understand without Gemini (RobotUnderstanding, the learnable ones). The
shop's own never leaves: no prices, customers, staff, replies or numbers — sentences with a phone
or an amount in them are left out. manage.py robot_knowledge export|import.
"""

from __future__ import annotations

import base64
import io
import json
import re
import zipfile

VERSION = 1
_PRIVATE = re.compile(r"\d{3,}")            # a phone, an amount, an invoice number


def export() -> bytes:
    from .models import RobotHeardFix, RobotUnderstanding, RobotVoice
    from .understand import _LEARNABLE, FINETUNE_SURE

    voices = [{"text": v.text, "rate": v.rate, "pcm": base64.b64encode(bytes(v.pcm)).decode()}
              for v in RobotVoice.objects.order_by("-uses").iterator() if not _PRIVATE.search(v.text)]
    fixes = [{"heard": f.heard, "means": f.means, "seen": f.seen}
             for f in RobotHeardFix.objects.filter(is_active=True, seen__gte=2)]
    meanings, seen = [], set()
    for row in (RobotUnderstanding.objects.filter(source="gemini", intent__in=_LEARNABLE, needs_context=False,
                                                  confidence__gte=FINETUNE_SURE).exclude(command="")
                .order_by("-created_at").values("heard", "intent", "meant", "command")[:20000]):
        said = " ".join((row["heard"] or "").split())
        if not said or said in seen or _PRIVATE.search(said + row["command"]):
            continue
        seen.add(said)
        meanings.append(row)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pack:
        pack.writestr("pack.json", json.dumps({"version": VERSION, "voices": len(voices), "fixes": len(fixes),
                                               "meanings": len(meanings)}))
        pack.writestr("voices.json", json.dumps(voices, ensure_ascii=False))
        pack.writestr("fixes.json", json.dumps(fixes, ensure_ascii=False))
        pack.writestr("meanings.json", json.dumps(meanings, ensure_ascii=False))
    return out.getvalue()


def load(data: bytes, device=None) -> dict:
    """The pack taken in: {"voices", "fixes", "meanings"} added. What's here already stays.
    The meanings are the robot's (`device`, else the first one) — skipped with no robot yet."""
    from . import voices as bank
    from .models import RobotDevice, RobotHeardFix, RobotUnderstanding, RobotVoice

    counts = {"voices": 0, "fixes": 0, "meanings": 0}
    with zipfile.ZipFile(io.BytesIO(data)) as pack:
        head = json.loads(pack.read("pack.json"))
        if head.get("version") != VERSION:
            raise ValueError(f"pack version {head.get('version')} isn't {VERSION}")
        for v in json.loads(pack.read("voices.json")):
            k = bank.key(v["text"], int(v["rate"]))
            if not RobotVoice.objects.filter(key=k).exists():
                RobotVoice.objects.create(key=k, text=v["text"], rate=int(v["rate"]),
                                          pcm=base64.b64decode(v["pcm"]))
                counts["voices"] += 1
        for f in json.loads(pack.read("fixes.json")):
            _, made = RobotHeardFix.objects.get_or_create(heard=f["heard"][:120], means=f["means"][:120],
                                                          defaults={"seen": max(2, int(f.get("seen", 2)))})
            counts["fixes"] += made
        device = device or RobotDevice.objects.order_by("pk").first()
        if device is not None:
            have = set(RobotUnderstanding.objects.values_list("heard", flat=True))
            rows = []
            for m in json.loads(pack.read("meanings.json")):
                if m["heard"] in have:
                    continue
                # Twice, as Gemini understood it: «اتعلمها» from the first sentence (understand.LEARN_SEEN).
                rows += [RobotUnderstanding(device=device, heard=m["heard"][:255], intent=m["intent"][:30],
                                            meant=(m["meant"] or "")[:255], command=m["command"][:255],
                                            confidence=1.0, source="gemini") for _ in range(2)]
                counts["meanings"] += 1
            RobotUnderstanding.objects.bulk_create(rows, batch_size=500)
    return counts
