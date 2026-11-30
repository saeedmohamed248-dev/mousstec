"""robot/tokenmove.py — a robot's new key reaches every part of it by itself.

The robot's computer and its two ESP32 boards are sealed inside it: after «تدوير توكن الجهاز» on its
page, nobody can open brain.ini or re-flash a board to paste the new key. So the old key keeps
working, and any part that calls with it gets the new key in the answer:

* «مخ موس» (the PC) — in its heartbeat's answer; it writes it in brain.ini and restarts on it;
* the bridge ESP32 — in its heartbeat's answer; it keeps it in its flash (NVS);
* the ESP32-CAM — in the answer to its live frame (/camera/frame/); kept in its flash too.

🐛 [FIX]: the old key used to stop the moment the BRAIN beat with the new one — 30 s after the
rotation — and the two boards, which still had the old key burnt in, were locked out (no motors, no
camera) until someone opened the robot to re-flash them. Now the old key stops only once no part has
used it for QUIET_S (every part has moved: the bridge calls twice a second, the camera every few
seconds), or MOST_S after the rotation at the latest.

Only the key's hash is ever stored on the device; the new key itself waits in the cache, for an
answer to a call made with an old key, and is gone when the move ends.
"""

from __future__ import annotations

import time

MOST_S = 7 * 24 * 3600            # the robot off for a week: the old key stops all the same
QUIET_S = 60 * 60                 # no part used an old key for an hour: they all moved
SEEN_EVERY_S = 30                 # an old key's use is noted at most this often (not every call)


def _move_key(device_pk) -> str:
    return f"robot:tokenmove:{device_pk}"


def _old_key(old_hash: str) -> str:
    return f"robot:oldtoken:{old_hash}"


def _seen_key(device_pk) -> str:
    return f"robot:tokenmove:{device_pk}:oldseen"


def _olds(move: dict) -> list:
    """The hashes still let in (a move from before 'olds' kept one, under 'old')."""
    olds = list(move.get("olds") or [])
    if move.get("old") and move["old"] not in olds:
        olds.append(move["old"])
    return olds


def begin(device, old_hash: str, new_token: str) -> None:
    """`device` was just given `new_token` (its old key's hash: `old_hash`)."""
    from django.core.cache import cache

    if not old_hash:
        return
    # 🐛 [FIX]: rotated again while a move is still open: a part that already took the first new
    # key would have been locked out (only the very first key was kept). Every key of this move
    # keeps working, and each of them is handed the newest one.
    olds = _olds(cache.get(_move_key(device.pk)) or {})
    if old_hash not in olds:
        olds.append(old_hash)
    cache.set(_move_key(device.pk), {"olds": olds, "new": new_token}, MOST_S)
    for h in olds:
        cache.set(_old_key(h), device.pk, MOST_S)
    # The quiet hour counts from the rotation: a board flashed by hand with the new key and
    # switched on first doesn't end the move before the brain and the other board are moved.
    cache.set(_seen_key(device.pk), time.time(), MOST_S)


def device_for_old(token_hash: str):
    """The device whose key this was before it was rotated (still moving), or None."""
    from django.core.cache import cache

    from .models import RobotDevice

    try:
        pk = cache.get(_old_key(token_hash))
    except Exception:
        return None
    if not pk:
        return None
    device = RobotDevice.objects.filter(pk=pk, is_active=True).first()
    if device:
        _note_old_used(pk)
    return device


def _note_old_used(device_pk) -> None:
    from django.core.cache import cache

    try:
        last = cache.get(_seen_key(device_pk)) or 0
        if time.time() - last >= SEEN_EVERY_S:
            cache.set(_seen_key(device_pk), time.time(), MOST_S)
    except Exception:
        pass  # a cache hiccup must never lock the robot out


def _end(device_pk, move: dict) -> None:
    from django.core.cache import cache

    for h in _olds(move):
        cache.delete(_old_key(h))
    cache.delete(_move_key(device_pk))
    cache.delete(_seen_key(device_pk))


def handover(device, old_key_used: bool) -> str:
    """The new key, in the answer to a part of the robot — '' unless it called with an old key.
    A call with the new key once no part used an old one for QUIET_S ends the move: the old keys
    stop working."""
    from django.core.cache import cache

    try:
        move = cache.get(_move_key(device.pk))
    except Exception:
        return ""
    if not move:
        return ""
    if old_key_used:
        return move.get("new") or ""
    last = cache.get(_seen_key(device.pk)) or 0
    if time.time() - last >= QUIET_S:
        _end(device.pk, move)
    return ""


def cancel(device) -> None:
    """«اقطع التوكن القديم فوراً»: a leaked key, or a computer taken out of the robot — no
    handover; the old keys stop now (every part is then given the new key by hand)."""
    from django.core.cache import cache

    move = cache.get(_move_key(device.pk))
    if move:
        _end(device.pk, move)


def moving(device) -> bool:
    """A rotation is still being handed over (some part may still be on an old key)."""
    from django.core.cache import cache

    try:
        return bool(cache.get(_move_key(device.pk)))
    except Exception:
        return False
