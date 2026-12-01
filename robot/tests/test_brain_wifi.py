"""📶 المخ بيبدّل للهوت سبوت لما السيرفر يقع دقيقة، ويرجع للأساسية لما الاحتياطية تقع."""

import configparser
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brain import wifi  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class WifiFallbackTests(unittest.TestCase):
    def make(self, up):
        self.clock, self.ran = Clock(), []
        run = lambda cmd, **kw: self.ran.append(cmd) or SimpleNamespace(stdout="")  # noqa: E731
        return wifi.WifiFallback([("Saeed (2)", "12345678"), ("Router", "pw")], lambda: up[0],
                                 log=lambda *_: None, run=run, system="Darwin", clock=self.clock)

    def test_switches_after_a_minute_down_then_back(self):
        up = [False]
        fb = self.make(up)
        self.ran.clear()                                    # (the Wi-Fi port lookup)
        self.assertIsNone(fb.tick())
        self.clock.t = 30
        self.assertIsNone(fb.tick())                        # not a minute yet
        self.clock.t = 61
        self.assertEqual(fb.tick(), "Saeed (2)")
        self.assertEqual(self.ran[-1], ["networksetup", "-setairportnetwork", "en0", "Saeed (2)", "12345678"])
        self.clock.t = 80
        self.assertIsNone(fb.tick())                        # settling on the new network
        self.clock.t, up[0] = 200, True
        self.assertIsNone(fb.tick())
        self.clock.t, up[0] = 210, False
        fb.tick()
        self.clock.t = 280
        self.assertEqual(fb.tick(), "Router")               # the backup fell too: back to the main one

    def test_never_switches_while_the_server_answers(self):
        fb = self.make([True])
        for t in range(0, 600, 15):
            self.clock.t = t
            self.assertIsNone(fb.tick())

    def test_each_os(self):
        self.assertEqual(wifi.commands("Windows", "A", "x"), ["netsh", "wlan", "connect", "name=A", "ssid=A"])
        self.assertEqual(wifi.commands("Linux", "A", "x"), ["nmcli", "dev", "wifi", "connect", "A", "password", "x"])

    def test_mac_wifi_port(self):
        out = "Hardware Port: Ethernet\nDevice: en0\n\nHardware Port: Wi-Fi\nDevice: en1\n"
        self.assertEqual(wifi.mac_wifi_iface(lambda *a, **k: SimpleNamespace(stdout=out)), "en1")

    def test_off_without_a_backup(self):
        ini = configparser.ConfigParser()
        ini.read_string("[wifi]\nssid = Router\n")
        self.assertIsNone(wifi.from_config(SimpleNamespace(ini=ini, api_base="https://x"), log=lambda *_: None))
        ini.read_string("[wifi]\nssid2 = Saeed (2)\npassword2 = 1\n")
        self.assertIsNotNone(wifi.from_config(SimpleNamespace(ini=ini, api_base="https://x"), log=lambda *_: None))
