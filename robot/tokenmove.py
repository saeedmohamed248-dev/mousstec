"""robot/tokenmove.py — a robot's new key reaches its brain by itself.

The robot's computer is sealed inside it: after «تدوير توكن الجهاز» on its page, nobody can open
brain.ini to paste the new key. So the old key keeps working until the brain's next heartbeat
(every 30 s), whose answer carries the new key; the brain writes it in its brain.ini and restarts
on it — and the moment it beats with the new key, the old one stops working (MOST_S at the latest).

Only the key's hash is ever stored on the device; the new key itself waits in the cache, for the
brain only (an answer to a beat made with the old key, from a brain), and is gone once taken.
The ESP32 boards keep the key they were flashed with: they're re-flashed with the new one.
"""

from __future__ import annotations

MOST_S = 7 * 24 * 3600            # the brain off for a week: the old key stops all the same


def _move_key(device_pk) -> str:
    return f"robot:tokenmove:{device_pk}"


def _old_key(old_hash: str) -> str:
    return f"robot:oldtoken:{old_hash}"


def begin(device, old_hash: str, new_token: str) -> None:
    """`device` was just given `new_token` (its old key's hash: `old_hash`)."""
    from django.core.cache import cache

    if not old_hash:
        return
    gone = (cache.get(_move_key(device.pk)) or {}).get("old")
    if gone:                                       # rotated twice before the brain came: one move
        cache.delete(_old_key(gone))
        old_hash = gone
    cache.set(_move_key(device.pk), {"old": old_hash, "new": new_token}, MOST_S)
    cache.set(_old_key(old_hash), device.pk, MOST_S)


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
    return RobotDevice.objects.filter(pk=pk, is_active=True).first()


def for_brain(device, old_key_used: bool, brain: bool) -> str:
    """The new key, in the answer to a beat — '' unless the brain beat with the old key. A beat
    with the new key ends the move: the old key stops working."""
    from django.core.cache import cache

    move = cache.get(_move_key(device.pk))
    if not move or not brain:
        return ""
    if old_key_used:
        return move["new"]
    cache.delete(_old_key(move["old"]))
    cache.delete(_move_key(device.pk))
    return ""
