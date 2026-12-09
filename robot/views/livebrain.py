"""«🎙️ جيميناي لايف» — مخ موس بيكلّم جوجل صوت لصوت، والأدوات هنا (robot/gemini_live.py).

  POST live/session/   تذكرة جلسة (ephemeral token) + أول رسالة (البرومبت والأدوات) — المفتاح مبيطلعش من هنا
  POST live/tool/      أداة جوجل نادى عليها: {"name", "args", "caps"} ⇒ {"result", "media", "secret"}
  POST live/turn/      الجملة وردها: للوج والذاكرة ودرس لموديلنا
"""

from __future__ import annotations

import json

from rest_framework import status
from rest_framework.response import Response

from robot import views
from ._common import _robot_endpoint


MOST_AUDIO = 2 * 1024 * 1024          # a sentence (~60 s of 16 kHz PCM): more isn't one


def _caps(request) -> frozenset:
    raw = request.data.get("caps", "")
    items = raw if isinstance(raw, (list, tuple)) else str(raw or "").split(",")
    return frozenset(str(c).strip().lower() for c in items if str(c).strip())


@_robot_endpoint
def live_session(request):
    from .. import gemini_live

    device, err = views._device_or_401(request)
    if err:
        return err
    if not gemini_live.enabled():
        return Response({"detail": "live off"}, status=status.HTTP_404_NOT_FOUND)
    try:
        return Response(gemini_live.session(device, views._voice_employee(request, device)))
    except gemini_live.LiveUnavailable as exc:
        return Response({"detail": str(exc)[:200]}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


@_robot_endpoint
def live_tool(request):
    from .. import gemini_live

    device, err = views._device_or_401(request)
    if err:
        return err
    name = str(request.data.get("name") or "")[:60]
    args = request.data.get("args") or {}
    if not name or not isinstance(args, dict):
        return Response({"detail": "name, args"}, status=status.HTTP_400_BAD_REQUEST)
    return Response(gemini_live.tool(device, views._voice_employee(request, device), name, args, _caps(request)))


@_robot_endpoint
def live_turn(request):
    from .. import gemini_live

    device, err = views._device_or_401(request)
    if err:
        return err
    tools = request.data.get("tools") or []
    if isinstance(tools, str):                             # with the recording: a form, the tools as JSON
        try:
            tools = json.loads(tools)
        except ValueError:
            tools = []
    usage = request.data.get("usage") or {}
    if isinstance(usage, str):                             # 💸 Google's token count for it, as JSON in the form
        try:
            usage = json.loads(usage[:4000])
        except ValueError:
            usage = {}
    upload = request.FILES.get("audio")
    wav = upload.read(MOST_AUDIO + 1) if upload is not None else b""
    gemini_live.turn(device, views._voice_employee(request, device), str(request.data.get("heard") or ""),
                     str(request.data.get("said") or ""), tools if isinstance(tools, list) else [],
                     wav=wav if len(wav) <= MOST_AUDIO else b"", ears=str(request.data.get("ears") or ""),
                     usage=usage if isinstance(usage, dict) else {})
    return Response(status=status.HTTP_204_NO_CONTENT)
