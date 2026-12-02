"""🔁 موتور الراس من الكاميرا مباشرة (esp32_cam.ino ‹HEAD_RELAYS›) — من غير ميجا ولا بريدج.

نفس قواعد أمان الميجا، على كود الكاميرا نفسه (متكمبايل للبي سي بـ g++ قدام أردوينو مزيّف):
* عمره ما يشغّل الريليهين مع بعض.
* قبل ما يعكس: فرملة ١٥٠ ms — حتى لو الحركة اللي قبلها خلصت من لحظات (الموتور لسه بيلف).
* كل حركة ليها وقت وبتقف لوحدها، وأقصاها ٥ ثواني؛ ٠ = نص ثانية.
* «stop» بيقفل كل حاجة وبيلغي حركة مستنية.
* الأوامر لأجزاء تانية (الدراع/الجنزير) أو بشكل غلط بتتجاهل.

Skipped where no C++ compiler is installed.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKETCH = Path(__file__).resolve().parents[1] / "firmware" / "esp32_cam" / "esp32_cam.ino"

FAKE = r"""
#include <cstdio>
#include <cstring>
#include <string>
unsigned long fakeNow = 1000;
unsigned long millis() { return fakeNow; }
int pinLevel[64];
void digitalWrite(int p, int v) { pinLevel[p] = v; }
#define LOW 0
#define HIGH 1
struct portMUX_TYPE { int x; };
#define portMUX_INITIALIZER_UNLOCKED {0}
#define portENTER_CRITICAL(m) (void)(m)
#define portEXIT_CRITICAL(m) (void)(m)
struct FakeSerial { template <class... A> void printf(const char*, A...) {} } Serial;
#define RELAY_ACTIVE_LOW 1
#define HEAD_LEFT_PIN 13
#define HEAD_RIGHT_PIN 15
bool headRelays = true;
"""

SCENARIOS = r"""
int fails = 0;
#define CHECK(c, m) do { if (!(c)) { printf("FAIL %s\n", m); fails++; } } while (0)
bool L() { return pinLevel[13] == LOW; }      // active-LOW: LOW = relay on
bool R() { return pinLevel[15] == LOW; }
void run(unsigned long ms) { for (unsigned long i = 0; i < ms; i++) { fakeNow++; headTick(); CHECK(!(L() && R()), "never both relays"); } }

int main() {
  pinLevel[13] = pinLevel[15] = HIGH;
  headAllOff();
  headFrame("<head:left:300>"); run(2);
  CHECK(L() && !R(), "left starts at once from rest");
  run(310); CHECK(!L(), "a timed move ends by itself");

  // Reversing 10 ms after a move ended: braked for the rest of the 150 ms first.
  headFrame("<head:right:400>"); run(2);
  CHECK(!L() && !R(), "braked before reversing (the motor still coasts)");
  run(150); CHECK(R(), "reverses once the brake time is over");

  // Reversing a running motor: off first, then 150 ms, then the other way.
  headFrame("<head:left:2000>"); run(2);
  CHECK(!L() && !R(), "running motor: off before the other way");
  run(160); CHECK(L(), "then it goes left");

  // Stop cancels everything, including a move waiting for its brake.
  headFrame("<head:right:500>"); run(2); headFrame("<head:stop:0>"); run(300);
  CHECK(!L() && !R(), "stop cancels a waiting reversal");

  // 0 = the 500 ms default; anything huge is capped at 5 s.
  run(300);
  headFrame("<head:left:0>"); run(450); CHECK(L(), "0 = default (still on at 450 ms)");
  run(100); CHECK(!L(), "default is 500 ms");
  run(300);
  headFrame("<head:right:99999>"); run(4990); CHECK(R(), "long move runs");
  run(20); CHECK(!R(), "capped at 5 s");

  // Same direction again: just longer, no stop in between.
  run(300);
  headFrame("<head:left:300>"); run(200); headFrame("<head:left:300>"); run(200);
  CHECK(L(), "same way again extends the move");
  run(150); CHECK(!L(), "and then stops");

  // Not for this board / garbage: ignored.
  run(300);
  headFrame("<arm_left:up:300>"); headFrame("<head:left"); headFrame("garbage"); headFrame(nullptr); run(2);
  CHECK(!L() && !R(), "other parts and garbage do nothing");

  // HEAD_RELAYS off: nothing moves.
  headRelays = false;
  headFrame("<head:left:300>"); run(2); CHECK(!L(), "off = never drives the pins");
  printf(fails ? "%d FAILED\n" : "ALL OK\n", fails);
  return fails ? 1 : 0;
}
"""


def _between(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)]


@unittest.skipUnless(shutil.which("g++"), "no C++ compiler")
class CameraDrivesTheHeadTests(unittest.TestCase):

    def test_head_rules(self):
        src = SKETCH.read_text(encoding="utf-8")
        rules = _between(src, "// ---------------- The head motor", "// ---- end head rules ----")
        frame = _between(src, "// \"<head:left:300>\" → a move.", "// The head's moves from the server")
        with tempfile.TemporaryDirectory() as tmp:
            c, exe = Path(tmp) / "t.cpp", Path(tmp) / "t"
            c.write_text(FAKE + rules + frame + SCENARIOS, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-O1", "-Wall", "-o", str(exe), str(c)], check=True,
                           capture_output=True, text=True)
            out = subprocess.run([str(exe)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("ALL OK", out.stdout)


if __name__ == "__main__":
    unittest.main()
