"""The bridge and the camera keep the robot's new key by themselves (robot/tokenmove.py).

After «تدوير توكن الجهاز» the server hands the new key to each board in an answer; the board keeps
it in its flash (NVS) and uses it from then on, so nobody opens the robot to re-flash it. The key
code of each sketch is cut out and compiled here with g++ against a fake Preferences (the flash)
and a fake String, then:

* a fresh board uses the key it was flashed with;
* a handed-over key is used at once, and still after a restart;
* re-flashing the SAME sketch (a firmware update) keeps the handed-over key;
* flashing a DIFFERENT key by hand wins, and the kept one is forgotten;
* anything that isn't a plain key (too short, a newline, a header) is ignored;
* 📦 a firmware updated over the air (built in CI with the placeholders, not the shop's Wi-Fi or
  key) keeps the Wi-Fi, server and key the board was flashed with once by hand — and its kept key.

Skipped where no C++ compiler is installed.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"

FAKE = r"""
#include <cstdio>
#include <cstring>
#include <cctype>
#include <cstdarg>
#include <map>
#include <string>

class String {
 public:
  std::string s;
  String() {}
  String(const char* c) : s(c ? c : "") {}
  String(const std::string& x) : s(x) {}
  unsigned length() const { return s.size(); }
  const char* c_str() const { return s.c_str(); }
  bool operator==(const char* c) const { return s == c; }
  bool operator==(const String& o) const { return s == o.s; }
  String operator+(const char* c) const { return String(s + c); }
};

struct FakeSerial {
  void println(const char* t) { printf("  log: %s\n", t); }
  void printf(const char* f, ...) { va_list a; va_start(a, f); fputs("  log: ", stdout); vprintf(f, a); va_end(a); }
} Serial;

std::map<std::string, std::map<std::string, std::string>> flash;   // survives a "restart"
class Preferences {
  std::string ns_;
 public:
  bool begin(const char* ns, bool) { ns_ = ns; return true; }
  void end() {}
  String getString(const char* k, const char* def) {
    auto& m = flash[ns_]; auto it = m.find(k); return it == m.end() ? String(def) : String(it->second);
  }
  size_t putString(const char* k, const char* v) { flash[ns_][k] = v; return strlen(v); }
  size_t putString(const char* k, const String& v) { return putString(k, v.c_str()); }
  bool remove(const char* k) { return flash[ns_].erase(k) > 0; }
};
"""

SCENARIOS = r"""
const char* OLD = "OLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLDOLD";
const char* NEW = "NEWnewNEWnewNEWnewNEWnewNEWnewNEWnewNEWnewNEWnew";
const char* NEW2 = "abcDEF123abcDEF123abcDEF123abcDEF123abcDEF123abc";
int fails = 0;
#define CHECK(c, what) do { if (!(c)) { printf("FAIL %s\n", what); fails++; } } while (0)

// A "restart" of a board flashed with `flashed`: globals start again, the flash stays.
void boot(const char* flashed) {
  WIFI_SSID = "ShopWifi"; WIFI_PASS = "secret"; API_BASE = "https://shop.mousstec.com/api/robot/v1";
  ROBOT_TOKEN = flashed; robotToken = ""; loadConfig(); loadToken();
}
// A restart on a firmware that came over the air: built with the sketch's placeholders.
void bootOta() {
  WIFI_SSID = "YOUR_WIFI"; WIFI_PASS = "YOUR_PASS"; API_BASE = "https://YOUR-WORKSHOP.mousstec.com/api/robot/v1";
  ROBOT_TOKEN = "PASTE_DEVICE_TOKEN_FROM_ADMIN"; robotToken = ""; loadConfig(); loadToken();
}

int main() {
  boot(OLD);
  CHECK(robotToken == OLD, "a fresh board uses the key it was flashed with");
  takeNewToken(NEW);
  CHECK(robotToken == NEW, "the handed-over key is used at once");
  boot(OLD);
  CHECK(robotToken == NEW, "…and after a restart (kept in flash)");
  takeNewToken(NEW2);
  boot(OLD);
  CHECK(robotToken == NEW2, "rotated twice: the newest is kept");
  boot(NEW);
  CHECK(robotToken == NEW, "flashed with another key by hand: that one wins");
  boot(NEW);
  CHECK(robotToken == NEW, "…and the old kept one is forgotten for good");
  const char* bad[] = {"short", "has a space in it 123456789", "line\nbreak1234567890123456789",
                       "X-Robot-Token: abcdefghijklmnopqrstuvwxyz", "", nullptr};
  for (const char* b : bad) { takeNewToken(b); CHECK(robotToken == NEW, "a bad key is ignored"); }
  boot(NEW);
  CHECK(robotToken == NEW, "nothing bad was kept");
  // 📦 Over the air: the placeholders never replace what the board was flashed with.
  bootOta();
  CHECK(configSaved(), "an over-the-air firmware still knows the Wi-Fi and key");
  CHECK(cfgSsid == "ShopWifi" && cfgApi == "https://shop.mousstec.com/api/robot/v1", "…and the shop's server");
  CHECK(robotToken == NEW, "…and uses the key flashed by hand");
  takeNewToken(NEW2);
  bootOta();
  CHECK(robotToken == NEW2, "a key handed over after an over-the-air update survives the next one");
  boot(OLD);
  CHECK(robotToken == OLD, "flashing by hand with another key still wins");
  // A board never flashed with real settings isn't updated over the air.
  flash.clear();
  bootOta();
  CHECK(!configSaved(), "no settings in flash: not safe to update over the air");
  if (!fails) printf("ALL OK\n");
  return fails ? 1 : 0;
}
"""


def _between(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)]


def _settings(src: str) -> str:
    return _between(src, "// ---- Settings kept in flash ----", "// ---- end settings ----")


def _bridge_code() -> str:
    src = (FIRMWARE / "esp32_bridge" / "esp32_bridge.ino").read_text(encoding="utf-8")
    valid = re.search(r"bool tokenLooksValid\(const char\* t\) \{.*?\n\}\n", src, re.S).group(0)
    keep = _between(src, "void loadToken() {", "// ---------------- Updating itself")
    return _settings(src) + "String robotToken;\n" + valid + keep


def _cam_code() -> str:
    src = (FIRMWARE / "esp32_cam" / "esp32_cam.ino").read_text(encoding="utf-8")
    code = _between(src, "String robotToken = ROBOT_TOKEN;", "// A weak 5 V")
    return _settings(src) + code.replace("String robotToken = ROBOT_TOKEN;", "String robotToken;")


@unittest.skipUnless(shutil.which("g++"), "no C++ compiler")
class BoardsKeepTheNewKeyTests(unittest.TestCase):

    def _run(self, code: str):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "t.cpp"
            src.write_text(FAKE + "const char *WIFI_SSID = \"\", *WIFI_PASS = \"\", *API_BASE = \"\", "
                           "*ROBOT_TOKEN = \"\", *WIFI_SSID2 = \"YOUR_WIFI2\", *WIFI_PASS2 = \"YOUR_PASS2\";\n" + code + SCENARIOS, encoding="utf-8")
            exe = Path(d) / "t"
            build = subprocess.run(["g++", "-std=c++17", "-Wall", "-o", str(exe), str(src)],
                                   capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stderr[-3000:])
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout)
        self.assertIn("ALL OK", run.stdout)

    def test_the_bridge(self):
        self._run(_bridge_code())

    def test_the_camera(self):
        self._run(_cam_code())
