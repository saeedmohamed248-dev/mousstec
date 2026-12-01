"""📦 بوردات الروبوت بتحدّث نفسها (OTA) — البريدج والكاميرا.

قبل كده أي تعديل في الفيرموير كان محتاج حد يفتح الروبوت ويوصّل USB ويرفع من Arduino IDE.
دلوقتي (زي «مخ موس» اللي بيحدّث نفسه — robot/brain/selfupdate.py):

1. CI بيبني السكتشات (`.github/workflows/ci.yml` ← job «firmware») ويطلّع
   `bridge.bin` و`cam.bin` و`manifest.json` (لكل بوردة: build = بصمة الكود، size، md5).
2. النشر التلقائي (`.github/workflows/deploy.yml`) بيحطهم في `robot/firmware/dist/` على السيرفر
   قبل ما الصورة تتبني — فالنسخة اللي شغالة على السيرفر معاها الفيرموير بتاع نفس الكود.
3. البوردة بتقول الـ build بتاعها (البريدج في الـ heartbeat، الكاميرا مع كل فريم)؛ لو مختلف عن
   اللي هنا، الرد بيقولها عليه، فتنزّله من `/api/robot/v1/firmware/<board>/` وتتأكد من الـ md5
   وتعمل ريستارت عليه. لو النسخة الجديدة موصلتش للسيرفر في ٥ دقايق (أو وقعت ٣ مرات)، البوردة
   بترجع للي قبلها لوحدها ومبتاخدش الـ build ده تاني.

بوردة متبرمجة بإيدك بفيرموير قديم (من غير OTA) مبتبعتش build ⇒ مبيتعرضلهاش حاجة.
`ROBOT_FIRMWARE_OTA=0` في الـ .env بيوقف العرض خالص.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DIST = Path(__file__).resolve().parent / "firmware" / "dist"
BOARDS = ("bridge", "cam")


def enabled() -> bool:
    return os.environ.get("ROBOT_FIRMWARE_OTA", "1").strip().lower() not in ("0", "false", "no", "off")


def manifest() -> dict:
    try:
        data = json.loads((DIST / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def bin_path(board: str):
    if board not in BOARDS:
        return None
    path = DIST / f"{board}.bin"
    return path if path.is_file() else None


def offer(board: str, running) -> dict | None:
    """The newer firmware for `board`, if the one it runs (`running` build) isn't it.

    None when OTA is off, the board didn't say its build (old firmware), or
    there's nothing newer here.
    """
    running = str(running or "").strip()
    if not running or not enabled() or bin_path(board) is None:
        return None
    entry = manifest().get(board) or {}
    build = str(entry.get("build") or "").strip()
    if not build or build == running:
        return None
    try:
        size = int(entry.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    if size <= 0 or size != bin_path(board).stat().st_size:
        return None                     # a half-copied file is never offered
    return {"build": build, "size": size, "md5": str(entry.get("md5") or "")}
