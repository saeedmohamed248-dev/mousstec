"""robot/wifimove.py — 📶 تغيير واي فاي الروبوت من السوبر أدمن (/superadmin/robots/brain/) من غير ما حد يفتحه.

The owner types a network's name and password; every board of that robot that knows how (it says so by
sending «wifi» in its call: the desk robot's body in its heartbeat, its camera with its frame) is handed
them in the answer, tries them, and keeps them only once this server answered through the new network —
else it goes back to the old one and says why (robot/firmware/…/mouss_wifi.h).

The password is never written in the database, a log or a page: it waits encrypted in the cache, for at
most KEEP_S, and is wiped as soon as every board of the robot has said how it went.
"""

from __future__ import annotations

import logging
import secrets
import time

logger = logging.getLogger("mouss_tec_core")

KEEP_S = 24 * 3600                # the robot off for a day: type it again
REMEMBER_S = 30 * 24 * 3600       # which network each board is on
FRESH_S = 5 * 60                  # a board heard from this recently is waited for
PARTS = ("body", "cam")
FINAL = ("ok", "not_joined", "not_found", "no_server", "bad", "restarted")


def _ask_key(pk) -> str:
    return f"robot:wifimove:{pk}"


def _part_key(pk, part) -> str:
    return f"robot:wifimove:{pk}:{part}"


def problem(ssid: str, password: str) -> str:
    """'' or what is wrong with it: 'ssid' / 'password' (the limits of Wi-Fi itself)."""
    if not 1 <= len(ssid.encode("utf-8")) <= 32 or any(ord(c) < 32 for c in ssid):
        return "ssid"
    if password and not (8 <= len(password) <= 63 and all(32 <= ord(c) < 127 for c in password)):
        return "password"
    return ""


def ask(device, ssid: str, password: str) -> str:
    """The robot is to move to this network. → the order's id."""
    from django.core.cache import cache

    from omnichannel.crypto import encrypt

    order = {"id": secrets.token_hex(6), "ssid": ssid, "at": time.time(), "pass": encrypt(password)}
    cache.set(_ask_key(device.pk), order, KEEP_S)
    return order["id"]


def cancel(device) -> None:
    from django.core.cache import cache

    cache.delete(_ask_key(device.pk))


def answer(device, part: str, report) -> dict | None:
    """In a board's call: `report` = {ssid, id, result} it sent, or None (a board that can't: it is
    never handed a password). → what to put under «wifi» in the answer, or None."""
    from django.core.cache import cache

    if part not in PARTS or not isinstance(report, dict):
        return None
    try:
        got = {k: str(report.get(k) or "")[:32] for k in ("ssid", "id", "result")}
        cache.set(_part_key(device.pk, part), {**got, "at": time.time()}, REMEMBER_S)
        order = cache.get(_ask_key(device.pk))
        if not order or not order.get("pass"):
            return None
        if got["id"] == order["id"]:
            _wipe_when_done(device, order)
            return None
        from omnichannel.crypto import decrypt
        return {"id": order["id"], "ssid": order["ssid"], "pass": decrypt(order["pass"])}
    except Exception:  # an extra: the robot's call is answered regardless
        logger.warning("robot wifi: handover failed for device %s", device.pk, exc_info=True)
        return None


def _wipe_when_done(device, order) -> None:
    """Every board heard from lately has said how it went → the password is gone from here."""
    from django.core.cache import cache

    for part in PARTS:
        seen = cache.get(_part_key(device.pk, part))
        if not seen or time.time() - seen["at"] > FRESH_S:
            continue
        if seen["id"] != order["id"] or seen["result"] not in FINAL:
            return
    cache.set(_ask_key(device.pk), {**order, "pass": ""}, KEEP_S)


def state(device) -> dict | None:
    """For the page (never the password): each board's network and how the last order went. None: this
    robot has no board that can change its Wi-Fi from here."""
    from django.core.cache import cache

    order = cache.get(_ask_key(device.pk)) or {}
    parts = []
    for part in PARTS:
        seen = cache.get(_part_key(device.pk, part))
        if not seen:
            continue
        mine = bool(order) and seen["id"] == order["id"]
        parts.append({"part": part, "ssid": seen["ssid"], "online": time.time() - seen["at"] < 120,
                      "result": (seen["result"] if mine and seen["result"] in FINAL else "waiting") if order else ""})
    if not parts:
        return None
    return {"asked": order.get("ssid", ""), "parts": parts, "waiting": any(p["result"] == "waiting" for p in parts)}
