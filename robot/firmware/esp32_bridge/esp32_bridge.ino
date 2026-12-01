/*
 * esp32_bridge.ino
 * ------------------------------------------------------------------
 * Mouss Tec Robot — ESP32 "brain-stem": Wi-Fi + API + Audio + serial bridge.
 *
 * Responsibilities:
 *   1. Connect to Wi-Fi and the Mouss Tec backend (device-token auth).
 *   2. Poll /motor/pending/ and forward each frame to the Arduino Mega, and
 *      keep the Mega's 3s watchdog fed with a 1s <ping:0:0> (its own task,
 *      so long HTTP calls or speech never starve it).
 *   3. Voice: listen on the INMP441 mic with a simple energy VAD (or a push-
 *      to-talk button), send the utterance as WAV to /voice/, and speak the
 *      reply through the MAX98357A (the backend returns 16 kHz WAV).
 *      Fast voice (on by itself once the server's heartbeat offers it): the
 *      question goes up as µ-law (half the bytes, trailing silence cut), the
 *      answer's voice comes back in the same request, also µ-law, and plays
 *      as it downloads — starting as soon as the speed measured says the
 *      rest will arrive in time. The log says where each wait went (server
 *      or internet).
 *   4. Say whatever the backend queues (dashboard "say", owner paging,
 *      staff face-enrollment name calls, voice-requested scan results).
 *   5. Telemetry every 15s: battery, CPU temp, SD free space, Wi-Fi, and the
 *      per-motor currents the Mega measures (predictive maintenance).
 *   6. Internet outage (SD card): keeps listening, saves what people say on
 *      the card and says so in its own voice; when the net is back it sends
 *      everything to /voice/offline/ and reports the outage (see "Internet
 *      outage" below). A 4G router that keeps Wi-Fi up never hangs it.
 *
 * The ESP32-CAM (vision/faces) is a SEPARATE board (esp32_cam.ino); the two
 * coordinate only through the backend.
 *
 * Its name: the robot answers only when called by name ("يا موس، …"). The
 * classic ESP32 can't run a wake-word model, so the VAD below uploads each
 * utterance and the SERVER checks for the name (robot/wakename.py): speech
 * not addressed to it gets an empty reply and nothing is spoken or stored.
 * Follow-ups within 20 s don't need the name; holding the push-to-talk
 * button skips the name check. Set the name on the dashboard device profile.
 *
 * Libraries: ArduinoJson (v6), built-in WiFi/HTTPClient/SD/SPI.
 * ------------------------------------------------------------------
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>

// A request body held in RAM, handed to HTTPClient as a stream. POST(buffer,
// size) writes the whole body in one call and fails with -3 (SEND_PAYLOAD_
// FAILED) when TLS accepts only part of it — which happens with any camera
// JPEG or voice clip over HTTPS. The stream path sends it in chunks and
// retries partial writes.
class BufStream : public Stream {
  const uint8_t* p_; size_t n_; size_t i_ = 0;
 public:
  BufStream(const uint8_t* p, size_t n) : p_(p), n_(n) {}
  int available() override { return (int)(n_ - i_); }
  int read() override { return i_ < n_ ? p_[i_++] : -1; }
  int peek() override { return i_ < n_ ? p_[i_] : -1; }
  size_t readBytes(char* b, size_t len) {
    size_t k = (n_ - i_ < len) ? n_ - i_ : len;
    memcpy(b, p_ + i_, k); i_ += k; return k;
  }
  size_t write(uint8_t) override { return 0; }
  void flush() override {}
};

#include <ArduinoJson.h>
// The current I2S driver. The legacy <driver/i2s.h> also links the legacy ADC
// driver, and arduino-esp32 3.x (whose analogRead uses the new ADC driver)
// aborts at boot with "ADC: CONFLICT! driver_ng is not allowed to be used with
// the legacy driver".
#include <driver/i2s_std.h>
#include <driver/dac_continuous.h>
#include <esp_system.h>
#include <esp_heap_caps.h>
#include <Preferences.h>
#include <SPI.h>
#include <SD.h>
#include <Update.h>
// CI writes the code's fingerprint here (scripts/build_robot_firmware.py); a build from the
// Arduino IDE is "dev". The server offers a board whose build differs the one it ships.
#if __has_include("build_id.h")
#include "build_id.h"
#endif
#ifndef FW_BUILD
#define FW_BUILD "dev"
#endif

// ---------------- Configuration ----------------
const char* WIFI_SSID   = "YOUR_WIFI";
const char* WIFI_PASS   = "YOUR_PASS";
const char* API_BASE    = "https://YOUR-WORKSHOP.mousstec.com/api/robot/v1";  // the shop's server
const char* ROBOT_TOKEN = "PASTE_DEVICE_TOKEN_FROM_ADMIN";   // the same token as brain.ini's on the PC
const char* FIRMWARE_VERSION = "2.8.0";
// 📦 Updates itself (robot/firmware_ota.py): after this board was flashed ONCE with the settings
// above, every new bridge firmware the server ships is downloaded, checked (MD5) and started by
// itself — and if it can't reach the server in 5 minutes (or restarts 3 times), the board goes
// back to the firmware before. 0 = only by hand from the Arduino IDE.
#define AUTO_UPDATE        1

// ---- Fitted hardware (match what's on YOUR robot) ----
// «مخ موس» on the shop's PC listens, talks and takes the dashboard's commands («say», paging…).
// 1: this board only moves the motors (and says it's alive) — no mic, no speaker, and it never takes a
// command off the PC's queue. 🐛 [FIX]: both polled /commands/pending/: whichever came first took a
// «say», and the PC never said it.
#define BRAIN_ON_PC        1
#define HAS_MIC            1   // INMP441 — needed for voice. Set 0 until it's
                               // wired: an unconnected data pin reads noise
                               // that the VAD would keep uploading.
#define HAS_SD             0   // microSD module: records speech during an
                               // internet outage and sends it when the net is
                               // back. CS→D5, SCK→D18, MISO→D19, MOSI→D23,
                               // VCC→5V (module with a regulator) or 3V3,
                               // GND→GND. Card: FAT32, up to 32 GB.
#define HAS_MOTORS         1   // Arduino Mega + motors fitted. 0 skips polling
                               // /motor/pending/ twice a second, which leaves
                               // the loop (and the mic) more time.
#define HAS_BATTERY_SENSE  0   // 12V divider on GPIO34 (else battery isn't reported)
#define BOOT_CHIME         1   // 3 beeps (low, mid, high) at power-up: proves the
                               // amp + speaker work without the server. A car
                               // tweeter plays only the high one.
#define AUDIO_OUT_DAC      0   // 1 = no MAX98357A board: line-level audio comes
                               // out of GPIO25 (the ESP32's own DAC) into a car
                               // radio's AUX or a car amplifier's input, through
                               // a 10 µF capacitor (+ toward GPIO25). Ground to
                               // the radio/amp ground. Phone earphones on the
                               // same two wires work for a quick test.
#if BRAIN_ON_PC                // the PC hears: the board's mic pin is left alone
#undef HAS_MIC
#define HAS_MIC 0
#endif

// ---- Settings kept in flash ----
// 📦 The firmware the server ships (built in CI) has the placeholders above, not your Wi-Fi or key.
// So the values typed in above are kept in flash the first time the board is flashed with them,
// and a board updated over the air keeps using them. Flashing other values by hand wins.
String cfgSsid, cfgPass, cfgApi, cfgToken;

bool isPlaceholder(const char* v) { return !v || !*v || strstr(v, "YOUR") || strstr(v, "PASTE"); }

void keepSetting(Preferences& prefs, const char* key, const char* v) {
  if (!(prefs.getString(key, "") == v)) prefs.putString(key, v);
}

void loadConfig() {
  Preferences prefs;
  prefs.begin("cfg", false);
  if (!isPlaceholder(WIFI_SSID) && !isPlaceholder(API_BASE) && !isPlaceholder(ROBOT_TOKEN)) {
    keepSetting(prefs, "ssid", WIFI_SSID);
    keepSetting(prefs, "pass", WIFI_PASS);
    keepSetting(prefs, "api", API_BASE);
    keepSetting(prefs, "tok", ROBOT_TOKEN);
  }
  cfgSsid = prefs.getString("ssid", WIFI_SSID);
  cfgPass = prefs.getString("pass", WIFI_PASS);
  cfgApi = prefs.getString("api", API_BASE);
  cfgToken = prefs.getString("tok", ROBOT_TOKEN);
  prefs.end();
}

// The board knows its Wi-Fi and key without the values in the sketch: safe to update over the air.
bool configSaved() { return !isPlaceholder(cfgSsid.c_str()) && !isPlaceholder(cfgToken.c_str()); }
// ---- end settings ----

// ---- Serial link to Arduino Mega (UART2) ----
// ESP32 GPIO17 = TX2 → Mega RX1(19);  ESP32 GPIO16 = RX2 ← Mega TX1(18)
// ⚠️ Mega TX is 5V: put a divider (1k/2k) before ESP32 GPIO16.
#define MEGA_TX 17
#define MEGA_RX 16

// ---- INMP441 I2S microphone (I2S port 0) ----
#define I2S_MIC_SCK   14   // BCLK
#define I2S_MIC_WS    15   // LRCLK / WS
#define I2S_MIC_SD    32   // DATA out of mic

// ---- MAX98357A I2S amplifier (I2S port 1; unused when AUDIO_OUT_DAC) ----
#define I2S_AMP_BCLK  26
#define I2S_AMP_LRC   25
#define I2S_AMP_DIN   22

// ---- microSD (SPI / VSPI) ----
#define SD_CS    5          // SCK 18, MISO 19, MOSI 23

// ---- Misc ----
#define PTT_BUTTON  4       // push-to-talk to GND (optional, INPUT_PULLUP)
#define BATTERY_ADC 34      // 12V battery via 100k/22k divider (input-only pin)
const float BATTERY_DIVIDER = (100.0 + 22.0) / 22.0;
const float BATTERY_EMPTY_V = 11.6, BATTERY_FULL_V = 12.7;   // lead-acid rest volts

// ---- Voice capture ----
const int SAMPLE_RATE = 16000;
#define DAC_RATE  48000                        // DAC line out runs 3x (dacEmit)
#define DAC_UP    (DAC_RATE / SAMPLE_RATE)
#define UP_TAPS   12                           // FIR taps per phase (36 total)
const int MAX_RECORD_MS = 4000;                   // 4s × 16k × 2B = 128 KB
const int FRAME_SAMPLES = 512;                    // 32 ms per VAD frame
const int VAD_START_RMS = 900;                    // highest start level (noisy room)
const int VAD_MIN_START = 250;                    // lowest start level (quiet room)
const int VAD_SILENCE_MS = 700;                   // end of utterance
const int MIN_SPEECH_MS  = 350;                   // ignore clicks/bangs
#define PRE_ROLL_FRAMES 3                         // ~100 ms kept from before the start
#define MIC_JUNK_RMS 20000                        // above this it's a loose wire, not a voice

unsigned long lastHeartbeat = 0, lastMotorPoll = 0, lastCmdPoll = 0;
unsigned long lastTelemetry = 0, lastCatchUp = 0;
bool sdReady = false;

// ---- Internet outage state (see "Internet outage" further down) ----
bool serverUp = true;               // the last request reached the server
bool forceOffline = false;          // "o" in the Serial Monitor: try offline mode
volatile bool probeOk = false;      // netProbeTask saw the server answer again
String apiHost;                     // from API_BASE, for the probe
uint16_t apiPort = 443;
time_t outageFrom = 0, outageTo = 0;  // wall clock, 0 = unknown (no NTP yet)
int outageClips = 0;                // clips saved since the outage began
bool outageToReport = false;
int queuedClips = 0;                // clips on the card waiting to be sent

time_t wallClock() { time_t t = time(nullptr); return t > 1600000000 ? t : 0; }

// Every request reports here: a code > 0 means the server answered (even an
// error page); <= 0 means it couldn't be reached, which starts offline mode.
void noteServer(int code) {
  if (code > 0) {
    if (!serverUp) {
      serverUp = true;
      outageTo = wallClock();
      Serial.println("[NET] server reachable again: sending what was saved");
    }
    return;
  }
  if (!serverUp) return;
  serverUp = false;
  if (!outageToReport) { outageFrom = wallClock(); outageClips = 0; }
  outageToReport = true;
  Serial.println("[NET] server unreachable: offline mode (speech is saved to the SD card)");
}

// Serial2 is written by the loop (motor frames) and the keep-alive task.
SemaphoreHandle_t megaLock;
// Highest current seen per motor since the last telemetry post (amps).
volatile float maxCurrent[4] = {0, 0, 0, 0};
const char* MOTOR_NAMES[4] = {"head", "arm_left", "arm_right", "track"};
// 🐛 [FIX — دورة ناقصة]: زرار الطوارئ ونهايات المشوار كانوا بيتكتبوا في لوج البريدج بس.
// السيرفر والداشبورد مكانوش يعرفوا، فصاحب المحل يدوس «لف الراس» والروبوت ميتحركش من غير
// أي سبب ظاهر. دلوقتي بيروحوا مع الـ telemetry، والطوارئ بتتبعت فوراً أول ما تتغير.
const char* LIMIT_NAMES[8] = {"head:left", "head:right", "arm_left:up", "arm_left:down",
                              "arm_right:up", "arm_right:down", "track:forward", "track:backward"};
volatile int lastLimit = -1;          // end-stop reached since the last telemetry (-1 none)
volatile int8_t estopState = -1;      // -1 never reported (no button fitted), 0 released, 1 pressed
volatile bool estopChanged = false;

// ---------------- Mega link ----------------
void megaSend(const char* frame) {
  if (xSemaphoreTake(megaLock, pdMS_TO_TICKS(200)) == pdTRUE) {
    Serial2.print(frame);
    xSemaphoreGive(megaLock);
  }
}

// Parse "<cur:head:1.23>" / "<fault:head:9.80>" lines coming back from the Mega.
void handleMegaLine(const String& line) {
  int p1 = line.indexOf(':'), p2 = line.indexOf(':', p1 + 1);
  if (p1 < 0 || p2 < 0) return;
  String kind = line.substring(0, p1), name = line.substring(p1 + 1, p2);
  float amps = line.substring(p2 + 1).toFloat();
  // End-stop / e-stop / stall events: in the log, so the shop can tell a
  // motor that "doesn't move" from one that's at its end or stopped by hand.
  // The Mega repeats a held e-stop every 2 s: logged (and sent) only on a change.
  if (kind == "estop") {
    int8_t v = name == "on" ? 1 : 0;
    if (v != estopState) { estopState = v; estopChanged = true; Serial.printf("[MEGA] %s\n", line.c_str()); }
    return;
  }
  if (kind == "limit" || kind == "fault") Serial.printf("[MEGA] %s\n", line.c_str());
  if (kind == "limit") {
    String full = name + ":" + line.substring(p2 + 1);
    for (int i = 0; i < 8; i++) if (full == LIMIT_NAMES[i]) lastLimit = i;
    return;
  }
  if (kind != "cur" && kind != "fault") return;
  for (int i = 0; i < 4; i++) {
    if (name == MOTOR_NAMES[i] && amps > maxCurrent[i]) maxCurrent[i] = amps;
  }
}

// Core-0 task: 1s keep-alive to the Mega + read its current reports. Runs
// independently of Wi-Fi/HTTP/audio so the watchdog only trips if THIS board
// is really dead.
void megaTask(void*) {
  String buf;
  unsigned long lastPing = 0;
  for (;;) {
    if (millis() - lastPing > 1000) { megaSend("<ping:0:0>"); lastPing = millis(); }
    while (Serial2.available()) {
      char c = (char) Serial2.read();
      if (c == '<') buf = "";
      else if (c == '>') { handleMegaLine(buf); buf = ""; }
      else if (buf.length() < 40) buf += c;
    }
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

// ---------------- Wi-Fi ----------------
// TX power: 13 dBm reaches a router across the shop, but on a weak 5V supply
// the radio's current spikes brown the board out mid-connect. After one
// brownout the board remembers it (NVS) and stays at 8.5 dBm, so it never
// boot-loops; typing "w" in the Serial Monitor clears that once the supply
// is fixed (a big capacitor on VIN/GND, a short thick 5V lead).
bool wifiLowPower() {
  Preferences prefs;
  prefs.begin("bridge", false);
  bool low = prefs.getBool("txlow", false);
  if (!low && esp_reset_reason() == ESP_RST_BROWNOUT) {
    low = true;
    prefs.putBool("txlow", true);
  }
  prefs.end();
  return low;
}

void connectWifi() {
  bool low = wifiLowPower();
  // Printed before the radio starts: if the log ends here, the board died
  // (brownout) while switching the radio on, not while connecting.
  Serial.printf("WiFi \"%s\" (TX %s)", cfgSsid.c_str(),
                low ? "8.5 dBm: low, a brownout happened before" : "13 dBm");
  WiFi.mode(WIFI_STA);
  // Power save dozes between beacons and adds up to a few hundred ms to
  // every request: each poll held the loop (and the mic) that much longer,
  // and replies downloaded slower. It only lowers the average current, not
  // the transmit peaks that brown a weak supply out.
  WiFi.setSleep(false);
  // Set before begin() so the first probe goes out at this power too.
  WiFi.setTxPower(low ? WIFI_POWER_8_5dBm : WIFI_POWER_13dBm);
  WiFi.begin(cfgSsid.c_str(), cfgPass.c_str());
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) { delay(400); Serial.print("."); }
  // Clock (UTC) for dating what's recorded offline; it keeps running through
  // an outage once set, and syncs by itself whenever the net is there.
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  if (WiFi.status() != WL_CONNECTED) { Serial.println(" offline"); return; }
  // Signal: -50 is excellent, -70 fair, below -80 too weak for HTTPS.
  Serial.printf(" %s (signal %d dBm)\n", WiFi.localIP().toString().c_str(), (int) WiFi.RSSI());
}

// ---------------- HTTP helpers ----------------
// ONE connection to the backend, kept open and reused by every request. A new
// TLS handshake costs ~1 s and ~40 KB of RAM on the ESP32; doing that for the
// twice-a-second polls would leave the loop no time to listen to the mic
// (the start of "يا موس" would be cut off). All HTTP runs on the loop task,
// so a single shared client is safe. The certificate isn't pinned — the
// device token is what authenticates the robot.
WiFiClientSecure apiTls;
HTTPClient api;

// The robot's key: ROBOT_TOKEN above, until «تدوير توكن الجهاز» on the robot's page — then the
// server hands the new one over in a heartbeat's answer and it's kept in flash (NVS), so nobody
// has to open the robot to re-flash this board (robot/tokenmove.py). See loadToken().
String robotToken = ROBOT_TOKEN;

void apiBegin(const String& path, uint16_t timeoutMs) {
  String url = cfgApi + path;
  api.setReuse(true);
  api.setConnectTimeout(8000);
  // The core waits up to 120 s for a TLS handshake; on a weak link that froze
  // the whole loop (no commands, no voice). Give up after 15 s and retry later.
  apiTls.setHandshakeTimeout(15);
  if (url.startsWith("https://")) { apiTls.setInsecure(); api.begin(apiTls, url); }
  else api.begin(url);
  api.addHeader("X-Robot-Token", robotToken);
  api.setTimeout(timeoutMs);
}

// Finish a request. `clean` = the whole response was read; otherwise the
// connection is in an unknown state, so drop it and the next request
// reconnects.
void apiEnd(bool clean) {
  api.end();
  if (!clean) apiTls.stop();
}

int httpPostJson(const String& path, const String& body, String& out) {
  apiBegin(path, 15000);
  api.addHeader("Content-Type", "application/json");
  int code = api.POST(body);
  out = (code > 0) ? api.getString() : "";
  apiEnd(code > 0);
  noteServer(code);
  return code;
}

int httpGet(const String& path, String& out) {
  apiBegin(path, 10000);
  int code = api.GET();
  out = (code > 0) ? api.getString() : "";
  apiEnd(code > 0);
  noteServer(code);
  return code;
}

// ---------------- Audio: INMP441 mic ----------------
i2s_chan_handle_t micRx = NULL, ampTx = NULL;
dac_continuous_handle_t dacOut = NULL;
// DAC output level, 0..1 ("v <percent>" in the Serial Monitor, kept in NVS).
// Lower it only when the input after the DAC overloads (a car amp's input
// expects a head unit's level, and overdriven speech turns into crackle).
float dacVolume = 0.9f;

// The DAC's DMA runs on I2S0, so in DAC mode the mic moves to I2S1 (free,
// since the MAX98357A isn't used then).
#if AUDIO_OUT_DAC
#define MIC_I2S_PORT I2S_NUM_1
#else
#define MIC_I2S_PORT I2S_NUM_0
#endif

// The INMP441 talks in ONE half of each WS frame (L/R pin on GND = left),
// but which half the ESP32 driver calls "left" isn't reliable across chip
// and IDF versions — read wrong, the mic is silent. So both halves are read
// (stereo) and the one carrying the mic is used: picked at boot from what
// each looks like (micPick), and again by the "m" meter.
int micChan = 0;                                 // 0 = left half, 1 = right
float micDcX = 0, micDcY = 0;                    // DC blocker state

void setupMic() {
  i2s_chan_config_t chan = I2S_CHANNEL_DEFAULT_CONFIG(MIC_I2S_PORT, I2S_ROLE_MASTER);
  // A DMA block holds at most 4092 bytes: 511 stereo 32-bit frames. Eight of
  // them (~255 ms) keep what was said while an HTTP poll held the loop.
  chan.dma_desc_num = 8;
  chan.dma_frame_num = 511;
  if (i2s_new_channel(&chan, NULL, &micRx) != ESP_OK) {
    Serial.println("[MIC] I2S channel failed");
    micRx = NULL;
    return;
  }
  i2s_std_config_t std = {
    .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
    .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO),
    .gpio_cfg = {
      .mclk = I2S_GPIO_UNUSED,     // never drive GPIO0 (the BOOT pin)
      .bclk = (gpio_num_t) I2S_MIC_SCK,
      .ws = (gpio_num_t) I2S_MIC_WS,
      .dout = I2S_GPIO_UNUSED,
      .din = (gpio_num_t) I2S_MIC_SD,
      .invert_flags = {.mclk_inv = false, .bclk_inv = false, .ws_inv = false},
    },
  };
  esp_err_t err = i2s_channel_init_std_mode(micRx, &std);
  if (err == ESP_OK) err = i2s_channel_enable(micRx);
  if (err != ESP_OK) {
    Serial.printf("[MIC] I2S setup failed: %s\n", esp_err_to_name(err));
    i2s_del_channel(micRx);
    micRx = NULL;
    return;
  }
  Serial.println("[MIC] I2S running (SCK 14, WS 15, SD 32)");
  micPick();
}

int32_t micFrame[FRAME_SAMPLES * 2];             // left, right interleaved

// INMP441 sample: 24-bit data left-justified in 32 bits → 16-bit scale (x4).
static inline int32_t micRaw(int32_t v) { return v >> 14; }

// Level of each half over `frames` frames: RMS around its mean, and whether
// it never changed (nothing drives that half). Returns false on no data.
bool micHalves(int frames, float rms[2], bool stuck[2]) {
  double sum[2] = {0, 0}, sum2[2] = {0, 0};
  int32_t first[2] = {0, 0};
  stuck[0] = stuck[1] = true;
  long cnt = 0;
  for (int f = 0; f < frames; f++) {
    size_t got = 0;
    i2s_channel_read(micRx, micFrame, sizeof(micFrame), &got, 100);
    for (int i = 0; i < (int) (got / 8); i++) {
      for (int c = 0; c < 2; c++) {
        int32_t v = micRaw(micFrame[2 * i + c]);
        if (cnt == 0) first[c] = v;
        else if (v != first[c]) stuck[c] = false;
        sum[c] += v;
        sum2[c] += (double) v * v;
      }
      cnt++;
    }
  }
  if (!cnt) return false;
  for (int c = 0; c < 2; c++) {
    double mean = sum[c] / cnt;
    rms[c] = (float) sqrt(max(0.0, sum2[c] / cnt - mean * mean));
  }
  return true;
}

// A half that carries the mic moves (not stuck) and stays far below the
// level of random bits from an undriven line (~75000 on this scale).
static inline bool micPlausible(float rms, bool stuck) { return !stuck && rms < 20000; }

// Choose the half the mic talks in (see micChan). The half the "m" meter
// settled on is remembered (NVS) and kept while it still looks alive; a quiet
// room at boot can't tell two live-looking halves apart, talking can.
void micPick() {
  float rms[2]; bool stuck[2];
  if (!micRx || !micHalves(15, rms, stuck)) { Serial.println("[MIC] no data from I2S"); return; }
  bool ok0 = micPlausible(rms[0], stuck[0]), ok1 = micPlausible(rms[1], stuck[1]);
  Preferences prefs;
  prefs.begin("bridge", true);
  int saved = prefs.getChar("mich", -1);
  prefs.end();
  if (saved == 0 && ok0) micChan = 0;
  else if (saved == 1 && ok1) micChan = 1;
  else if (ok0 && ok1) micChan = rms[1] > rms[0] ? 1 : 0;
  else if (ok1) micChan = 1;
  else micChan = 0;
  micDcX = micDcY = 0;
  Serial.printf("[MIC] left %s %.0f, right %s %.0f → using %s\n",
                stuck[0] ? "stuck" : "level", rms[0], stuck[1] ? "stuck" : "level", rms[1],
                micChan ? "RIGHT" : "LEFT");
  if (!ok0 && !ok1)
    Serial.println("[MIC] neither half looks like a mic: check SD→D32, WS→D15, SCK→D14, "
                   "L/R→GND, VDD→3V3");
}

// Read one 32 ms frame of the mic's half as 16-bit PCM into `out` (DC
// removed: the INMP441 has an offset that would read as constant noise);
// returns its RMS level.
int readMicFrame(int16_t* out) {
  size_t got = 0;
  if (micRx) i2s_channel_read(micRx, micFrame, sizeof(micFrame), &got, 100);
  int n = got / 8;
  double acc = 0;
  for (int i = 0; i < n; i++) {
    float x = (float) micRaw(micFrame[2 * i + micChan]);
    float y = x - micDcX + 0.995f * micDcY;
    micDcX = x;
    micDcY = y;
    int32_t s = constrain((int32_t) lrintf(y), (int32_t) -32768, (int32_t) 32767);
    out[i] = (int16_t) s;
    acc += (double) s * s;
  }
  for (int i = n; i < FRAME_SAMPLES; i++) out[i] = 0;
  return n ? (int) sqrt(acc / n) : 0;
}

bool micPreStale = true;                         // pre-roll frames are from before a gap

void flushMic(int ms) {                          // drop echo of our own speech
#if !HAS_MIC
  return;
#endif
  int16_t tmp[FRAME_SAMPLES];
  for (int t = 0; t < ms; t += 32) readMicFrame(tmp);
  micPreStale = true;
}

// After speech the DAC still has ~170 ms queued, plus the room's echo: the
// mic skips the frames it buffered meanwhile and that tail.
#define AFTER_SPEECH_MS 450

// ---------------- Audio out ----------------
// Line-level audio on GPIO25 from the ESP32's 8-bit DAC, for a car radio's
// AUX or a car amplifier's input (AUDIO_OUT_DAC 1).
void setupDac() {
  dac_continuous_config_t cfg = {
    .chan_mask = DAC_CHANNEL_MASK_CH0,            // CH0 = GPIO25
    .desc_num = 8,
    .buf_size = 2048,                             // 8 x 1024 samples ≈ 170 ms queued
    .freq_hz = DAC_RATE,                          // 3x the audio rate (dacEmit)
    .offset = 0,
    .clk_src = DAC_DIGI_CLK_SRC_APLL,             // exact audio rates
    .chan_mode = DAC_CHANNEL_MODE_SIMUL,
  };
  esp_err_t err = dac_continuous_new_channels(&cfg, &dacOut);
  if (err == ESP_OK) err = dac_continuous_enable(dacOut);
  if (err != ESP_OK) {
    Serial.printf("[AMP] DAC setup failed: %s\n", esp_err_to_name(err));
    if (dacOut) dac_continuous_del_channels(dacOut);
    dacOut = NULL;
    return;
  }
  upsamplerInit();
  // Full swing by default: a speaker with its own amp and volume knob gets
  // the cleanest sound from the most DAC levels ("v" lowers it for a line
  // input that overloads). Stored under a new key, so a low level saved for
  // the old car-amp setup doesn't carry over.
  Preferences prefs;
  prefs.begin("bridge", true);
  dacVolume = prefs.getUChar("vol2", 90) / 100.0f;
  prefs.end();
  Serial.printf("[AMP] ready (DAC line out on GPIO25, volume %d%%; type v <0-100> to change)\n",
                (int) lrintf(dacVolume * 100));
}

// MAX98357A board on I2S1 (AUDIO_OUT_DAC 0).
void setupAmp() {
#if AUDIO_OUT_DAC
  setupDac();
  return;
#endif
  i2s_chan_config_t chan = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
  chan.dma_desc_num = 8;
  chan.dma_frame_num = 256;
  chan.auto_clear = true;          // silence (not the last sound) when idle
  if (i2s_new_channel(&chan, &ampTx, NULL) != ESP_OK) {
    Serial.println("[AMP] I2S channel failed");
    ampTx = NULL;
    return;
  }
  i2s_std_config_t std = {
    .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
    .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO),
    .gpio_cfg = {
      .mclk = I2S_GPIO_UNUSED,
      .bclk = (gpio_num_t) I2S_AMP_BCLK,
      .ws = (gpio_num_t) I2S_AMP_LRC,
      .dout = (gpio_num_t) I2S_AMP_DIN,
      .din = I2S_GPIO_UNUSED,
      .invert_flags = {.mclk_inv = false, .bclk_inv = false, .ws_inv = false},
    },
  };
  // Same samples on both slots: the MAX98357A plays left, right or their
  // mix depending on its SD pin, so it gets the audio either way.
  std.slot_cfg.slot_mask = I2S_STD_SLOT_BOTH;
  esp_err_t err = i2s_channel_init_std_mode(ampTx, &std);
  if (err == ESP_OK) err = i2s_channel_enable(ampTx);
  if (err != ESP_OK) {
    Serial.printf("[AMP] I2S setup failed: %s\n", esp_err_to_name(err));
    i2s_del_channel(ampTx);
    ampTx = NULL;
    return;
  }
  Serial.println("[AMP] ready (BCLK 26, LRC 25, DIN 22)");
}

// ---- DAC line out: 16 kHz speech → 48 kHz, 8-bit ----
// Played straight at 16 kHz, the DAC's sample-and-hold leaves mirror images
// of the speech at 16 kHz − f (12–15 kHz): a harsh hiss over every word on
// a speaker that reaches 20 kHz. So each sample is upsampled 3x through a
// low-pass FIR (images gone), and rounded to 8 bits with first-order noise
// shaping, which moves the rounding noise up towards 24 kHz, out of speech.
float upCoef[DAC_UP][UP_TAPS];
float upHist[UP_TAPS];                           // newest input first
float upErr = 0;                                 // noise-shaping feedback
// Written to the DAC ~3 KB at a time: the driver splits writes under 2 KB
// into half-size DMA blocks, which would cut the queue (~170 ms) in half.
uint8_t dacOutBuf[DAC_UP * 1024];
size_t dacOutLen = 0;

// Windowed-sinc low-pass at 7 kHz (Hamming), split into 3 polyphase rows.
// DC gain 3 makes up for the zeros the upsampling inserts.
void upsamplerInit() {
  const int N = DAC_UP * UP_TAPS;
  const float fc = 7000.0f / DAC_RATE;
  float h[DAC_UP * UP_TAPS], sum = 0;
  for (int n = 0; n < N; n++) {
    float m = n - (N - 1) / 2.0f;
    float sinc = sinf(2 * PI * fc * m) / (PI * m);
    float w = 0.54f - 0.46f * cosf(2 * PI * n / (N - 1));
    h[n] = sinc * w;
    sum += h[n];
  }
  for (int n = 0; n < N; n++) upCoef[n % DAC_UP][n / DAC_UP] = h[n] * DAC_UP / sum;
}

// 8-bit DAC code for y (-1..1), with the rounding error fed back.
uint8_t dacQuantize(float y) {
  float v = y * 127.0f + 128.0f - upErr;
  int q = constrain((int) lrintf(v), 1, 255);
  upErr = constrain(q - v, -1.0f, 1.0f);
  return (uint8_t) q;
}

void dacFlush() {
  size_t written;
  if (dacOutLen) dac_continuous_write(dacOut, dacOutBuf, dacOutLen, &written, -1);
  dacOutLen = 0;
}

// One 16 kHz sample (-1..1) in, three 48 kHz DAC codes out.
void dacEmit(float x) {
  memmove(&upHist[1], &upHist[0], (UP_TAPS - 1) * sizeof(float));
  upHist[0] = x;
  for (int p = 0; p < DAC_UP; p++) {
    float acc = 0;
    for (int k = 0; k < UP_TAPS; k++) acc += upCoef[p][k] * upHist[k];
    dacOutBuf[dacOutLen++] = dacQuantize(acc);
  }
  if (dacOutLen + DAC_UP > sizeof(dacOutBuf)) dacFlush();
}

// A network read can end mid-sample (odd byte count); the odd byte waits for
// the next call so the 16-bit samples never slip out of alignment.
uint8_t dacCarry;
bool dacHasCarry = false;

// Every sound starts from silence and ends by playing out the filter's tail,
// so the line rests at mid-scale between sounds (no click at either end).
void ampBegin() {
  if (!dacOut) return;
  memset(upHist, 0, sizeof(upHist));
  upErr = 0;
  dacOutLen = 0;
  dacHasCarry = false;
}

void ampEnd() {
  if (!dacOut) return;
  for (int i = 0; i < UP_TAPS; i++) dacEmit(0);
  dacFlush();
}

// Play 16-bit mono PCM (16 kHz) through the amp, or the DAC at dacVolume.
void ampWrite(const uint8_t* buf, size_t n) {
  if (dacOut) {
    const float g = dacVolume / 32768.0f;
    size_t i = 0;
    if (dacHasCarry && n) {
      dacEmit((int16_t) (dacCarry | (buf[0] << 8)) * g);
      dacHasCarry = false;
      i = 1;
    }
    for (; i + 1 < n; i += 2) dacEmit((int16_t) (buf[i] | (buf[i + 1] << 8)) * g);
    if (i < n) { dacCarry = buf[i]; dacHasCarry = true; }
    return;
  }
  size_t written;
  if (ampTx) i2s_channel_write(ampTx, buf, n, &written, portMAX_DELAY);
}

// ==== host-testable: plain C++, no Arduino calls ====
// robot/tests/test_firmware_codec.py compiles this block with g++ and checks
// it against the server's Python (robot/audio.py): both ends must agree on
// every µ-law byte, or the robot's voice turns into noise.

// G.711 µ-law: one byte per sample with ~13-bit range on speech — half the
// bytes of 16-bit PCM without the hiss plain 8-bit samples would add. What
// the robot uploads, and what it downloads and plays, on the fast voice.
uint8_t muEncode(int16_t pcm) {
  int sign = (pcm >> 8) & 0x80;
  int v = sign ? -(int) pcm : pcm;
  if (v > 32635) v = 32635;
  v += 0x84;
  int exp = 7;
  for (int mask = 0x4000; !(v & mask) && exp > 0; mask >>= 1) exp--;
  int mant = (v >> (exp + 3)) & 0x0F;
  return (uint8_t) ~(sign | (exp << 4) | mant);
}

int16_t muDecode(uint8_t u) {
  u = ~u;
  int exp = (u >> 4) & 7, mant = u & 0x0F;
  int v = (((mant << 3) + 0x84) << exp) - 0x84;
  return (int16_t) ((u & 0x80) ? -v : v);
}

// How much of a reply (in samples: one µ-law byte each) to hold before
// playing it, or before playing on after it ran dry — like a video player.
// Playing at once stutters whenever the internet is slower than speech;
// waiting for the whole reply made a slow line feel twice as slow. So it
// waits for just enough that, at the download speed measured so far
// (`rate`, samples/s; 0 = not measured yet), the rest arrives before it's
// needed: remaining × (1 − rate/play speed), with a 15 % margin.
// `remaining`: samples not played yet (-1 = length unknown); `cap`: buffer.
uint32_t prebufferSamples(int32_t remaining, float rate, uint32_t cap) {
  const float PLAY = 16000.0f * 1.15f;       // 16 kHz, plus the margin
  const float MIN_SAMPLES = 3200.0f;         // 0.2 s: never start on less
  float room = cap > 2048 ? (float) (cap - 1024) : (float) cap;
  float need;
  if (remaining < 0) need = 8000.0f;         // length unknown: 0.5 s
  else if (rate <= 0) need = (float) remaining;            // speed not known yet
  else if (rate >= PLAY) need = MIN_SAMPLES;
  else need = remaining * (1.0f - rate / PLAY) + MIN_SAMPLES;
  if (remaining >= 0 && need > (float) remaining) need = (float) remaining;
  if (need > room) need = room;
  return (uint32_t) need;
}

// "%D8%A3%D9%8A" → the UTF-8 it stands for (the server percent-encodes the
// Arabic it puts in headers). Returns the length; `out` is always ended.
static int hexDigit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

size_t urlDecode(const char* in, char* out, size_t cap) {
  size_t k = 0;
  if (!cap) return 0;
  for (size_t i = 0; in[i] && k + 1 < cap; i++) {
    int hi, lo;
    if (in[i] == '%' && (hi = hexDigit(in[i + 1])) >= 0 && (lo = hexDigit(in[i + 2])) >= 0) {
      out[k++] = (char) (hi * 16 + lo);
      i += 2;
    } else {
      out[k++] = in[i] == '+' ? ' ' : in[i];
    }
  }
  out[k] = 0;
  return k;
}

// Milliseconds the server reports in "hear=900;think=150;voice=350", summed.
long timingTotalMs(const char* t) {
  long total = 0;
  for (const char* p = t; *p; p++) {
    if (*p != '=') continue;
    long v = 0;
    for (p++; *p >= '0' && *p <= '9'; p++) v = v * 10 + (*p - '0');
    total += v;
    if (!*p) break;
  }
  return total;
}
// 🐛 [FIX]: الفريم كان بيتبعت للميجا زي ما هو من غير أي فحص. فريم ناقص "<" أو ">"
// كان بيلزق في الفريم اللي بعده على سلك الميجا ويتنفّذ غلط. دلوقتي لازم يكون
// "<a:b:n>" بالظبط، أقل من ٤٠ حرف، ومفيهوش "<" أو ">" جوّه.
bool motorFrameOk(const char* f) {
  size_t n = strlen(f);
  if (n < 7 || n > 40 || f[0] != '<' || f[n - 1] != '>') return false;
  int colons = 0;
  for (size_t i = 1; i + 1 < n; i++) {
    char c = f[i];
    if (c == ':') colons++;
    else if (!(isalnum((unsigned char) c) || c == '_')) return false;
  }
  return colons == 2;
}

// A key handed over by the server: what RobotDevice.issue_token makes (letters and digits),
// nothing that could break a header or a line. Anything else is ignored.
bool tokenLooksValid(const char* t) {
  size_t n = strlen(t);
  if (n < 20 || n > 128) return false;
  for (size_t i = 0; i < n; i++) {
    char c = t[i];
    if (!(isalnum((unsigned char) c) || c == '_' || c == '-')) return false;
  }
  return true;
}

// ==== end host-testable ====

// A sine tone generated on the board — no server, no Wi-Fi involved.
void ampTone(int freq, int ms) {
  int16_t buf[256];
  const int total = SAMPLE_RATE * ms / 1000;
  // The DAC gets 90 % of full swing (scaled by the volume in ampWrite); the
  // MAX98357A is loud at 9000 already.
  const float level = dacOut ? 0.9f * 32767 : 9000;
  ampBegin();
  for (int i = 0; i < total; ) {
    int k = min(256, total - i);
    for (int j = 0; j < k; j++, i++) {
      buf[j] = (int16_t) (level * sinf(2.0f * PI * freq * i / SAMPLE_RATE));
    }
    ampWrite((const uint8_t*) buf, k * 2);
  }
  ampEnd();
}

// Read exactly n bytes from the HTTP stream (false on timeout/close).
bool readExact(NetworkClient* s, uint8_t* dst, size_t n) {
  size_t got = 0; unsigned long t0 = millis();
  while (got < n && millis() - t0 < 5000) {
    int a = s->available();
    if (a > 0) got += s->readBytes(dst + got, min((size_t) a, n - got));
    else if (!s->connected()) return false;
    else delay(2);
  }
  return got == n;
}

// The server takes µ-law and answers /voice/ with the reply's voice itself
// (its heartbeat says so). Kept in NVS, so speech saved offline right after
// a restart, before the first heartbeat, is µ-law too.
bool serverUlaw = false;
bool fastVoiceOff = false;          // "f" in the Serial Monitor: compare with the old way
bool fastVoice() { return serverUlaw && !fastVoiceOff; }

// The biggest block malloc can actually give (8-bit capable memory).
size_t largestBlock() { return heap_caps_get_largest_free_block(MALLOC_CAP_8BIT); }

// Memory always left for the link to the server: a TLS (re)connect needs
// ~40 KB in pieces. Firmware 2.4.0 kept a 50 KB voice buffer from boot and
// that left too little — every request failed with -1 and the robot stayed
// offline. Nothing is held now: each question takes what it needs and gives
// it back, and never so much that TLS_RESERVE isn't left free.
#define TLS_RESERVE 24000

// "No memory", said once in a while (not 30 times a second), then a second's
// pause so the loop isn't spent failing.
void noVoiceMemory() {
  static unsigned long last = 0;
  if (!last || millis() - last > 10000) {
    Serial.printf("[VOICE] no memory (largest block %u) — restart the board if it keeps saying this\n",
                  (unsigned) largestBlock());
    last = millis();
  }
  flushMic(1000);
}

// Play a WAV reply AS IT DOWNLOADS: 16 kHz mono, 16-bit PCM or µ-law. It
// starts once enough is buffered for the rest to arrive in time at the speed
// measured so far (prebufferSamples), so a slow line costs a short wait at
// the start instead of the whole download; if the line slows down mid-reply
// it fades out, buffers again and goes on. Loudness was evened out by the
// server (µ-law), so the first bytes can play before the last are known.
// `left`: Content-Length (-1 unknown). `firstSound`: millis() it started.
// Returns true when the whole response was read (the connection is reusable).
bool playWavStream(NetworkClient* s, int32_t left, unsigned long* firstSound) {
  uint8_t hdr[12];
  if (!readExact(s, hdr, 12) || memcmp(hdr, "RIFF", 4) || memcmp(hdr + 8, "WAVE", 4)) {
    Serial.println("[AMP] reply is not a WAV file");
    return false;
  }
  if (left > 0) left -= 12;
  uint16_t format = 0;
  uint8_t ch[8];
  bool found = false;
  while (readExact(s, ch, 8)) {                    // walk chunks to "data"
    if (left > 0) left -= 8;
    uint32_t len = ch[4] | (ch[5] << 8) | (ch[6] << 16) | ((uint32_t) ch[7] << 24);
    if (!memcmp(ch, "data", 4)) { found = true; break; }
    bool fmt = !memcmp(ch, "fmt ", 4);
    for (uint32_t i = 0; i < len; i++) {
      uint8_t b;
      if (!readExact(s, &b, 1)) return false;
      if (fmt && i == 0) format = b;
      if (fmt && i == 1) format |= (uint16_t) b << 8;
    }
    if (left > 0) left -= len;
  }
  if (!found) { Serial.println("[AMP] WAV has no data chunk"); return false; }
  if (format != 1 && format != 7) { Serial.printf("[AMP] WAV format %u not supported\n", format); return false; }
  const bool ulaw = format == 7;
  // Held as µ-law (one byte a sample) whatever arrives: 3 s fit in 48 KB.
  // The link is already up while a reply plays, so no TLS memory is needed.
  int32_t total = (left > 0) ? (ulaw ? left : left / 2) : -1;
  uint32_t cap = 48000;
  if (total > 0 && (uint32_t) total < cap) cap = (uint32_t) total;
  uint8_t* ring = NULL;
  while (!(ring = (uint8_t*) malloc(cap)) && cap > 4096) cap /= 2;
  if (!ring) { Serial.printf("[AMP] no memory for the reply (largest block %u)\n", (unsigned) largestBlock()); return false; }

  uint32_t head = 0, count = 0;                    // next sample to play, samples waiting
  uint32_t got = 0, played = 0;
  bool carry = false, playing = false, done = false;
  uint8_t carryByte = 0;
  int stalls = 0;
  int16_t lastOut = 0;
  unsigned long tFirstByte = 0, tLast = millis(), tStart = millis();
  if (firstSound) *firstSound = 0;
  // 🐛 [FIX]: on the DAC line out (AUDIO_OUT_DAC) the reply is downloaded
  // first and then played with no network reads in between, a full buffer
  // at a time — what 2.3.0 did. Interleaving TLS reads with the DAC (2.4.0,
  // 2.4.1) came out of the speakers as crackle instead of words. The
  // MAX98357A (I2S) keeps playing as it downloads.
  const bool wholeChunks = dacOut != NULL;
  uint8_t net[512];
  int16_t pcm[256];
  ampBegin();
  for (;;) {
    // 1) Take what the network already has, without waiting for more
    //    (never while a DAC chunk is playing).
    while (!done && count < cap && !(wholeChunks && playing)) {
      int a = s->available();
      if (a <= 0) break;
      int room = (int) (cap - count);
      int want = min(a, (int) sizeof(net));
      want = min(want, ulaw ? room : room * 2 - 1);
      if (left > 0 && want > left) want = (int) left;
      if (want <= 0) break;
      int n = s->readBytes(net, want);
      if (n <= 0) break;
      if (left > 0) left -= n;
      tLast = millis();
      if (!tFirstByte) tFirstByte = tLast;
      for (int i = 0; i < n; i++) {
        uint8_t u;
        if (ulaw) u = net[i];
        else if (!carry) { carryByte = net[i]; carry = true; continue; }
        else { u = muEncode((int16_t) (carryByte | (net[i] << 8))); carry = false; }
        ring[(head + count) % cap] = u;
        count++;
        got++;
      }
    }
    if (!done && !(wholeChunks && playing))
      done = left == 0 || (!s->connected() && !s->available()) || millis() - tLast > 5000;

    // 2) Wait until enough is buffered, then play a 16 ms slice.
    if (!playing) {
      if (done && count == 0) break;
      int32_t remaining = total >= 0 ? total - (int32_t) played : -1;
      uint32_t need;
      if (wholeChunks) {                         // the rest of the reply, or a full buffer
        need = (remaining >= 0 && (uint32_t) remaining < cap) ? (uint32_t) remaining : cap;
      } else {
        unsigned long dt = tFirstByte ? millis() - tFirstByte : 0;
        float rate = (got >= 1024 && dt >= 100) ? got * 1000.0f / dt : 0;
        need = prebufferSamples(remaining, rate, cap);
      }
      if (!done && count < need) { delay(2); continue; }
      playing = true;
      if (firstSound && !*firstSound) *firstSound = millis();
    }
    if (count == 0) {
      if (done || (total >= 0 && (int32_t) played >= total)) break;
      // Ran dry: fade out (a hard stop clicks), then buffer up again.
      int16_t fade[160];
      for (int i = 0; i < 160; i++) fade[i] = (int16_t) (lastOut * (159 - i) / 160);
      ampWrite((const uint8_t*) fade, sizeof(fade));
      if (dacOut) dacFlush();
      lastOut = 0;
      playing = false;
      if (!wholeChunks) stalls++;                // a DAC chunk ending isn't a stall
      continue;
    }
    int k = count < 256 ? (int) count : 256;
    for (int i = 0; i < k; i++) { pcm[i] = muDecode(ring[head]); head = (head + 1) % cap; }
    count -= k;
    played += k;
    lastOut = pcm[k - 1];
    ampWrite((const uint8_t*) pcm, k * 2);
  }
  ampEnd();
  free(ring);
  float secs = played / (float) SAMPLE_RATE;
  float fetched = ((tLast > tStart) ? tLast - tStart : 0) / 1000.0f;
  Serial.printf("[AMP] played %.1f s of %s (downloaded in %.1f s%s)\n", secs,
                ulaw ? "µ-law" : "PCM", fetched,
                stalls ? (String(", the line stalled ") + stalls + "x").c_str() : "");
  return left == 0;
}

// Speak `text`: the backend returns a 16 kHz WAV, played as it arrives.
void speak(const String& text) {
  if (text.length() == 0) return;
  Serial.printf("🔊 %s\n", text.c_str());
  if (WiFi.status() != WL_CONNECTED) return;
  // Sized to the text: a long Arabic answer (2 bytes a letter) overflowed a
  // fixed 768-byte document, which dropped the text and the robot said nothing.
  DynamicJsonDocument doc(text.length() + 160);
  doc["text"] = text; doc["format"] = "wav";
  if (fastVoice()) doc["codec"] = "ulaw";         // half the bytes to download
  String body; serializeJson(doc, body);

  apiBegin("/speak/", 30000);                    // server: voice + conversion
  api.addHeader("Content-Type", "application/json");
  int code = api.POST(body);
  noteServer(code);
  if (code != 200) {
    // -1: no connection to the server (Wi-Fi too weak or the server down);
    // 204: the server has no TTS right now.
    Serial.printf("[AMP] /speak/ → %d, nothing to play\n", code);
    apiEnd(code > 0 && api.getSize() == 0);
    return;
  }
  // The connection stays open (keep-alive), so the end of the audio is known
  // only from Content-Length — not from the server closing the socket.
  bool clean = playWavStream(api.getStreamPtr(), api.getSize(), NULL);
  apiEnd(clean);
  flushMic(AFTER_SPEECH_MS);
}

// Play a 16 kHz mono 16-bit WAV stored on the SD card (offline prompts).
void playSdWav(const char* path) {
  if (!sdReady || !SD.exists(path)) return;
  File f = SD.open(path, FILE_READ);
  if (!f) return;
  f.seek(12);
  uint8_t ch[8];
  while (f.read(ch, 8) == 8) {                     // walk chunks to "data"
    uint32_t len = ch[4] | (ch[5] << 8) | (ch[6] << 16) | ((uint32_t) ch[7] << 24);
    if (!memcmp(ch, "data", 4)) break;
    f.seek(f.position() + len);
  }
  uint8_t buf[1024];
  int n;
  ampBegin();
  while ((n = f.read(buf, sizeof(buf))) > 0) {
    ampWrite(buf, n);
  }
  ampEnd();
  f.close();
  flushMic(AFTER_SPEECH_MS);
}

// ---------------- Voice turn ----------------
// One contiguous buffer: [multipart head][44-byte WAV header][samples][tail],
// so the upload is a single POST with no copying.
const char* BOUNDARY = "----MoussTecVoice";

// 44-byte mono WAV header: 16-bit PCM, or µ-law (format 7, 8 bits).
void writeWavHeader(uint8_t* h, uint32_t samples, bool ulaw) {
  uint16_t format = ulaw ? 7 : 1, bits = ulaw ? 8 : 16, align = bits / 8, chans = 1;
  uint32_t dataBytes = samples * align, byteRate = SAMPLE_RATE * align, v;
  memcpy(h, "RIFF", 4); v = 36 + dataBytes; memcpy(h + 4, &v, 4);
  memcpy(h + 8, "WAVEfmt ", 8); v = 16; memcpy(h + 16, &v, 4);
  memcpy(h + 20, &format, 2); memcpy(h + 22, &chans, 2);
  v = SAMPLE_RATE; memcpy(h + 24, &v, 4); memcpy(h + 28, &byteRate, 4);
  memcpy(h + 32, &align, 2); memcpy(h + 34, &bits, 2);
  memcpy(h + 36, "data", 4); memcpy(h + 40, &dataBytes, 4);
}

bool pttPressed() { return digitalRead(PTT_BUTTON) == LOW; }

// The µ-law question sent to a server that takes only 16-bit PCM (before
// it offers the fast voice): expanded as it goes out, so RAM holds half.
// Body: [head][PCM WAV header][samples, 2 bytes each][tail].
class UlawAsPcm : public Stream {
  const uint8_t* head_; size_t headLen_;
  uint8_t wav_[44];
  const uint8_t* ulaw_; size_t n_;
  const uint8_t* tail_; size_t tailLen_;
  size_t pos_ = 0;
  int at(size_t i) const {
    if (i < headLen_) return head_[i];
    i -= headLen_;
    if (i < 44) return wav_[i];
    i -= 44;
    if (i < n_ * 2) {
      uint16_t s = (uint16_t) muDecode(ulaw_[i / 2]);
      return (i & 1) ? (s >> 8) : (s & 0xFF);
    }
    i -= n_ * 2;
    return i < tailLen_ ? tail_[i] : -1;
  }
 public:
  UlawAsPcm(const uint8_t* head, size_t headLen, const uint8_t* ulaw, size_t n,
            const uint8_t* tail, size_t tailLen)
      : head_(head), headLen_(headLen), ulaw_(ulaw), n_(n), tail_(tail), tailLen_(tailLen) {
    writeWavHeader(wav_, n, false);
  }
  size_t size() const { return headLen_ + 44 + n_ * 2 + tailLen_; }
  int available() override { return (int) (size() - pos_); }
  int read() override { return pos_ < size() ? at(pos_++) : -1; }
  int peek() override { return pos_ < size() ? at(pos_) : -1; }
  size_t readBytes(char* b, size_t len) {
    size_t k = 0;
    while (k < len && pos_ < size()) b[k++] = (char) at(pos_++);
    return k;
  }
  size_t write(uint8_t) override { return 0; }
  void flush() override {}
};

String urlDecoded(const String& s) {
  char* out = (char*) malloc(s.length() + 1);
  if (!out) return s;
  urlDecode(s.c_str(), out, s.length() + 1);
  String r(out);
  free(out);
  return r;
}

// The silence that ended an utterance (VAD_SILENCE_MS) carries no words;
// only this much of it is sent.
#define KEEP_TAIL_MS 150

// 🐛 [FIX]: a broken mic (an unsoldered pin) sends hiss and drop-outs non-stop,
// and every clip cost the server a Gemini call for nothing — the same quota
// the rest of the ERP uses. After NOTHING_HEARD_MAX clips in a row it couldn't
// make out, listening pauses (the button still works). A clip with a dead
// frame in it (level 0: the mic cut out; a real one never reads 0, its own
// hiss is ~6) isn't sent at all.
#define NOTHING_HEARD_MAX 3
#define LISTEN_PAUSE_MS   60000
int nothingHeard = 0;                  // clips in a row the server made nothing of
bool listenPause = false;              // VAD off for LISTEN_PAUSE_MS
unsigned long listenPausedAt = 0;

void heardNothing() {
  if (++nothingHeard < NOTHING_HEARD_MAX) return;
  nothingHeard = 0;
  listenPause = true;
  listenPausedAt = millis();
  Serial.printf("[VOICE] %d clips in a row with nothing understood: listening paused %d s "
                "(saves the server's Gemini quota). Fix the mic (type e) or hold the button to talk\n",
                NOTHING_HEARD_MAX, LISTEN_PAUSE_MS / 1000);
}

bool listenPaused() {
  if (listenPause && millis() - listenPausedAt >= LISTEN_PAUSE_MS) {
    listenPause = false;
    Serial.println("[VOICE] listening again");
  }
  return listenPause;
}

// Record an utterance (VAD or while the PTT button is held) and send it.
// `pre` holds `preFrames` frames, oldest first, ending with the one that
// started it.
void listenAndAnswer(const int16_t* pre, int preFrames) {
  bool ptt = pttPressed();
  // Fast voice (server says it can take it): the question goes up as µ-law,
  // half the bytes, and the answer comes back as audio in the same request.
  const bool ulaw = fastVoice();
  // `ptt=1` tells the server the button was held: no need to say the name.
  String head = String("--") + BOUNDARY + "\r\n"
    "Content-Disposition: form-data; name=\"ptt\"\r\n\r\n" + (ptt ? "1" : "0") + "\r\n";
  if (ulaw) {
    head += String("--") + BOUNDARY + "\r\n"
      "Content-Disposition: form-data; name=\"reply_audio\"\r\n\r\nulaw\r\n";
  }
  head += String("--") + BOUNDARY + "\r\n"
    "Content-Disposition: form-data; name=\"audio\"; filename=\"voice.wav\"\r\n"
    "Content-Type: audio/wav\r\n\r\n";
  String tail = String("\r\n--") + BOUNDARY + "--\r\n";
  // Held as µ-law whatever the server takes (one byte a sample: 4 s in
  // 64 KB, half of PCM), in a buffer sized to what malloc has — never so
  // much that TLS_RESERVE isn't left for the link — down to 0.75 s.
  const size_t overhead = head.length() + 44 + tail.length();
  size_t maxSamples = (size_t) SAMPLE_RATE * MAX_RECORD_MS / 1000;
  size_t freeMem = heap_caps_get_free_size(MALLOC_CAP_8BIT), largest = largestBlock();
  size_t room = 0;
  if (largest > overhead + 512 && freeMem > overhead + TLS_RESERVE)
    room = min(largest - overhead - 512, freeMem - overhead - TLS_RESERVE);
  if (room < maxSamples) maxSamples = room;
  uint8_t* buf = NULL;
  while (!buf && maxSamples >= (size_t) SAMPLE_RATE * 3 / 4) {
    buf = (uint8_t*) malloc(overhead + maxSamples);
    if (!buf) maxSamples -= SAMPLE_RATE / 4;                // −0.25 s a try
  }
  if (!buf) { noVoiceMemory(); return; }

  uint8_t* samples = buf + head.length() + 44;
  size_t n = 0;                                  // samples recorded
  auto keep = [&](const int16_t* frame) {
    for (int i = 0; i < FRAME_SAMPLES; i++) samples[n + i] = muEncode(frame[i]);
    n += FRAME_SAMPLES;
  };
  for (int f = 0; f < preFrames && n + FRAME_SAMPLES <= maxSamples; f++) keep(pre + f * FRAME_SAMPLES);
  int silentMs = 0, loudest = 0, quietest = 1 << 30;
  int16_t frame[FRAME_SAMPLES];
  while (n + FRAME_SAMPLES <= maxSamples) {
    int rms = readMicFrame(frame);
    keep(frame);
    if (rms > loudest) loudest = rms;
    if (rms < quietest) quietest = rms;
    if (ptt) { if (!pttPressed()) break; continue; }
    silentMs = (rms < vadStopLevel()) ? silentMs + 32 : 0;
    if (silentMs >= VAD_SILENCE_MS) break;
  }
  const bool cut = n + FRAME_SAMPLES > maxSamples;   // the buffer ended it, not a pause
  int speechMs = (int)(n * 1000 / SAMPLE_RATE) - silentMs - (preFrames - 1) * 32;
  // The button held (or a wire left on GPIO4) with nobody talking: nothing
  // to send — the server would only answer «مسمعتكش» again and again.
  if (ptt && loudest < vadStopLevel()) {
    static unsigned long lastSilentPtt = 0;
    if (!lastSilentPtt || millis() - lastSilentPtt > 30000) {
      Serial.println("[VOICE] push-to-talk (GPIO4) held but nobody spoke — a wire left on GPIO4?");
      lastSilentPtt = millis();
    }
    speechMs = 0;
  }
  if (speechMs < MIN_SPEECH_MS) { free(buf); return; }
  if (!ptt && quietest == 0) {
    Serial.printf("[MIC] the mic cut out (level 0–%d): a loose or unsoldered pin — not sent\n", loudest);
    free(buf);
    heardNothing();
    return;
  }
  if (silentMs > KEEP_TAIL_MS) n -= (size_t) (silentMs - KEEP_TAIL_MS) * SAMPLE_RATE / 1000;

  writeWavHeader(buf + head.length(), n, true);    // µ-law: kept on the card like this
  size_t wavLen = 44 + n;
  if (WiFi.status() != WL_CONNECTED || !serverUp || forceOffline) {
    // Speech-to-text lives on the server: keep the clip for when it's back.
    keepForLater(buf + head.length(), wavLen, ptt);
    free(buf);
    return;
  }

  memcpy(buf, head.c_str(), head.length());

  apiBegin("/voice/", 30000);                    // server: speech-to-text + the answer
  api.addHeader("Content-Type", String("multipart/form-data; boundary=") + BOUNDARY);
  const char* keys[] = {"Content-Type", "X-Robot-Transcript", "X-Robot-Reply", "X-Robot-Timing"};
  api.collectHeaders(keys, 4);
  unsigned long tSend = millis();
  int code;
  size_t sendLen;
  if (ulaw) {                                    // fast voice: up as it is
    memcpy(samples + n, tail.c_str(), tail.length());
    sendLen = head.length() + wavLen + tail.length();
    BufStream bs(buf, sendLen);
    code = api.sendRequest("POST", &bs, sendLen);
  } else {                                       // older server: as 16-bit PCM
    UlawAsPcm pcm(buf, head.length(), samples, n, (const uint8_t*) tail.c_str(), tail.length());
    sendLen = pcm.size();
    code = api.sendRequest("POST", &pcm, sendLen);
  }
  unsigned long tAnswer = millis();
  noteServer(code);
  if (code <= 0) {
    // The net died on the way: nothing is lost, it waits on the card.
    apiEnd(false);
    keepForLater(buf + head.length(), wavLen, ptt);
    free(buf);
    return;
  }
  free(buf);                                     // the reply needs the RAM
  // 🐛 [FIX]: a mic sending hiss looked exactly like one sending speech
  // («sent 1792 ms» → «heard nothing»): now the level is shown, a recording
  // the buffer ended says so, and one with not a single quiet frame in it
  // (noise from a loose wire, not a voice: words have gaps) is pointed out.
  Serial.printf("[VOICE] sent %d ms of speech (%u KB, level %d–%d%s) → %d\n", speechMs,
                (unsigned) ((sendLen + 512) / 1024), quietest, loudest,
                cut ? ", cut: no room for more" : "", code);
  if (!ptt && quietest > vadStartLevel())
    Serial.println("[MIC] it never went quiet: noise on the mic wires, not a voice? "
                   "Type e to hear what the mic sends");

  if (code == 200 && api.header("Content-Type").startsWith("audio/")) {
    // The fast voice: the answer itself, already spoken.
    nothingHeard = 0;
    String said = urlDecoded(api.header("X-Robot-Transcript"));
    String timing = api.header("X-Robot-Timing");
    Serial.printf("[VOICE] \"%s\"\n", said.c_str());
    Serial.printf("🔊 %s\n", urlDecoded(api.header("X-Robot-Reply")).c_str());
    unsigned long firstSound = 0;
    bool clean = playWavStream(api.getStreamPtr(), api.getSize(), &firstSound);
    apiEnd(clean);
    // Where the wait went: the server's own time (hear/think/voice) vs the
    // internet (upload + the first bytes back) — so a slow answer can be
    // blamed on the right one.
    long serverMs = timingTotalMs(timing.c_str());
    long waitMs = (long) (tAnswer - tSend);
    Serial.printf("[VOICE] spoke %.1f s after you stopped: server %.1f s (%s), internet %.1f s\n",
                  ((firstSound ? firstSound : millis()) - tSend + VAD_SILENCE_MS) / 1000.0f,
                  serverMs / 1000.0f, timing.c_str(), max(0L, waitMs - serverMs) / 1000.0f);
    flushMic(AFTER_SPEECH_MS);
    return;
  }

  String resp = api.getString();
  apiEnd(true);
  if (code != 200) return;
  // Only the fields used here: the reply also carries the answer's data (a
  // stock-take report can be long), which overflowed the document, and a
  // failed parse meant no answer at all.
  StaticJsonDocument<96> want;
  want["addressed"] = true; want["reason"] = true; want["transcript"] = true; want["reply"] = true;
  DynamicJsonDocument r(resp.length() + 512);
  DeserializationError jerr = deserializeJson(r, resp, DeserializationOption::Filter(want));
  if (jerr) { Serial.printf("[VOICE] bad reply: %s\n", jerr.c_str()); return; }
  if (!(r["addressed"] | true)) {                // not talking to the robot
    const char* why = r["reason"] | "";
    if (!strcmp(why, "no_transcript")) {
      Serial.println("[VOICE] the server heard nothing it could transcribe");
      if (!ptt) heardNothing();
    } else {
      nothingHeard = 0;
      Serial.println("[VOICE] not addressed to me: start with «يا موس»");
    }
    return;
  }
  nothingHeard = 0;
  Serial.printf("[VOICE] \"%s\"\n", (const char*)(r["transcript"] | ""));
  speak(String((const char*)(r["reply"] | "")));
}

// Listening starts at 4x the room's own level (learned while nobody talks),
// kept between VAD_MIN_START and VAD_START_RMS: a fixed 900 never triggered
// on a mic that reads speech at 500, and fired constantly in a loud shop.
float micNoise = 150;
int vadStartLevel() { return constrain((int) (micNoise * 4), VAD_MIN_START, VAD_START_RMS); }
int vadStopLevel()  { return vadStartLevel() * 55 / 100; }

// Called every loop: start listening when speech (or the button) begins.
void voiceLoop() {
#if !HAS_MIC
  return;
#endif
  // The quiet start of a word ("يا …") is in the frames just before the one
  // loud enough to start listening: the last few are kept and sent too.
  static int16_t pre[PRE_ROLL_FRAMES + 1][FRAME_SAMPLES];
  static int filled = 0;
  if (micPreStale) { filled = 0; micPreStale = false; }
  if (filled == PRE_ROLL_FRAMES + 1) {             // drop the oldest
    memmove(pre[0], pre[1], PRE_ROLL_FRAMES * sizeof(pre[0]));
    filled--;
  }
  int rms = readMicFrame(pre[filled++]);
  // A loose or unsoldered data wire reads random bits: louder than any voice
  // could be (≈110 dB at the mic). It isn't speech — never recorded or sent
  // (it kept the robot "listening" non-stop) — and is reported now and then.
  if (rms > MIC_JUNK_RMS) {
    static unsigned long lastJunk = 0;
    if (!lastJunk || millis() - lastJunk > 30000) {
      Serial.println("[MIC] the mic reads noise, not sound: a loose wire? (the pins must be soldered)");
      lastJunk = millis();
    }
    micPreStale = true;
    return;
  }
  const bool paused = listenPaused();
  if (pttPressed() || (rms > vadStartLevel() && !paused)) {
    listenAndAnswer(pre[0], filled);
    micPreStale = true;
    return;
  }
  // 🐛 [FIX]: not while paused — people talking through the 60 s pause were
  // learned as the room's noise, and «يا موس» at a normal voice no longer
  // crossed the start level once listening came back.
  if (!paused || rms < vadStartLevel()) micNoise = 0.97f * micNoise + 0.03f * rms;
}

// ---------------- The robot's key ----------------
// 🐛 [FIX]: التوكن كان محروق في الفيرموير بس. «تدوير توكن الجهاز» من الصفحة كان بيقفل البوردة
// (من غير موتورات) لحد ما حد يفتح الروبوت ويبرمجها تاني. دلوقتي السيرفر بيبعت الجديد في رد
// الـ heartbeat، والبوردة بتحفظه في الفلاش وتشتغل بيه — حتى بعد ما تتطفي وتشتغل.
// The kept key goes with the ROBOT_TOKEN it replaced: re-flashing the same sketch (a firmware
// update) keeps it; flashing a DIFFERENT ROBOT_TOKEN (typed in by hand) wins and it's forgotten.
void loadToken() {
  robotToken = cfgToken;               // the key flashed (kept in flash by loadConfig)
  Preferences prefs;
  prefs.begin("bridge", false);
  String kept = prefs.getString("tok", ""), from = prefs.getString("tokfrom", "");
  if (kept.length() && from == cfgToken && tokenLooksValid(kept.c_str())) {
    robotToken = kept;
    Serial.println("[KEY] using the key the server handed over (kept in flash)");
  } else if (kept.length()) {
    prefs.remove("tok");
    prefs.remove("tokfrom");
    Serial.println("[KEY] flashed with another key: the one kept in flash is forgotten");
  }
  prefs.end();
}

void takeNewToken(const char* t) {
  if (!t || !tokenLooksValid(t) || robotToken == t) return;
  Preferences prefs;
  prefs.begin("bridge", false);
  bool ok = prefs.putString("tok", t) > 0 && prefs.putString("tokfrom", cfgToken) > 0;
  prefs.end();
  robotToken = t;      // used from the next request on, even if the flash write failed
  Serial.printf("[KEY] the robot's key was changed on its page: switched to the new one%s\n",
                ok ? " (kept in flash)" : " — NOT saved in flash, it's lost at the next restart");
}

// ---------------- Updating itself (OTA) ----------------
// A new firmware from the server (robot/firmware_ota.py) is written to the board's other app slot
// and started on trial: it stays once the server answers it. If it can't reach the server for
// 5 minutes of Wi-Fi, or restarts 3 times first, the board goes back to the firmware before by
// itself; a build that failed 3 times is never taken again (the next one the server ships is).
bool otaTrial = false;
unsigned long otaNextTry = 0, otaWifiMs = 0, otaLastCheck = 0;

void otaForget(Preferences& prefs) { prefs.remove("trial"); prefs.remove("boots"); }

void otaRollBack(const char* why) {
  Preferences prefs;
  prefs.begin("ota", false);
  uint8_t fails = prefs.getString("bad", "") == FW_BUILD ? prefs.getUChar("badn", 0) : 0;
  prefs.putString("bad", FW_BUILD);
  prefs.putUChar("badn", fails + 1);
  otaForget(prefs);
  prefs.end();
  otaTrial = false;
  Serial.printf("[OTA] firmware %s failed (%s): going back to the one before\n", FW_BUILD, why);
  if (Update.canRollBack() && Update.rollBack()) { delay(300); ESP.restart(); }
  Serial.println("[OTA] no firmware before it on this board: staying on this one");
}

// At boot: a firmware just installed counts its tries.
void otaBoot() {
  Preferences prefs;
  prefs.begin("ota", false);
  String trial = prefs.getString("trial", "");
  if (trial.length() && trial == FW_BUILD) {
    uint8_t boots = prefs.getUChar("boots", 0) + 1;
    prefs.putUChar("boots", boots);
    prefs.end();
    otaTrial = true;
    if (boots > 3) { otaRollBack("it restarted 3 times"); return; }
    Serial.printf("[OTA] new firmware %s on trial: it stays once the server answers\n", FW_BUILD);
    return;
  }
  if (trial.length()) otaForget(prefs);   // flashed by hand meanwhile
  prefs.end();
}

// The server answered: the new firmware is good.
void otaConfirm() {
  if (!otaTrial) return;
  otaTrial = false;
  Preferences prefs;
  prefs.begin("ota", false);
  otaForget(prefs);
  if (prefs.getString("bad", "") == FW_BUILD) { prefs.remove("bad"); prefs.remove("badn"); }
  prefs.end();
  Serial.printf("[OTA] firmware %s confirmed\n", FW_BUILD);
}

// From the loop: on trial, 5 minutes of Wi-Fi without the server = back to the one before.
// (Time without Wi-Fi doesn't count: a router that's off isn't the firmware's fault.)
void otaWatch() {
  if (!otaTrial) return;
  unsigned long now = millis();
  if (otaLastCheck && WiFi.status() == WL_CONNECTED) otaWifiMs += now - otaLastCheck;
  otaLastCheck = now;
  if (otaWifiMs > 5UL * 60 * 1000) otaRollBack("no answer from the server in 5 minutes");
}

bool otaWanted(const String& build) {
  if (!AUTO_UPDATE || !configSaved() || otaTrial || !build.length() || build == FW_BUILD) return false;
  if (otaNextTry && (long) (millis() - otaNextTry) < 0) return false;
  Preferences prefs;
  prefs.begin("ota", true);
  bool bad = prefs.getString("bad", "") == build;
  uint8_t badn = prefs.getUChar("badn", 0);
  prefs.end();
  // Failed before: not again for an hour after a restart, and never after 3 failures.
  return !(bad && (badn >= 3 || millis() < 3600000UL));
}

// Download `board`'s firmware from /firmware/<board>/, write it to the other slot, restart on it.
void otaInstall(const char* board, const String& build, size_t size, const String& md5) {
  if (!otaWanted(build)) return;
  otaNextTry = millis() + 3600000UL;      // a failed download: try again in an hour
  Serial.printf("[OTA] new firmware %s (%u KB): downloading...\n", build.c_str(), (unsigned) (size / 1024));
  apiBegin(String("/firmware/") + board + "/", 60000);
  int code = api.GET();
  bool ok = false;
  if (code == 200 && size > 0 && api.getSize() == (int) size) {
    if (!Update.begin(size)) {
      Serial.printf("[OTA] no room for it (%s): flash the board once by hand — the sketch's "
                    "partitions.csv has two app slots\n", Update.errorString());
    } else {
      if (md5.length() == 32) Update.setMD5(md5.c_str());
      ok = Update.writeStream(*api.getStreamPtr()) == size && Update.end();
      if (!ok) { Serial.printf("[OTA] failed: %s\n", Update.errorString()); Update.abort(); }
    }
  } else {
    Serial.printf("[OTA] download didn't start (HTTP %d, %d bytes)\n", code, api.getSize());
  }
  apiEnd(false);
  noteServer(code);
  if (!ok) return;
  Preferences prefs;
  prefs.begin("ota", false);
  prefs.putString("trial", build);
  prefs.putUChar("boots", 0);
  prefs.end();
  Serial.println("[OTA] installed: restarting on it");
  delay(300);
  ESP.restart();
}

// ---------------- Heartbeat / motor bridge / commands ----------------
void sendHeartbeat() {
  StaticJsonDocument<160> doc;
  doc["firmware_version"] = FIRMWARE_VERSION;
  doc["fw_build"] = FW_BUILD;
  String body; serializeJson(doc, body);
  String resp;
  int code = httpPostJson("/heartbeat/", body, resp);
  Serial.printf("[HB] /heartbeat/ → %d%s\n", code, code == 200 ? " (online)" :
                code == 401 ? " — wrong ROBOT_TOKEN or API_BASE workshop" : "");
  if (code != 200) return;
  otaConfirm();                        // a firmware on trial reached the server: it stays
  // The fast voice is used only once the server says it can take it, so a
  // board flashed before the server is updated keeps talking the old way.
  StaticJsonDocument<192> want;
  want["voice"]["ulaw"] = true;
  want["new_token"] = true;            // «تدوير توكن الجهاز»: the new key (robot/tokenmove.py)
  want["firmware"] = true;             // 📦 a newer firmware (robot/firmware_ota.py)
  StaticJsonDocument<512> r;
  if (deserializeJson(r, resp, DeserializationOption::Filter(want))) return;
  takeNewToken(r["new_token"].as<const char*>());
  JsonObject fw = r["firmware"];
  if (!fw.isNull())
    otaInstall("bridge", String((const char*) (fw["build"] | "")), (size_t) (fw["size"] | 0UL),
               String((const char*) (fw["md5"] | "")));
  bool ulaw = r["voice"]["ulaw"] | false;
  if (ulaw == serverUlaw) return;
  serverUlaw = ulaw;
  Preferences prefs;
  prefs.begin("bridge", false);
  prefs.putBool("ulaw", ulaw);
  prefs.end();
  Serial.printf("[HB] fast voice %s\n", ulaw ? "ON (half-size audio, answer in one request)" : "off: the server is older");
}

void pollAndForwardMotorCommands() {
  String resp;
  if (httpGet("/motor/pending/", resp) != 200) return;
  StaticJsonDocument<2048> doc;
  if (deserializeJson(doc, resp)) return;
  for (JsonObject c : doc["commands"].as<JsonArray>()) {
    const char* frame = c["frame"];      // e.g. "<head:left:800>"
    if (frame && motorFrameOk(frame)) { megaSend(frame); Serial.printf("→Mega %s\n", frame); }
    else if (frame) Serial.printf("[MOTOR] bad frame skipped: %.60s\n", frame);
  }
}

// Dashboard / owner / enrollment commands for this board: speak them, ack.
void pollCommands() {
  String resp;
  if (httpGet("/commands/pending/", resp) != 200) return;
  StaticJsonDocument<128> want;
  want["commands"][0]["command_id"] = true;
  want["commands"][0]["kind"] = true;
  want["commands"][0]["payload"]["text"] = true;
  DynamicJsonDocument doc(resp.length() + 512);  // several long texts can queue up
  if (deserializeJson(doc, resp, DeserializationOption::Filter(want))) return;
  for (JsonObject c : doc["commands"].as<JsonArray>()) {
    long id = c["command_id"] | 0;
    String kind = c["kind"] | "";
    bool ok = true;
    if (kind == "say" || kind == "page") {
      speak(String((const char*)(c["payload"]["text"] | "")));
    } else if (kind == "stream_start" || kind == "stream_stop") {
      // Camera cadence is driven by the server's /camera/frame/ reply.
    } else {
      ok = false;                         // not ours / unknown
    }
    StaticJsonDocument<96> ack; ack["command_id"] = id; ack["ok"] = ok ? 1 : 0;
    String ackBody; serializeJson(ack, ackBody);
    String r; httpPostJson("/commands/ack/", ackBody, r);
  }
}

// ---------------- Telemetry ----------------
int batteryPercent() {
#if !HAS_BATTERY_SENSE
  return -1;
#endif
  float v = analogReadMilliVolts(BATTERY_ADC) / 1000.0 * BATTERY_DIVIDER;
  if (v < 3.0) return -1;                         // no divider fitted
  int p = (int)((v - BATTERY_EMPTY_V) / (BATTERY_FULL_V - BATTERY_EMPTY_V) * 100);
  return constrain(p, 0, 100);
}

void sendTelemetry() {
  StaticJsonDocument<384> doc;
  int b = batteryPercent();
  if (b >= 0) doc["battery_percent"] = b;
  doc["cpu_temp"] = temperatureRead();
  doc["wifi_rssi"] = WiFi.RSSI();
  if (sdReady) doc["free_disk_mb"] = (int)((SD.totalBytes() - SD.usedBytes()) / (1024 * 1024));
  if (estopState >= 0) doc["estop"] = estopState == 1;
  int lim = lastLimit;
  if (lim >= 0) { doc["limit"] = LIMIT_NAMES[lim]; lastLimit = -1; }
  JsonObject cur = doc.createNestedObject("motor_current");
  for (int i = 0; i < 4; i++) {
    float amps = maxCurrent[i];           // plain copy: JSON can't take volatile
    if (amps > 0.05f) cur[MOTOR_NAMES[i]] = amps;
    maxCurrent[i] = 0;
  }
  String body; serializeJson(doc, body);
  String resp; httpPostJson("/telemetry/", body, resp);
}

// ---------------------------------------------------------------------------
// Internet outage: keep working on the SD card, catch up when it's back
// ---------------------------------------------------------------------------
// A 4G router keeps Wi-Fi up when its internet drops, so "Wi-Fi connected"
// isn't "online": the first request that can't reach the server switches the
// robot to offline mode (noteServer). Then:
//   * it polls nothing (a dead request blocks the loop, and the mic, for
//     seconds) and netProbeTask, on its own core, checks every 10 s whether
//     the server answers again — the robot itself never waits on it;
//   * it keeps listening: every utterance is saved on the card as
//     /q/<number>-<unix time>-<ptt>.wav, and a clip in the robot's own voice
//     says so — at most every 2 minutes (only the server can tell who it was
//     spoken to, so nearby chatter mustn't get that answer each time);
//   * when the server is back, the clips go to /voice/offline/ oldest first,
//     one at a time so it keeps listening in between, each deleted only once
//     the server has it (resending is safe: client_uid); then one alert tells
//     the owner what happened, and the robot says the net is back.
// The spoken clips are fetched from /speak/ while online, so they're in the
// same Egyptian voice (/voice/*.wav on the card).

#define QUEUE_MAX_CLIPS   300      // ~6 MB per 50 clips of 4 s
#define OFFLINE_NOTICE_MS 120000

const char* VOICE_SAVED = "النت فاصل دلوقتي، بس أنا سامعك وسجّلت كلامك، وهبعته أول ما النت يرجع.";
const char* VOICE_FULL  = "النت فاصل، ومساحة التسجيل عندي خلصت. اسأل حد من الموظفين لو سمحت.";
unsigned long lastOfflineNotice = 0, syncPauseUntil = 0;
bool voicePackChecked = false;

void parseApiHost() {
  String rest = cfgApi;
  apiPort = rest.startsWith("https://") ? 443 : 80;
  int s = rest.indexOf("://");
  if (s >= 0) rest = rest.substring(s + 3);
  int slash = rest.indexOf('/');
  if (slash >= 0) rest = rest.substring(0, slash);
  int colon = rest.indexOf(':');
  if (colon >= 0) { apiPort = rest.substring(colon + 1).toInt(); rest = rest.substring(0, colon); }
  apiHost = rest;
}

// Core-0 task: while offline, a plain TCP connect to the server every 10 s
// (3 s limit). Its own socket, so the loop keeps listening meanwhile.
void netProbeTask(void*) {
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(10000));
    if (serverUp || probeOk || forceOffline || WiFi.status() != WL_CONNECTED) continue;
    WiFiClient c;
    if (c.connect(apiHost.c_str(), apiPort, 3000)) probeOk = true;
    c.stop();
  }
}

int countQueuedClips() {
  File dir = SD.open("/q");
  if (!dir) return 0;
  int n = 0;
  for (File f = dir.openNextFile(); f; f = dir.openNextFile()) { if (!f.isDirectory()) n++; f.close(); }
  dir.close();
  return n;
}

// Save an utterance (WAV header + PCM, contiguous at `wav`) in the queue.
bool saveOfflineClip(const uint8_t* wav, size_t len, bool ptt) {
  if (!sdReady || queuedClips >= QUEUE_MAX_CLIPS) return false;
  if (!SD.exists("/q")) SD.mkdir("/q");
  Preferences prefs;
  prefs.begin("bridge", false);
  uint32_t seq = prefs.getUInt("qseq", 0) + 1;     // never reused, across restarts
  prefs.putUInt("qseq", seq);
  prefs.end();
  char path[48];
  snprintf(path, sizeof(path), "/q/%lu-%lu-%d.wav",
           (unsigned long) seq, (unsigned long) wallClock(), ptt ? 1 : 0);
  File f = SD.open(path, FILE_WRITE);
  if (!f) return false;
  bool ok = f.write(wav, len) == len;
  f.close();
  if (!ok) { SD.remove(path); return false; }     // card full or pulled out
  queuedClips++;
  outageClips++;
  return true;
}

// Tell the person their words were kept (or couldn't be), in the robot's
// voice from the card; two beeps when the card has no clips yet.
void offlineNotice(bool saved, bool ptt) {
  unsigned long now = millis();
  if (!ptt && lastOfflineNotice && now - lastOfflineNotice < OFFLINE_NOTICE_MS) return;
  lastOfflineNotice = now;
  const char* clip = saved ? "/voice/saved.wav" : "/voice/full.wav";
  if (sdReady && SD.exists(clip)) { playSdWav(clip); return; }
  if (sdReady && SD.exists("/offline.wav")) { playSdWav("/offline.wav"); return; }
  ampTone(880, 120); delay(60); ampTone(saved ? 1320 : 440, 160);
  flushMic(AFTER_SPEECH_MS);
}

void keepForLater(const uint8_t* wav, size_t len, bool ptt) {
  bool saved = saveOfflineClip(wav, len, ptt);
  Serial.printf("[VOICE] offline: %s (%d waiting)\n",
                saved ? "saved to the SD card" : (sdReady ? "card full, not saved" : "no SD card, not saved"),
                queuedClips);
  offlineNotice(saved, ptt);
}

// Download one spoken clip from /speak/ to the card (for offline use).
bool fetchVoiceClip(const char* path, const char* text) {
  DynamicJsonDocument doc(strlen(text) + 128);
  doc["text"] = text; doc["format"] = "wav";
  String body; serializeJson(doc, body);
  apiBegin("/speak/", 30000);
  api.addHeader("Content-Type", "application/json");
  int code = api.POST(body);
  noteServer(code);
  bool ok = false;
  if (code == 200) {
    String tmp = String(path) + ".tmp";
    File f = SD.open(tmp, FILE_WRITE);
    if (f) { ok = api.writeToStream(&f) > 0; f.close(); }
    if (ok) { SD.remove(path); SD.rename(tmp, path); } else SD.remove(tmp);
  }
  apiEnd(code == 200 ? ok : (code > 0 && api.getSize() == 0));
  Serial.printf("[SD] voice clip %s %s\n", path, ok ? "saved" : "not saved");
  return ok;
}

void ensureVoicePack(bool refresh) {
  if (!sdReady || !serverUp) return;
  if (!SD.exists("/voice")) SD.mkdir("/voice");
  if (refresh || !SD.exists("/voice/saved.wav")) fetchVoiceClip("/voice/saved.wav", VOICE_SAVED);
  if (refresh || !SD.exists("/voice/full.wav"))  fetchVoiceClip("/voice/full.wav", VOICE_FULL);
}

// The oldest clip waiting (lowest number), "" when none.
String oldestClip() {
  File dir = SD.open("/q");
  if (!dir) return "";
  String best;
  long bestSeq = 0;
  for (File f = dir.openNextFile(); f; f = dir.openNextFile()) {
    String name = f.name();
    f.close();
    long seq = name.toInt();
    if (seq > 0 && (bestSeq == 0 || seq < bestSeq)) { bestSeq = seq; best = name; }
  }
  dir.close();
  return best;
}

// A multipart body streamed from the card: head, the WAV file, tail — a
// 4 s clip never has to fit in RAM.
class ClipStream : public Stream {
  const String& head_; File& file_; const String& tail_;
  size_t hi_ = 0, ti_ = 0;
 public:
  ClipStream(const String& h, File& f, const String& t) : head_(h), file_(f), tail_(t) {}
  int available() override {
    return (int) ((head_.length() - hi_) + file_.available() + (tail_.length() - ti_));
  }
  int read() override {
    if (hi_ < head_.length()) return head_[hi_++];
    if (file_.available()) return file_.read();
    return ti_ < tail_.length() ? tail_[ti_++] : -1;
  }
  int peek() override {
    if (hi_ < head_.length()) return head_[hi_];
    if (file_.available()) return file_.peek();
    return ti_ < tail_.length() ? tail_[ti_] : -1;
  }
  size_t readBytes(char* b, size_t len) {
    size_t n = 0;
    while (n < len && hi_ < head_.length()) b[n++] = head_[hi_++];
    if (n < len && file_.available()) n += file_.read((uint8_t*) b + n, len - n);
    while (n < len && !file_.available() && ti_ < tail_.length()) b[n++] = tail_[ti_++];
    return n;
  }
  size_t write(uint8_t) override { return 0; }
  void flush() override {}
};

String formField(const char* name, const String& value) {
  return String("--") + BOUNDARY + "\r\nContent-Disposition: form-data; name=\"" + name +
         "\"\r\n\r\n" + value + "\r\n";
}

// Send the oldest saved clip. True when it's dealt with (the server has it,
// or rejected it as unusable); false to stop for now (no server, or its
// speech-to-text is down: the clip stays on the card).
bool sendOldestClip() {
  String name = oldestClip();
  if (!name.length()) { queuedClips = 0; return true; }
  int d1 = name.indexOf('-'), d2 = name.indexOf('-', d1 + 1), dot = name.lastIndexOf('.');
  String seq = name.substring(0, d1 > 0 ? d1 : name.length());
  String when = (d1 > 0 && d2 > d1) ? name.substring(d1 + 1, d2) : "0";
  String ptt = (d2 > 0 && dot > d2) ? name.substring(d2 + 1, dot) : "0";
  String path = String("/q/") + name;
  File f = SD.open(path, FILE_READ);
  if (!f) { SD.remove(path); queuedClips = max(0, queuedClips - 1); return true; }
  String mac = WiFi.macAddress();
  mac.replace(":", "");
  String head = formField("client_uid", mac + "-" + seq) + formField("recorded_at", when) +
                formField("ptt", ptt) + "--" + BOUNDARY + "\r\n"
                "Content-Disposition: form-data; name=\"audio\"; filename=\"offline.wav\"\r\n"
                "Content-Type: audio/wav\r\n\r\n";
  String tail = String("\r\n--") + BOUNDARY + "--\r\n";
  size_t total = head.length() + f.size() + tail.length();
  ClipStream body(head, f, tail);
  apiBegin("/voice/offline/", 30000);
  api.addHeader("Content-Type", String("multipart/form-data; boundary=") + BOUNDARY);
  int code = api.sendRequest("POST", &body, total);
  String resp = (code > 0) ? api.getString() : "";
  apiEnd(code > 0);
  f.close();
  noteServer(code);
  bool done = code == 200 || code == 400 || code == 413;
  if (done) { SD.remove(path); queuedClips = max(0, queuedClips - 1); }
  Serial.printf("[SYNC] %s → %d %s\n", name.c_str(), code, resp.substring(0, 90).c_str());
  return done;
}

// One alert for the owner about the outage, through /sync/push/.
void reportOutage() {
  String mac = WiFi.macAddress();
  mac.replace(":", "");
  StaticJsonDocument<384> doc;
  JsonObject ev = doc.createNestedArray("events").createNestedObject();
  ev["client_uid"] = String("outage-") + mac + "-" + String((unsigned long) (outageFrom ? outageFrom : millis()));
  ev["kind"] = "outage";
  JsonObject p = ev.createNestedObject("payload");
  p["from"] = (unsigned long) outageFrom;
  p["to"] = (unsigned long) (outageTo ? outageTo : wallClock());
  p["clips"] = outageClips;
  String body; serializeJson(doc, body);
  String resp;
  httpPostJson("/sync/push/", body, resp);
}

// Online, from the loop: one clip per call, so the robot keeps listening in
// between; then the outage report and the voice clips for next time.
void catchUp() {
  if (syncPauseUntil && (long) (millis() - syncPauseUntil) < 0) return;
  syncPauseUntil = 0;
  if (sdReady && queuedClips > 0) {
    if (!sendOldestClip() && serverUp) syncPauseUntil = millis() + 60000;  // STT down: later
    return;
  }
  if (outageToReport) {
    outageToReport = false;
    if (outageClips > 0) {
      reportOutage();
      speak("النت رجع، وبعت كل اللي اتقالي وأنا من غير نت.");
    }
    outageClips = 0;
  }
  if (!voicePackChecked) { ensureVoicePack(false); voicePackChecked = true; }
}

// ---------------------------------------------------------------------------

// Why the board last restarted. The ROM banner says only "SW_RESET" for a
// crash, a brownout and a normal restart alike; ESP-IDF keeps the real cause.
const char* lastResetReason() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON:   return "power on";
    case ESP_RST_EXT:       return "reset pin";
    case ESP_RST_SW:        return "software restart";
    case ESP_RST_PANIC:     return "CRASH (panic)";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:       return "WATCHDOG (something hung)";
    case ESP_RST_BROWNOUT:  return "BROWNOUT (5V supply dropped)";
    case ESP_RST_DEEPSLEEP: return "deep sleep wake";
    default:                return "unknown";
  }
}

void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.printf("\n[BOOT] Mouss Tec bridge %s\n", FIRMWARE_VERSION);
  Serial.printf("[BOOT] last reset: %s\n", lastResetReason());
  Serial.printf("[BOOT] firmware build %s%s\n", FW_BUILD, AUTO_UPDATE ? " (updates itself)" : "");
  loadConfig();
  if (!configSaved()) Serial.println("[BOOT] no Wi-Fi/key on this board yet: fill WIFI_SSID, WIFI_PASS, "
                                     "API_BASE and ROBOT_TOKEN in the sketch and flash it once by hand");
  otaBoot();
  loadToken();
  Serial2.begin(115200, SERIAL_8N1, MEGA_RX, MEGA_TX);
  megaLock = xSemaphoreCreateMutex();
  xTaskCreatePinnedToCore(megaTask, "mega", 4096, NULL, 2, NULL, 0);
  Serial.println("[BOOT] mega link task started");

  pinMode(PTT_BUTTON, INPUT_PULLUP);
  analogReadResolution(12);
  {
    Preferences prefs;
    prefs.begin("bridge", true);
    serverUlaw = prefs.getBool("ulaw", false);   // until the first heartbeat says
    prefs.end();
  }
#if HAS_SD
  sdReady = SD.begin(SD_CS);
  if (sdReady) {
    queuedClips = countQueuedClips();
    if (queuedClips) { outageClips = queuedClips; outageToReport = true; }   // from before a restart
    Serial.printf("[SD] ready: %llu MB card, %d clips waiting to be sent\n",
                  SD.cardSize() / (1024ULL * 1024ULL), queuedClips);
  } else {
    Serial.println("[SD] not found: check CS→D5, SCK→D18, MISO→D19, MOSI→D23, VCC, GND "
                   "and a FAT32 card (offline recording is off)");
  }
#else
  Serial.println("[SD] HAS_SD is 0 (offline recording off)");
#endif

#if HAS_MIC
  Serial.println("[BOOT] mic...");
  setupMic();
#endif
  Serial.println("[BOOT] audio out...");
  setupAmp();
#if BOOT_CHIME
  Serial.println("[BOOT] chime");
  ampTone(500, 180);  delay(80);   // low
  ampTone(1500, 180); delay(80);   // mid
  ampTone(4000, 180);              // high (a tweeter plays only this one)
#endif
  connectWifi();
  parseApiHost();
  xTaskCreatePinnedToCore(netProbeTask, "netprobe", 6144, NULL, 1, NULL, 0);
  Serial.printf("[MEM] free %lu, largest block %lu\n",
                (unsigned long) ESP.getFreeHeap(), (unsigned long) largestBlock());
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("[HB] contacting the server...");
    sendHeartbeat();
    lastHeartbeat = millis();
  } else {
    noteServer(-1);
  }
  Serial.println("[ESP32] bridge ready — type t for a test tone, s <text> to speak, q for offline status");
}

// Mic check: both halves of the I2S frame every ~0.2 s for 5 s, as numbers
// and bars. "[MIC] I2S running" only says the channel started; this shows
// sound actually arrives, and in which half. Afterwards the half whose level
// moved most (you talking) becomes the one used. Stuck = nothing drives that
// half; a number in the tens of thousands = a loose SD wire.
void micMeter() {
#if HAS_MIC
  if (!micRx) { Serial.println("[MIC] not running (see the boot log)"); return; }
  Serial.printf("[MIC] 5 s: stay quiet 2 s, then talk. Listening starts above %d.\n",
                vadStartLevel());
  float lo[2] = {1e9, 1e9}, hi[2] = {0, 0};
  bool everStuck[2] = {true, true};
  char bar[2][31];
  for (int i = 0; i < 25; i++) {
    float rms[2]; bool stuck[2];
    if (!micHalves(6, rms, stuck)) { Serial.println("[MIC] no data from I2S"); return; }
    for (int c = 0; c < 2; c++) {
      lo[c] = min(lo[c], rms[c]); hi[c] = max(hi[c], rms[c]);
      if (!stuck[c]) everStuck[c] = false;
      int n = constrain((int) (rms[c] / 500), 0, 30);
      memset(bar[c], '#', n); bar[c][n] = 0;
    }
    Serial.printf("[MIC] L %6.0f %-30s | R %6.0f %s\n", rms[0], bar[0], rms[1], bar[1]);
  }
  bool ok0 = micPlausible(lo[0], everStuck[0]), ok1 = micPlausible(lo[1], everStuck[1]);
  if (ok0 || ok1) {
    micChan = (ok1 && (!ok0 || hi[1] - lo[1] > hi[0] - lo[0])) ? 1 : 0;
    micDcX = micDcY = 0;
    Preferences prefs;
    prefs.begin("bridge", false);
    prefs.putChar("mich", (int8_t) micChan);
    prefs.end();
  }
  Serial.printf("[MIC] using %s half%s\n", micChan ? "RIGHT" : "LEFT",
                (ok0 || ok1) ? "" : " (neither looks like a mic: check the wiring)");
#else
  Serial.println("[MIC] HAS_MIC is 0 in this build");
#endif
}

// Mic echo ("e"): 3 s from the mic played straight back on the speaker, so
// you hear what the server gets: your voice, or hiss and crackle (a loose
// wire or an unsoldered pin). "m" shows numbers; this lets you judge by ear.
// A weak mic is played louder (up to ×8) so it's still heard.
void micEcho() {
#if HAS_MIC
  if (!micRx) { Serial.println("[MIC] not running (see the boot log)"); return; }
  size_t cap = (size_t) SAMPLE_RATE * 3;             // µ-law: one byte a sample
  uint8_t* buf = NULL;
  while (!buf && cap >= (size_t) SAMPLE_RATE) {
    buf = (uint8_t*) malloc(cap);
    if (!buf) cap -= SAMPLE_RATE / 2;
  }
  if (!buf) { noVoiceMemory(); return; }
  Serial.printf("[MIC] echo: talk now for %.1f s, then listen\n", cap / (float) SAMPLE_RATE);
  int16_t frame[FRAME_SAMPLES];
  size_t n = 0;
  int quietest = 1 << 30, loudest = 0, peak = 1;
  while (n + FRAME_SAMPLES <= cap) {
    int rms = readMicFrame(frame);
    quietest = min(quietest, rms);
    loudest = max(loudest, rms);
    for (int i = 0; i < FRAME_SAMPLES; i++) {
      buf[n + i] = muEncode(frame[i]);
      peak = max(peak, abs((int) frame[i]));
    }
    n += FRAME_SAMPLES;
  }
  const float gain = constrain(24000.0f / peak, 1.0f, 8.0f);
  Serial.printf("[MIC] echo: level %d–%d, playing it back%s\n", quietest, loudest,
                gain > 1.05f ? " (louder)" : "");
  int16_t out[256];
  ampBegin();
  for (size_t i = 0; i < n; ) {
    int k = (int) min((size_t) 256, n - i);
    for (int j = 0; j < k; j++)
      out[j] = (int16_t) constrain((int32_t) lrintf(muDecode(buf[i + j]) * gain),
                                   (int32_t) -32768, (int32_t) 32767);
    ampWrite((const uint8_t*) out, k * 2);
    i += k;
  }
  ampEnd();
  free(buf);
  flushMic(AFTER_SPEECH_MS);                         // not its own playback
  if (quietest > VAD_START_RMS)
    Serial.println("[MIC] it never went quiet: noise on the mic wires? "
                   "Check L/R→GND and that the pins touch (solder them)");
#else
  Serial.println("[MIC] HAS_MIC is 0 in this build");
#endif
}

// Bench tests typed in the Serial Monitor (115200, "New Line"):
//   t          → 2 s test tone (no server involved)
//   s <text>   → fetch <text> from /speak/ and play it
//   w          → forget the brownout, retry 13 dBm Wi-Fi (restarts)
//   v <0-100>  → DAC output volume in percent (kept across restarts)
//   m          → 5 s mic level meter: talk and watch the numbers
//   e          → mic echo: 3 s of what the mic hears, played back
//   q          → offline status: server reachable?, clips waiting on the card
//   o          → pretend the net is down (try offline mode), again to undo
//   p          → download the offline voice clips again (after a voice change)
//   f          → fast voice off/on, to compare (until the next restart)
void serialCommands() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  if (line == "t") {
    Serial.println("[TEST] 1 kHz tone, 2 s");
    ampTone(1000, 2000);
  } else if (line.startsWith("s ")) {
    speak(line.substring(2));
  } else if (line == "w") {
    Preferences prefs;
    prefs.begin("bridge", false);
    prefs.putBool("txlow", false);
    prefs.end();
    Serial.println("[TEST] Wi-Fi back to 13 dBm, restarting");
    delay(200);
    ESP.restart();
  } else if (line.startsWith("v ")) {
    int pct = constrain(line.substring(2).toInt(), 0, 100);
    dacVolume = pct / 100.0f;
    Preferences prefs;
    prefs.begin("bridge", false);
    prefs.putUChar("vol2", (uint8_t) pct);
    prefs.end();
    Serial.printf("[TEST] volume %d%%\n", pct);
  } else if (line == "m") {
    micMeter();
  } else if (line == "e") {
    micEcho();
  } else if (line == "q") {
    Serial.printf("[NET] Wi-Fi %s, server %s%s, clock %s\n",
                  WiFi.status() == WL_CONNECTED ? "connected" : "DOWN",
                  serverUp ? "reachable" : "UNREACHABLE", forceOffline ? " (o: test mode)" : "",
                  wallClock() ? "set" : "not set yet");
    Serial.printf("[KEY] %s\n", robotToken == cfgToken ? "the one flashed in ROBOT_TOKEN"
                                                          : "handed over by the server (kept in flash)");
    Serial.printf("[SD] %s, %d clips waiting, voice clips %s\n", sdReady ? "ready" : "NOT FOUND",
                  queuedClips, sdReady && SD.exists("/voice/saved.wav") ? "on the card" : "missing");
  } else if (line == "o") {
    forceOffline = !forceOffline;
    if (!forceOffline) probeOk = true;           // check the server right away
    Serial.printf("[TEST] offline test mode %s\n", forceOffline ? "ON: talk, it's saved to the card" : "OFF");
  } else if (line == "p") {
    ensureVoicePack(true);
  } else if (line == "f") {
    fastVoiceOff = !fastVoiceOff;
    Serial.printf("[TEST] fast voice %s\n", fastVoice() ? "ON" :
                  fastVoiceOff ? "OFF (the old way: full-size audio, two requests)" :
                  "off: the server hasn't said it supports it yet");
  } else if (line.length()) {
    Serial.println("[TEST] type t (tone), s <text> (speak), m (mic), e (mic echo), v <0-100> (volume), "
                   "w (Wi-Fi power), q (offline status), o (offline test), p (voice clips) "
                   "or f (fast voice on/off)");
  }
}

void loop() {
  serialCommands();
  otaWatch();
  unsigned long now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    // The Mega keep-alive task keeps running; commands simply stop arriving.
    static unsigned long lastRetry = 0;
    if (now - lastRetry > 5000) { WiFi.reconnect(); lastRetry = now; }
    noteServer(-1);
    voiceLoop();                          // still hears people (saved to the card)
    return;
  }
  if (forceOffline) noteServer(-1);
  if (!serverUp) {
    // Offline: no polling. When the probe sees the server, a heartbeat
    // confirms it and the next pass catches up.
    if (probeOk && !forceOffline) { probeOk = false; sendHeartbeat(); lastHeartbeat = now; }
    voiceLoop();
    return;
  }

  if (now - lastHeartbeat > 30000)       { sendHeartbeat();                 lastHeartbeat = now; }
#if HAS_MOTORS
  if (now - lastMotorPoll > 500)         { pollAndForwardMotorCommands();   lastMotorPoll = now; }
#endif
#if !BRAIN_ON_PC                       // the PC takes the commands and does the talking
  if (now - lastCmdPoll   > 1500)        { pollCommands();                  lastCmdPoll   = now; }
#endif
  if (now - lastTelemetry > 15000 || estopChanged) {
    estopChanged = false;                // the e-stop goes up at once, not 15 s later
    sendTelemetry();
    lastTelemetry = now;
  }
#if !BRAIN_ON_PC
  if (now - lastCatchUp   > 1500)        { catchUp();                       lastCatchUp   = now; }
  voiceLoop();
#endif
}
