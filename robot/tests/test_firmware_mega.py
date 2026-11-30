"""The Mega's motor firmware, compiled for the PC and checked step by step.

arduino_mega_motor_control.ino drives the relays that switch 12V motors: a bug
there burns a motor or welds a relay, and nobody sees it until it smokes. The
whole sketch is compiled here with g++ against a tiny fake Arduino (pins,
millis(), the two serial ports), then scenarios run on it and every relay write
is watched:

* the two coils of one motor are NEVER energized together;
* reversing a spinning motor brakes it REVERSE_DEAD_MS first;
* each move ends on its own timer, capped at 5 s, and a bad duration ("-1")
  doesn't run the motor for the cap;
* a pressed end-stop refuses the move / stops it, the watchdog stops
  everything when the ESP32 goes quiet, and the E-stop button holds it all off.

Skipped where no C++ compiler is installed.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKETCH = (Path(__file__).resolve().parents[1] / "firmware" / "arduino_mega_motor_control"
          / "arduino_mega_motor_control.ino")

FAKE_ARDUINO = r"""
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <string>
#include <vector>
#include <deque>
using std::fabs;

#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define A0 54
#define A1 55
#define A2 56
#define A3 57
#define F(s) (s)
#include <type_traits>
template <class A, class B> typename std::common_type<A, B>::type min(A a, B b) { return a < b ? a : b; }

unsigned long fakeNow = 0;
unsigned long millis() { return fakeNow; }
void delay(unsigned long ms) { fakeNow += ms; }

int pinLevel[80];
int pinInput[80];
struct Event { unsigned long t; int pin; int level; };
std::vector<Event> writes;
std::vector<std::string> violations;

void checkPairs();
void pinMode(int, int) {}
void digitalWrite(int pin, int level) {
  pinLevel[pin] = level;
  writes.push_back({fakeNow, pin, level});
  checkPairs();
}
int digitalRead(int pin) { return pinInput[pin]; }
int analogRead(int) { return 512; }

class String {
 public:
  std::string s;
  String() {}
  String(const char* c) : s(c) {}
  String(const std::string& x) : s(x) {}
  String& operator=(const char* c) { s = c; return *this; }
  String& operator+=(char c) { s += c; return *this; }
  bool operator==(const char* c) const { return s == c; }
  unsigned length() const { return s.size(); }
  int indexOf(char c, int from = 0) const {
    size_t p = s.find(c, from); return p == std::string::npos ? -1 : (int) p;
  }
  String substring(int a) const { return a >= (int) s.size() ? String() : String(s.substr(a)); }
  String substring(int a, int b) const { return String(s.substr(a, b - a)); }
  long toInt() const { return atol(s.c_str()); }
};

class Stream {
 public:
  std::deque<char> in;
  std::string out;
  void begin(long) {}
  int available() { return (int) in.size(); }
  int read() { char c = in.front(); in.pop_front(); return c; }
  void print(const char* t) { out += t; }
  void print(char c) { out += c; }
  void print(float f, int d) { char b[32]; snprintf(b, sizeof b, "%.*f", d, f); out += b; }
  void println(const char* t) { out += t; out += '\n'; }
};
Stream Serial, Serial1;
"""

SCENARIOS = r"""
// Relay pins 22..29, active-LOW: LOW = coil on.
bool on(int ch) { return pinLevel[22 + ch] == LOW; }
void checkPairs() {
  for (int p = 0; p < 8; p += 2)
    if (pinLevel[22 + p] == LOW && pinLevel[23 + p] == LOW) {
      char b[64]; snprintf(b, sizeof b, "both coils of pair %d on at %lu", p / 2, fakeNow);
      violations.push_back(b);
    }
}
void send(const char* frame) { for (const char* c = frame; *c; c++) Serial1.in.push_back(*c); }
// Run the loop for `ms`, 1 ms per pass, feeding the ESP32 keep-alive each second.
void run(unsigned long ms, bool keepAlive = true) {
  for (unsigned long i = 0; i < ms; i++) {
    if (keepAlive && fakeNow % 1000 == 0) send("<ping:0:0>");
    loop(); fakeNow++;
  }
}
// When a relay channel last switched on (ULONG_MAX = never since `from`).
unsigned long lastOn(int ch, unsigned long from) {
  unsigned long t = (unsigned long) -1;
  for (auto& e : writes) if (e.pin == 22 + ch && e.level == LOW && e.t >= from) t = e.t;
  return t;
}
int fails = 0;
#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL %s (t=%lu)\n", what, fakeNow); fails++; } } while (0)

void reset() {
  send("<all:stop:0>"); run(5);
  for (int i = 0; i < 80; i++) pinInput[i] = LOW;   // switches free, e-stop released
  run(200);                                          // every motor braked to rest
  Serial1.out.clear();
}

int main() {
  // Before setup() the relay pins float as inputs: the board sees them as off.
  for (int i = 0; i < 80; i++) { pinLevel[i] = HIGH; pinInput[i] = LOW; }
  fakeNow = 1000;
  setup();
  for (int ch = 0; ch < 8; ch++) CHECK(!on(ch), "every relay off after boot");
  // Not one relay ever clicked on during boot (the active-LOW pitfall).
  for (auto& e : writes) CHECK(e.level == HIGH, "no relay pulsed at boot");

  // A timed move ends on its own.
  reset();
  send("<head:left:800>"); run(2);
  CHECK(on(0) && !on(1), "head left runs");
  run(790); CHECK(on(0), "still running before 800 ms");
  run(20); CHECK(!on(0), "stopped after 800 ms");

  // 0 → the default pulse; too long → the 5 s cap; negative → the default, not the cap.
  reset();
  send("<arm_left:up:0>"); run(2); run(497); CHECK(on(2), "default pulse still on at 499 ms");
  run(10); CHECK(!on(2), "default pulse 500 ms");
  reset();
  send("<track:forward:99999>"); run(4990); CHECK(on(6), "capped move on at 4.99 s");
  run(20); CHECK(!on(6), "capped at 5 s");
  reset();
  send("<track:backward:-1>"); run(600); CHECK(!on(7), "negative duration = default pulse, not 5 s");

  // Each channel keeps its own timer.
  reset();
  send("<head:right:300>"); run(100);
  send("<arm_right:down:1000>"); run(250);
  CHECK(!on(1), "head stopped on its own time");
  CHECK(on(5), "arm still moving");
  run(760); CHECK(!on(5), "arm stopped on its own time");

  // Reversing a running motor: braked REVERSE_DEAD_MS first, then the other way.
  reset();
  send("<head:left:2000>"); run(500);
  unsigned long t0 = fakeNow;
  send("<head:right:600>"); run(2);
  CHECK(!on(0) && !on(1), "reversal: both coils off (braking)");
  run(140); CHECK(!on(1), "reversal: still braking at 140 ms");
  run(20); CHECK(on(1), "reversal: running the other way after the dead-time");
  CHECK(lastOn(1, t0) - t0 >= 150, "reversal waited 150 ms");
  run(560); CHECK(on(1), "reversed move gets its full time");
  run(60); CHECK(!on(1), "reversed move ends");
  // Stop during the dead-time cancels the pending start.
  reset();
  send("<track:forward:2000>"); run(300);
  send("<track:backward:2000>"); run(50);
  send("<track:stop:0>"); run(300);
  CHECK(!on(6) && !on(7), "stop cancels a pending reversal");
  // From rest there's no wait.
  reset();
  send("<arm_left:down:400>"); run(2); CHECK(on(3), "from rest starts at once");
  // A move that JUST ended on its timer still coasts: the other way waits out
  // the rest of the brake time (head-follow sends left/right back to back).
  reset(); run(300);
  send("<head:left:300>"); run(310);
  CHECK(!on(0), "left move over on its timer");
  unsigned long t1 = fakeNow;
  send("<head:right:400>"); run(2);
  CHECK(!on(0) && !on(1), "a motor stopped 10 ms ago is braked before reversing");
  run(150); CHECK(on(1), "reverses once the brake time is over");
  CHECK(lastOn(1, t1) - t1 < 150, "waits only what's left of the brake");
  // Long after a stop there's no wait.
  reset(); run(300);
  send("<head:left:300>"); run(2); CHECK(on(0), "a motor at rest long enough starts at once");

  // End-stops: refuse a move into a pressed switch; stop a running one at it.
  reset();
  pinInput[30] = HIGH;                                   // head-left switch pressed
  send("<head:left:800>"); run(5);
  CHECK(!on(0), "move into a pressed end-stop refused");
  CHECK(Serial1.out.find("<limit:head:left>") != std::string::npos, "limit reported to the ESP32");
  send("<head:right:300>"); run(5); CHECK(on(1), "the other way is still allowed");
  reset();
  send("<arm_right:up:3000>"); run(200); CHECK(on(4), "arm going up");
  pinInput[34] = HIGH; run(2); CHECK(!on(4), "stopped the moment it reached the switch");
  pinInput[34] = LOW;

  // Watchdog: the ESP32 goes quiet → everything stops within 3 s.
  reset();
  send("<track:forward:5000>"); run(10);
  run(3100, false); CHECK(!on(6), "watchdog stops a move when the link is silent");

  // Garbage never moves anything.
  reset();
  send("<head:up:500>"); send("<legs:left:500>"); send("<head>"); send("<<<>>>");
  send("<head:left:900"); send("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx>");
  run(50);
  for (int ch = 0; ch < 8; ch++) CHECK(!on(ch), "bad frames move nothing");

#if HAS_ESTOP
  // E-stop: everything off at once, moves refused while held, fine after release.
  reset();
  send("<head:left:3000>"); send("<track:forward:3000>"); run(100);
  pinInput[36] = HIGH; run(2);
  for (int ch = 0; ch < 8; ch++) CHECK(!on(ch), "e-stop cuts every relay");
  CHECK(Serial1.out.find("<estop:on:0>") != std::string::npos, "e-stop reported");
  send("<arm_left:up:500>"); run(300); CHECK(!on(2), "moves refused while the e-stop is held");
  // Still pressed: said again, so a bridge that restarted meanwhile learns it.
  Serial1.out.clear(); run(2100);
  CHECK(Serial1.out.find("<estop:on:0>") != std::string::npos, "e-stop state repeated while held");
  pinInput[36] = LOW; run(2);
  CHECK(Serial1.out.find("<estop:off:0>") != std::string::npos, "release reported");
  send("<arm_left:up:500>"); run(5); CHECK(on(2), "moves again after release");
  // Pending reversal is dropped when the e-stop is hit during the dead-time.
  reset();
  send("<head:left:2000>"); run(200); send("<head:right:2000>"); run(20);
  pinInput[36] = HIGH; run(300); pinInput[36] = LOW; run(300);
  CHECK(!on(0) && !on(1), "e-stop drops a pending reversal");
#endif

  for (auto& v : violations) { printf("FAIL %s\n", v.c_str()); fails++; }
  if (!fails) printf("ALL OK\n");
  return fails ? 1 : 0;
}
"""


def _build_and_run(tmp: Path, defines: list[str]) -> subprocess.CompletedProcess:
    src = tmp / "mega.cpp"
    src.write_text(FAKE_ARDUINO + "\n#line 1 \"arduino_mega_motor_control.ino\"\n"
                   + SKETCH.read_text(encoding="utf-8") + "\n#line 1 \"scenarios\"\n" + SCENARIOS,
                   encoding="utf-8")
    exe = tmp / "mega"
    subprocess.run(["g++", "-std=c++17", "-O1", "-Wall", *defines, "-o", str(exe), str(src)],
                   check=True, capture_output=True, text=True)
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)


@unittest.skipUnless(shutil.which("g++"), "no C++ compiler")
class MegaFirmwareTests(unittest.TestCase):

    def _check(self, defines):
        with tempfile.TemporaryDirectory() as d:
            try:
                run = _build_and_run(Path(d), defines)
            except subprocess.CalledProcessError as exc:
                self.fail("the Mega sketch didn't compile:\n" + exc.stderr[-3000:])
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("ALL OK", run.stdout)

    def test_as_shipped(self):
        """The configuration in the file (limit switches on, no e-stop)."""
        self._check([])

    def test_with_emergency_stop_button(self):
        self._check(["-DHAS_ESTOP=1"])

    def test_with_current_sensors(self):
        """Sensors fitted and reading 0 A: nothing trips, the rest still holds."""
        self._check(["-DHAS_CURRENT_SENSORS=1", "-DHAS_ESTOP=1"])
