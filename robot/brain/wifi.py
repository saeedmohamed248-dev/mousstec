"""📶 الشبكة الاحتياطية: لو السيرفر مش بيرد دقيقة، المخ يبدّل الواي فاي للشبكة التانية
(هوت سبوت الموبايل) ويرجع للأساسية لما هي تقع — زي الكاميرا (WIFI_SSID2).

brain.ini:
    [wifi]
    ssid  = Router-Name        ; الأساسية (اختياري: من غيرها بيرجع لأي شبكة الجهاز فاكرها)
    password =
    ssid2 = Saeed (2)          ; الاحتياطية
    password2 = 12345678

ماك: networksetup · ويندوز: netsh (الشبكة لازم تكون اتوصلت مرة قبل كده) · لينكس: nmcli.
"""

import platform
import subprocess
import threading
import time
from typing import Callable, Optional

CHECK_EVERY_S = 15
DOWN_AFTER_S = 60          # سيرفر مش بيرد المدة دي ⇒ بدّل
SETTLE_S = 45              # بعد التبديل: استنى الشبكة تقوم قبل ما تحكم عليها


def commands(system: str, ssid: str, password: str, iface: str = "") -> list:
    """The command that joins `ssid` on this OS."""
    if system == "Darwin":
        cmd = ["networksetup", "-setairportnetwork", iface or "en0", ssid]
        return cmd + ([password] if password else [])
    if system == "Windows":
        return ["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}"]
    cmd = ["nmcli", "dev", "wifi", "connect", ssid]
    return cmd + (["password", password] if password else [])


def mac_wifi_iface(run=subprocess.run) -> str:
    """«en0» usually; the Wi-Fi port's device from networksetup when it isn't."""
    try:
        out = run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, timeout=10).stdout
    except Exception:  # noqa: BLE001
        return "en0"
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if ("Wi-Fi" in line or "AirPort" in line) and i + 1 < len(lines) and "Device:" in lines[i + 1]:
            return lines[i + 1].split("Device:", 1)[1].strip() or "en0"
    return "en0"


class WifiFallback:
    def __init__(self, networks: list, reachable: Callable[[], bool], *, log=print,
                 run=subprocess.run, system: Optional[str] = None, clock=time.monotonic):
        self.networks = [n for n in networks if n[0]]      # [(ssid, password)], the main one first
        self.reachable, self.log, self.run, self.clock = reachable, log, run, clock
        self.system = system or platform.system()
        self.iface = mac_wifi_iface(run) if self.system == "Darwin" else ""
        self.down_since: Optional[float] = None
        self.quiet_until = 0.0
        self.turn = 0                                       # the next network to try

    def tick(self) -> Optional[str]:
        """One check: the network joined, if it switched."""
        now = self.clock()
        if now < self.quiet_until or not self.networks:
            return None
        if self.reachable():
            self.down_since = None
            return None
        if self.down_since is None:
            self.down_since = now
            return None
        if now - self.down_since < DOWN_AFTER_S:
            return None
        ssid, password = self.networks[self.turn % len(self.networks)]
        self.turn += 1
        self.log(f"[WIFI] السيرفر مش بيرد من {int(now - self.down_since)} ثانية — بدّل لـ «{ssid}»")
        try:
            self.run(commands(self.system, ssid, password, self.iface), capture_output=True, timeout=30)
        except Exception as exc:  # noqa: BLE001
            self.log(f"[WIFI] التبديل لـ «{ssid}» مانفعش: {exc}")
        self.down_since = None
        self.quiet_until = now + SETTLE_S
        return ssid

    def start(self):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001
                    self.log(f"[WIFI] {exc}")
                time.sleep(CHECK_EVERY_S)
        threading.Thread(target=loop, daemon=True).start()
        return self


def server_reachable(api_base: str, timeout: float = 6) -> Callable[[], bool]:
    def check() -> bool:
        import requests
        try:
            requests.get(api_base.rstrip("/") + "/", timeout=timeout)
            return True                  # any answer (even 401/404) means the internet is there
        except Exception:  # noqa: BLE001
            return False
    return check


def from_config(cfg, log=print) -> Optional[WifiFallback]:
    ini = cfg.ini
    if ini is None or not ini.has_section("wifi") or not cfg.api_base:
        return None
    get = lambda k: ini.get("wifi", k, fallback="").strip()  # noqa: E731
    backup = get("ssid2")
    if not backup:
        return None
    networks = [(get("ssid2"), get("password2"))]
    if get("ssid"):
        networks.insert(0, (get("ssid"), get("password")))
        networks = networks[1:] + networks[:1]             # the main one is down: the backup first
    log(f"[WIFI] احتياطي: لو السيرفر وقع دقيقة هيبدّل لـ «{backup}»")
    return WifiFallback(networks, server_reachable(cfg.api_base), log=log)
