/*
 * arduino_mega_motor_control.ino
 * ------------------------------------------------------------------
 * Mouss Tec Robot — Arduino Mega 2560 motor/relay controller.
 *
 * The Mega owns all HIGH-AMP motor logic. It never talks to Wi-Fi; it only
 * receives compact serial frames from the ESP32 and drives an 8-channel 5V
 * relay board that switches the recycled BMW/MINI motors:
 *
 *   Head   : 1x power-window motor  → pan LEFT / RIGHT
 *   Arms   : 2x power-window motors → lift UP / DOWN, self-locking
 *   Tracks : 2x wiper motors        → FORWARD / BACKWARD / TURN
 *
 * Each DC motor uses TWO relays (an H-bridge made of relays) so it can run in
 * both directions. 3 motors that reverse (head + 2 arms) would need 6 relays;
 * the 2 track motors share direction via 2 relays here for an 8-relay budget:
 *
 *   Relay CH1/CH2  → Head motor      (CH1=left coil, CH2=right coil)
 *   Relay CH3/CH4  → Arm LEFT motor  (CH3=up,   CH4=down)
 *   Relay CH5/CH6  → Arm RIGHT motor (CH5=up,   CH6=down)
 *   Relay CH7/CH8  → Track drive     (CH7=forward bus, CH8=backward bus)
 *
 * Turning is done by pulsing one track bus (skid-steer); for independent
 * tracks move to a 2-relay-per-track wiring and expand the map below.
 *
 * SERIAL PROTOCOL (from ESP32 on Serial1 @ 115200):
 *   <ACTUATOR:DIRECTION:DURATION_MS>
 *   e.g. <head:left:800>  <arm_left:up:0>  <track:forward:1500>  <arm_left:stop:0>
 *   Every move is timed (1..5000 ms). A move sent with 0 gets DEFAULT_PULSE_MS:
 *   the worm-gear arms already HOLD position with no power, so there is no need
 *   to keep a relay on — and "run until stop" would stall a window motor at its
 *   end stop (burning motor + relay) or keep the tracks driving if the stop
 *   frame is lost.
 *   <ping:0:0> is a keep-alive the ESP32 sends every second; it moves nothing.
 *
 * SAFETY:
 *   - Only ONE direction relay per motor is ever energized at a time
 *     (the opposite coil is forced OFF first) — prevents dead-shorts.
 *   - A global watchdog kills all relays if no valid frame (the ESP32's 1s
 *     keep-alive included) arrives for WATCHDOG_MS (comms lost → stop moving).
 *   - Every channel has its OWN timer, so the head and an arm moving at the
 *     same time each stop on schedule.
 *   - End-stop LIMIT SWITCHES (the 6 micro switches): head left/right and
 *     each arm up/down. A move toward a pressed switch is refused, and a
 *     running motor stops the moment it reaches its switch — the motor never
 *     stalls against its mechanical end. Wired NC-to-GND so a broken wire
 *     reads as "pressed" (fail-safe: that direction stops). Reported to the
 *     ESP32 as <limit:NAME:DIR>.
 *   - Optional current sensing (ACS712 per motor on A0..A3, set
 *     HAS_CURRENT_SENSORS 1 once fitted): a stall-level current cuts the
 *     motor and readings go back as <cur:NAME:AMPS> / <fault:NAME:AMPS>.
 *     Off by default — unconnected analog pins float and would trip it.
 *   - Relay board is ACTIVE-LOW (the "Relay 5V 8CH Low" module): LOW = on.
 *   - Direction reversal waits REVERSE_DEAD_MS with the motor braked: a
 *     spinning motor switched straight into reverse draws ~2x its stall
 *     current (supply + back-EMF) and arcs/welds the relay contacts.
 *   - Optional EMERGENCY STOP button (HAS_ESTOP): mushroom button NC-to-GND
 *     on pin 36. Pressed (or wire cut) → everything off, every move refused
 *     until it's released. Reported as <estop:on:0> / <estop:off:0>. It is a
 *     SOFTWARE stop: for a product, the same button should also break the
 *     12V motor feed (see WIRING.md §5c).
 * ------------------------------------------------------------------
 */

// ---- Relay channel → Mega digital pins (active-LOW board) ----
const uint8_t CH[8] = {22, 23, 24, 25, 26, 27, 28, 29};

// Named channel indices (0-based into CH[]).
enum {
  HEAD_LEFT = 0, HEAD_RIGHT = 1,
  ARM_L_UP = 2,  ARM_L_DOWN = 3,
  ARM_R_UP = 4,  ARM_R_DOWN = 5,
  TRACK_FWD = 6, TRACK_BWD = 7,
};

// ---- Fitted hardware (match what's on YOUR robot) ----
// (#ifndef: the host test in robot/tests/test_firmware_mega.py sets them.)
#ifndef HAS_LIMIT_SWITCHES
#define HAS_LIMIT_SWITCHES  1   // the 6 micro limit switches (see WIRING.md §5b)
#endif
#ifndef HAS_CURRENT_SENSORS
#define HAS_CURRENT_SENSORS 0   // ACS712 on A0..A3 — set 1 only when installed
#endif
#ifndef HAS_ESTOP
#define HAS_ESTOP           0   // emergency-stop button on ESTOP_PIN — set 1 once wired
#endif

// Limit switch per direction channel (index = relay channel 0..5); tracks
// have none. INPUT_PULLUP, switch NC contact to GND: LOW = free, HIGH =
// pressed (or wire broken → treated as pressed).
const uint8_t LIMIT_PIN[6] = {30, 31, 32, 33, 34, 35};
// E-stop: INPUT_PULLUP, NC contact to GND: LOW = released, HIGH = pressed/cut.
const uint8_t ESTOP_PIN = 36;

const bool ACTIVE_LOW = true;                 // "Relay_5v8ch Low" = active-LOW
const unsigned long WATCHDOG_MS = 3000;       // stop if silent this long
const unsigned long DEFAULT_PULSE_CAP = 5000; // never run a motor > 5s per move
const unsigned long DEFAULT_PULSE_MS = 500;   // a move sent with 0 ms
// 🐛 [FIX]: عكس الاتجاه كان فوري — الموتور لسه بيلف ويتقلب على طول، فبيسحب
// ضعف تيار الـ stall (البطارية + الـ back-EMF) ونقط الريليه بتولّع وبتلحم مع الوقت.
// دلوقتي بيتفرمل (الريليهين off) المدة دي الأول وبعدين يمشي في الاتجاه التاني.
const unsigned long REVERSE_DEAD_MS = 150;

unsigned long lastFrameAt = 0;

// Per-channel move timers: when each energized channel must switch off
// (0 = channel idle). One shared timer would forget the head's deadline the
// moment an arm started moving, leaving the head running until the watchdog.
unsigned long offAt[8] = {0, 0, 0, 0, 0, 0, 0, 0};
// A move waiting out the reversal dead-time: when to energize (0 = none) and
// for how long.
unsigned long startAt[8] = {0, 0, 0, 0, 0, 0, 0, 0};
unsigned long pendingMs[8] = {0, 0, 0, 0, 0, 0, 0, 0};
bool relayOn[8] = {false, false, false, false, false, false, false, false};
// 🐛 [FIX]: الفرملة كانت بتحصل بس لو الموتور «لسه شغال» وقت أمر العكس. لو الحركة خلصت
// بالتايمر من 20 ms وجه أمر للناحية التانية (الراس وهي بتتبع اللي بيتكلم بتعمل كده كتير)،
// الموتور كان لسه بيلف بالقصور الذاتي ويتقلب على طول — نفس التيار العالي ونفس لحام النقط.
// دلوقتي بنفتكر إمتى كل ريليه اتقفل، والعكس بيستنى باقي الـ REVERSE_DEAD_MS.
unsigned long stoppedAt[8] = {0, 0, 0, 0, 0, 0, 0, 0};
bool estopActive = false;
unsigned long lastEstopReport = 0;

// ---- Current sensing (ACS712-20A: 100 mV/A, 2.5 V at 0 A) ----
// One sensor per motor, in series with its common lead. Unfitted sensors read
// ~0 A and are simply ignored.
const uint8_t CUR_PIN[4] = {A0, A1, A2, A3};           // head, arm_l, arm_r, track
const char* CUR_NAME[4] = {"head", "arm_left", "arm_right", "track"};
const uint8_t CUR_PAIR[4][2] = {{HEAD_LEFT, HEAD_RIGHT}, {ARM_L_UP, ARM_L_DOWN},
                                {ARM_R_UP, ARM_R_DOWN}, {TRACK_FWD, TRACK_BWD}};
const float CUR_LIMIT_A[4] = {8.0, 10.0, 10.0, 15.0};  // stall → cut (match the backend)
const float ACS_MV_PER_A = 100.0;
int curZero[4] = {512, 512, 512, 512};                 // calibrated at boot
unsigned long lastCurCheck = 0, lastCurReport = 0;
// A DC motor draws several times its running current for the first moment
// (inrush); ignore that window so every start isn't mistaken for a stall.
const unsigned long INRUSH_BLANK_MS = 250;
unsigned long runSince[4] = {0, 0, 0, 0};

const char* CH_NAME[8] = {"head:left", "head:right", "arm_left:up", "arm_left:down",
                          "arm_right:up", "arm_right:down", "track:forward", "track:backward"};

// True when the end-stop for this direction channel is pressed (or broken).
bool limitHit(int ch) {
#if HAS_LIMIT_SWITCHES
  return ch >= 0 && ch < 6 && digitalRead(LIMIT_PIN[ch]) == HIGH;
#else
  return false;
#endif
}

void reportLimit(int ch) {
  Serial1.print(F("<limit:")); Serial1.print(CH_NAME[ch]); Serial1.print('>');
  Serial.print(F("[MEGA] limit ")); Serial.println(CH_NAME[ch]);
}

unsigned long deadline(unsigned long ms);

void relayWrite(uint8_t idx, bool on) {
  digitalWrite(CH[idx], (on == ACTIVE_LOW) ? LOW : HIGH);
  if (relayOn[idx] && !on) stoppedAt[idx] = deadline(0);   // the motor still coasts a moment
  relayOn[idx] = on;
}

// How long a motor whose `ch` coil was just on must stay braked before it may
// be driven the other way (0 = it's at rest).
unsigned long brakeLeft(int ch) {
  if (relayOn[ch]) return REVERSE_DEAD_MS;
  if (stoppedAt[ch] == 0) return 0;
  unsigned long since = millis() - stoppedAt[ch];
  return since < REVERSE_DEAD_MS ? REVERSE_DEAD_MS - since : 0;
}

void allOff() {
  for (uint8_t i = 0; i < 8; i++) { relayWrite(i, false); offAt[i] = 0; startAt[i] = 0; }
}

// Pressed, or its wire cut (fail-safe).
bool estopPressed() {
#if HAS_ESTOP
  return digitalRead(ESTOP_PIN) == HIGH;
#else
  return false;
#endif
}

void setup() {
  // Start safe: everything off. Set the OFF level BEFORE making the pin an
  // output — a new output starts LOW, and on this active-LOW board LOW = ON,
  // so the other order would pulse every relay (both coils of each motor
  // together) at every boot.
  for (uint8_t i = 0; i < 8; i++) {
    relayWrite(i, false);
    pinMode(CH[i], OUTPUT);
  }
  Serial.begin(115200);             // USB debug
  Serial1.begin(115200);            // link to ESP32 (pins 19 RX1 / 18 TX1)
#if HAS_LIMIT_SWITCHES
  for (uint8_t i = 0; i < 6; i++) pinMode(LIMIT_PIN[i], INPUT_PULLUP);
#endif
#if HAS_ESTOP
  pinMode(ESTOP_PIN, INPUT_PULLUP);
#endif
#if HAS_CURRENT_SENSORS
  // Calibrate each current sensor's zero while every motor is off.
  for (uint8_t m = 0; m < 4; m++) {
    long acc = 0;
    for (int i = 0; i < 32; i++) { acc += analogRead(CUR_PIN[m]); delay(1); }
    curZero[m] = acc / 32;
  }
#endif
  lastFrameAt = millis();
  Serial.println(F("[MEGA] motor controller ready"));
}

// A non-zero deadline (0 means idle/none); dodges the millis() wrap.
unsigned long deadline(unsigned long ms) {
  unsigned long t = millis() + ms;
  return t == 0 ? 1 : t;
}

void energize(int ch, unsigned long durationMs) {
  relayWrite(ch, true);
  offAt[ch] = deadline(durationMs);
}

// Energize exactly one channel of a motor pair, forcing the sibling OFF first.
void driveExclusive(int onCh, int offCh, unsigned long durationMs) {
  // The motor is spinning the other way — powered, or still coasting from a
  // move that just ended.
  unsigned long brakeMs = brakeLeft(offCh);
  relayWrite(offCh, false);         // kill opposite coil (no shoot-through)
  offAt[offCh] = 0;
  startAt[offCh] = 0;
  if (estopActive || limitHit(onCh)) {  // E-stop, or already at the end that way
    relayWrite(onCh, false);
    offAt[onCh] = 0;
    startAt[onCh] = 0;
    if (!estopActive) reportLimit(onCh);
    return;
  }
  if (durationMs == 0) durationMs = DEFAULT_PULSE_MS;
  durationMs = min(durationMs, DEFAULT_PULSE_CAP);
  if (brakeMs || startAt[onCh] != 0) {
    // Brake first; the loop starts it once the dead-time is over. A repeat
    // while still waiting keeps the original start (no endless postponing).
    if (startAt[onCh] == 0) startAt[onCh] = deadline(brakeMs);
    pendingMs[onCh] = durationMs;
    return;
  }
  energize(onCh, durationMs);
}

void stopPair(int a, int b) {
  relayWrite(a, false);
  relayWrite(b, false);
  offAt[a] = 0;
  offAt[b] = 0;
  startAt[a] = 0;
  startAt[b] = 0;
}

void handleCommand(const String& actuator, const String& dir, unsigned long ms) {
  if (actuator == "head") {
    if (dir == "left")       driveExclusive(HEAD_LEFT, HEAD_RIGHT, ms);
    else if (dir == "right") driveExclusive(HEAD_RIGHT, HEAD_LEFT, ms);
    else                     stopPair(HEAD_LEFT, HEAD_RIGHT);
  } else if (actuator == "arm_left") {
    if (dir == "up")         driveExclusive(ARM_L_UP, ARM_L_DOWN, ms);
    else if (dir == "down")  driveExclusive(ARM_L_DOWN, ARM_L_UP, ms);
    else                     stopPair(ARM_L_UP, ARM_L_DOWN);
  } else if (actuator == "arm_right") {
    if (dir == "up")         driveExclusive(ARM_R_UP, ARM_R_DOWN, ms);
    else if (dir == "down")  driveExclusive(ARM_R_DOWN, ARM_R_UP, ms);
    else                     stopPair(ARM_R_UP, ARM_R_DOWN);
  } else if (actuator == "track") {
    if (dir == "forward")    driveExclusive(TRACK_FWD, TRACK_BWD, ms);
    else if (dir == "backward") driveExclusive(TRACK_BWD, TRACK_FWD, ms);
    else                     stopPair(TRACK_FWD, TRACK_BWD);
  } else if (actuator == "all" && dir == "stop") {
    allOff();
  }
}

bool motorRunning(uint8_t m) {
  return offAt[CUR_PAIR[m][0]] != 0 || offAt[CUR_PAIR[m][1]] != 0;
}

float readAmps(uint8_t m) {
  long acc = 0;
  for (int i = 0; i < 8; i++) acc += analogRead(CUR_PIN[m]);
  float mv = ((acc / 8.0) - curZero[m]) * 5000.0 / 1023.0;
  return fabs(mv) / ACS_MV_PER_A;
}

// E-stop pressed → all off at once (and refused while held); report changes.
// 🐛 [FIX]: الحالة كانت بتتبعت مرة واحدة بس وقت التغيير. البريدج لو اتعمله ريستارت والزرار
// مضغوط ماكانش يعرف أبداً، والسيرفر يفضل يبعت حركات والروبوت «مش بيتحرك» من غير سبب ظاهر.
// دلوقتي وهو مضغوط بيتعاد كل ثانيتين.
void checkEstop() {
  bool now = estopPressed();
  if (now == estopActive) {
    if (now && millis() - lastEstopReport >= 2000) {
      Serial1.print(F("<estop:on:0>"));
      lastEstopReport = millis();
    }
    return;
  }
  estopActive = now;
  if (now) allOff();
  Serial1.print(now ? F("<estop:on:0>") : F("<estop:off:0>"));
  lastEstopReport = millis();
  Serial.println(now ? F("[MEGA] EMERGENCY STOP") : F("[MEGA] e-stop released"));
}

// Start the moves whose reversal dead-time is over.
void startPending() {
  for (uint8_t ch = 0; ch < 8; ch++) {
    if (startAt[ch] == 0 || (long)(millis() - startAt[ch]) < 0) continue;
    startAt[ch] = 0;
    uint8_t sib = ch ^ 1;           // channels pair up as 0/1, 2/3, 4/5, 6/7
    if (estopActive || relayOn[sib]) continue;
    if (limitHit(ch)) { reportLimit(ch); continue; }
    energize(ch, pendingMs[ch]);
  }
}

// Stop any running channel whose end-stop was just reached.
void checkLimits() {
  for (uint8_t ch = 0; ch < 6; ch++) {
    if (offAt[ch] != 0 && limitHit(ch)) {
      relayWrite(ch, false);
      offAt[ch] = 0;
      reportLimit(ch);
    }
  }
}

// Every 50 ms: cut a stalled motor at once; every 1 s: report running motors.
void checkCurrents() {
#if !HAS_CURRENT_SENSORS
  return;
#endif
  unsigned long now = millis();
  if (now - lastCurCheck < 50) return;
  lastCurCheck = now;
  bool report = (now - lastCurReport >= 1000);
  if (report) lastCurReport = now;
  for (uint8_t m = 0; m < 4; m++) {
    if (!motorRunning(m)) { runSince[m] = 0; continue; }
    if (runSince[m] == 0) runSince[m] = now;
    if (now - runSince[m] < INRUSH_BLANK_MS) continue;
    float a = readAmps(m);
    if (a >= CUR_LIMIT_A[m]) {
      stopPair(CUR_PAIR[m][0], CUR_PAIR[m][1]);
      Serial1.print('<'); Serial1.print("fault:"); Serial1.print(CUR_NAME[m]);
      Serial1.print(':'); Serial1.print(a, 2); Serial1.print('>');
    } else if (report) {
      Serial1.print('<'); Serial1.print("cur:"); Serial1.print(CUR_NAME[m]);
      Serial1.print(':'); Serial1.print(a, 2); Serial1.print('>');
    }
  }
}

// Parse "<actuator:direction:ms>" out of the serial stream.
void parseFrame(const String& frame) {
  int p1 = frame.indexOf(':');
  int p2 = frame.indexOf(':', p1 + 1);
  if (p1 < 0 || p2 < 0) return;
  String actuator = frame.substring(0, p1);
  String dir = frame.substring(p1 + 1, p2);
  // 🐛 [FIX]: مدة سالبة ("-1") كانت بتتحول لرقم unsigned ضخم وتمشي الموتور
  // ٥ ثواني كاملة. أي مدة مش صالحة = النبضة الافتراضية.
  long raw = frame.substring(p2 + 1).toInt();
  unsigned long ms = raw > 0 ? (unsigned long) raw : 0;
  handleCommand(actuator, dir, ms);
  lastFrameAt = millis();
}

// One buffer PER port: a half-typed USB test frame must not splice into a
// frame arriving from the ESP32.
String bufEsp, bufUsb;

void readSerial(Stream& s, String& buf) {
  while (s.available()) {
    char c = (char) s.read();
    if (c == '<') { buf = ""; }
    else if (c == '>') { parseFrame(buf); buf = ""; }
    else { buf += c; if (buf.length() > 48) buf = ""; }  // overflow guard
  }
}

void loop() {
  readSerial(Serial1, bufEsp);   // commands from ESP32
  readSerial(Serial, bufUsb);    // manual testing over USB (Serial Monitor)

  checkEstop();
  checkLimits();
  checkCurrents();
  startPending();

  // Timed-move expiry, per channel. Signed difference so it survives the
  // ~49-day millis() rollover.
  unsigned long now = millis();
  for (uint8_t i = 0; i < 8; i++) {
    if (offAt[i] != 0 && (long)(now - offAt[i]) >= 0) {
      relayWrite(i, false);
      offAt[i] = 0;
    }
  }

  // Watchdog: comms silent (not even the 1s keep-alive) → stop everything.
  if (millis() - lastFrameAt > WATCHDOG_MS) {
    allOff();
    lastFrameAt = millis();  // re-arm so we don't spam
  }
}
