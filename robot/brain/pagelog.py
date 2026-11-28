"""robot/brain/pagelog.py — «📜 لوج الروبوت» on its page on the server: the log's newest lines go up
with each heartbeat (server.heartbeat), so a problem is seen — and fixed — without opening the robot's
computer (it's inside the robot). Lines that couldn't go up go with the next beat; the newest
LOG_KEPT are kept meanwhile. The page can also ask for a restart: the heartbeat's answer says so."""

from __future__ import annotations

import collections
from datetime import datetime

LOG_KEPT, LOG_A_BEAT, LOG_LONGEST = 400, 150, 300


class PageLog:
    def __init__(self, show):
        self.show = show                     # where the log is printed here (the window)
        self.unsent = collections.deque(maxlen=LOG_KEPT)

    def __call__(self, line: str) -> None:
        self.show(line)
        self.unsent.append(f"{datetime.now():%H:%M:%S} {line}"[:LOG_LONGEST])

    def take(self) -> list:
        return [self.unsent.popleft() for _ in range(min(len(self.unsent), LOG_A_BEAT))]

    def back(self, lines: list) -> None:
        self.unsent.extendleft(reversed(lines))


def restart_asked(monitor, log) -> bool:
    if (getattr(monitor, "last_heartbeat", None) or {}).get("restart") is True:
        monitor.last_heartbeat = {}
        log("[HB] the robot's page asked for a restart")
        return True
    return False


def token_moved(monitor, cfg, log) -> bool:
    """Its key was rotated on the robot's page: the heartbeat's answer brings the new one
    (robot/tokenmove.py), written into brain.ini here — the computer is sealed inside the robot,
    nobody opens it — and the brain restarts on it. True when it did."""
    import re

    new = str((getattr(monitor, "last_heartbeat", None) or {}).get("new_token") or "").strip()
    path = getattr(cfg, "source", None)
    if not new or not path or not re.fullmatch(r"[A-Za-z0-9_\-]{20,128}", new):
        return False
    try:
        text = path.read_text(encoding="utf-8")
        text, n = re.subn(r"(?m)^(\s*token\s*=).*$", lambda m: f"{m.group(1)} {new}", text, count=1)
        if not n:
            return False
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        log(f"[HB] the new key came but brain.ini couldn't be written: {exc}")
        return False
    monitor.last_heartbeat = {}
    cfg.token = new
    log("[HB] the robot's key was changed on its page: brain.ini updated — restarting on it")
    return True
