/*
 * esp32_cam.ino
 * ------------------------------------------------------------------
 * Mouss Tec Robot — ESP32-CAM (AI-Thinker) vision node.
 *
 * Two jobs, both POST a JPEG to the Mouss Tec backend:
 *   1. Part scan  → POST /api/robot/v1/scan/  (multipart 'image', 'purpose')
 *      Backend identifies the part and returns stock + RETAIL price (never
 *      wholesale). For used parts (purpose=scrap) it returns a condition-based
 *      suggested RETAIL price.
 *   2. Face scan  → POST /api/robot/v1/face/  (embedding or image)
 *      Backend matches the face to an authorized employee, clocks attendance,
 *      and authorizes privileged actions (sales).
 *
 * Real face embeddings are best produced by a model; on the plain ESP32-CAM
 * that's heavy, so the common pattern is: send the JPEG to the backend and let
 * a server-side model extract the embedding. This sketch sends the image and
 * lets the backend do recognition (the /face/ endpoint accepts an image).
 *
 * Everything the camera must do arrives in the reply to its own live-frame
 * push (/camera/frame/) — it polls nothing else:
 *   * `commands`: snapshot / scan requests (from the dashboard or by voice,
 *     "امسح القطعة دي"), answered with the command_id so the robot can speak
 *     the result;
 *   * `enroll`: during a staff face-enrollment round, who is being called —
 *     the cam then sends captures to /enroll/capture/ until they're enrolled.
 * Motion (frame difference or the PIR on GPIO13) triggers a face check only;
 * part scans happen on request, not on every movement.
 * ------------------------------------------------------------------
 */

#include "esp_camera.h"
#include "img_converters.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include "SD_MMC.h"
#include <time.h>
#include <Preferences.h>
#include <esp_system.h>
#include <Update.h>
// CI writes the code's fingerprint here (scripts/build_robot_firmware.py); a build from the
// Arduino IDE is "dev". The server offers a camera whose build differs the one it ships.
#if __has_include("build_id.h")
#include "build_id.h"
#endif
#ifndef FW_BUILD
#define FW_BUILD "dev"
#endif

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

// ONE connection to the backend, kept open and reused by every request.
// A fresh TLS handshake per frame cost 1-2 s on this chip (more over a 4G
// router) and was most of why the live view crawled; reusing the connection
// leaves only the upload itself. The certificate isn't pinned — the device
// token is what authenticates the robot.
WiFiClientSecure apiTls;
HTTPClient api;

bool beginApi(const String& url) {
  api.setReuse(true);
  api.setConnectTimeout(8000);
  apiTls.setHandshakeTimeout(15);   // the core's default is 120 s
  if (url.startsWith("https://")) { apiTls.setInsecure(); return api.begin(apiTls, url); }
  return api.begin(url);
}

// Finish a request; drop the connection when it ended in an unknown state so
// the next request reconnects cleanly.
void endApi(bool clean) {
  api.end();
  if (!clean) apiTls.stop();
}
#include <ArduinoJson.h>

// ---------------- Configuration ----------------
const char* WIFI_SSID   = "YOUR_WIFI";
const char* WIFI_PASS   = "YOUR_PASS";
const char* API_BASE    = "https://YOUR-WORKSHOP.mousstec.com/api/robot/v1";  // the shop's server
const char* ROBOT_TOKEN = "PASTE_DEVICE_TOKEN_FROM_ADMIN";   // the same token as brain.ini's on the PC
// 📶 A second Wi-Fi (a phone hotspot, a 4G router): when the first one is gone for 20 s the camera
// moves to this one by itself, and back on the next drop. Leave "YOUR_WIFI2" for none. A phone
// hotspot needs «Maximize Compatibility» (iPhone) / 2.4 GHz on: the camera can't see 5 GHz.
const char* WIFI_SSID2  = "YOUR_WIFI2";
const char* WIFI_PASS2  = "YOUR_PASS2";
// 📦 Updates itself (robot/firmware_ota.py): after it was flashed ONCE with the settings above, every
// new camera firmware the server ships is downloaded, checked (MD5) and started by itself — and if
// it can't reach the server in 5 minutes (or restarts 3 times), it goes back to the one before.
#define AUTO_UPDATE 1

// PIR / IR presence sensor on GPIO13. Not fitted by default: an unconnected
// input floats and would report "someone's here" at random (endless face
// checks + false after-hours alerts), so it's only read when set to 1.
#define HAS_PRESENCE_SENSOR 0
#define PRESENCE_PIN 13

// microSD card in the camera's OWN slot (no wiring; FAT32). During an
// internet outage it keeps motion photos and uploads them, with the time
// they were taken, when the net is back. No card in the slot = skipped.
#define HAS_SD_CARD 1
#define MAX_KEPT_PHOTOS 2000        // ~25 KB each

// 🔁 The HEAD MOTOR straight from the camera — no Mega, no bridge. Two inputs of a 5 V relay
// board: GPIO13 → IN1 (head LEFT), GPIO15 → IN2 (head RIGHT). The camera takes the head's moves
// from the server (/motor/pending/: the robot page's buttons, head-follow) and pulses the relays
// with the Mega's safety rules: never both, a 150 ms brake before reversing, every move timed
// (max 5 s) on its own task so a slow upload can't stretch it. The end-stop switches go IN the
// +12 V wires (WIRING_PC_AR.md) — they cut the motor even if this board hangs.
//   1 = fitted · 0 = not · -1 = keep what this camera was set to (the builds that come over the
//   air are -1, so a camera flashed once with 1 keeps driving the head after every update).
// With it on, the SD card (GPIO15 is its CMD line) and the PIR (GPIO13) are off.
#define HEAD_RELAYS      -1
#define HEAD_LEFT_PIN    13
#define HEAD_RIGHT_PIN   15
#define RELAY_ACTIVE_LOW  1          // the usual opto boards: LOW = relay on
bool headRelays = false;

// ---- AI-Thinker ESP32-CAM pin map (standard) ----
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

// ---- Settings kept in flash ----
// 📦 The firmware the server ships (built in CI) has the placeholders above, not your Wi-Fi or key.
// So the values typed in above are kept in flash the first time the camera is flashed with them,
// and a camera updated over the air keeps using them. Flashing other values by hand wins.
String cfgSsid, cfgPass, cfgApi, cfgToken, cfgSsid2, cfgPass2;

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
  if (!isPlaceholder(WIFI_SSID2)) {        // a second Wi-Fi typed in: kept the same way
    keepSetting(prefs, "ssid2", WIFI_SSID2);
    keepSetting(prefs, "pass2", WIFI_PASS2);
  }
  cfgSsid2 = prefs.getString("ssid2", WIFI_SSID2);
  cfgPass2 = prefs.getString("pass2", WIFI_PASS2);
  prefs.end();
}

bool hasSecondWifi() { return !isPlaceholder(cfgSsid2.c_str()); }

bool configSaved() { return !isPlaceholder(cfgSsid.c_str()) && !isPlaceholder(cfgToken.c_str()); }
// ---- end settings ----

// ---- The robot's key ----
// 🐛 [FIX]: التوكن كان محروق في الفيرموير بس، و«تدوير توكن الجهاز» من الصفحة كان بيقفل الكاميرا
// لحد ما حد يفتح الروبوت ويبرمجها تاني. دلوقتي رد /camera/frame/ بيجيب الجديد (robot/tokenmove.py)
// والكاميرا بتحفظه في الفلاش وتشتغل بيه. Kept with the ROBOT_TOKEN it replaced: re-flashing the
// same sketch keeps it; flashing a DIFFERENT ROBOT_TOKEN (typed in by hand) wins.
String robotToken = ROBOT_TOKEN;

bool tokenLooksValid(const char* t) {
  size_t n = strlen(t);
  if (n < 20 || n > 128) return false;
  for (size_t i = 0; i < n; i++) {
    char c = t[i];
    if (!(isalnum((unsigned char) c) || c == '_' || c == '-')) return false;
  }
  return true;
}

void loadToken() {
  robotToken = cfgToken;               // the key flashed (kept in flash by loadConfig)
  Preferences prefs;
  prefs.begin("cam", false);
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
  prefs.begin("cam", false);
  bool ok = prefs.putString("tok", t) > 0 && prefs.putString("tokfrom", cfgToken) > 0;
  prefs.end();
  robotToken = t;
  Serial.printf("[KEY] the robot's key was changed on its page: switched to the new one%s\n",
                ok ? " (kept in flash)" : " — NOT saved in flash, it's lost at the next restart");
}

// A weak 5 V browns the board out the moment the radio transmits at full
// power: it restarted over and over and never reached the server (the shop's
// first boot: "Brownout detector was triggered"). After one brownout the
// radio stays at a lower power for good — as the bridge does.
// 🐛 [FIX]: a supply that sags further doesn't even report a brownout — the
// chip just powers on again ("rst:0x1 POWERON_RESET", from the shop's log),
// so the reset reason never said "brownout" and the radio came up at full
// power every time, for ever. Now every boot is counted until the camera has
// run 20 s (bootSurvived): two boots in a row that died before that are a
// weak supply too.
// 🐛 [FIX]: «ريستارتين قبل 20 ثانية» بتحصل كمان وانت بترفع السكتش (ترفع، تدوس RST، تدوسه
// تاني) — والكاميرا كانت بتقلب على الباور الواطي للأبد ومفيش أي طريقة ترجّعها غير إنك تمسح
// الفلاش كله؛ والهوائي الصغير على 8.5 dBm بيقطع مع الراوتر. دلوقتي:
//   * براون أوت حقيقي (rst = BROWNOUT): واطي لحد ما تكتب w في الـ Serial Monitor (زي البريدج).
//   * مجرد ريستارتين بدري: واطي، ولو الكاميرا اشتغلت بعدها 10 دقايق متصلة بالسيرفر من غير مشاكل
//     بترجع تجرّب الباور العادي من أول ريستارت جاي (lowPowerSettled).
bool txLow = false, txLowHard = false;

bool wifiLowPower() {
  Preferences prefs;
  prefs.begin("cam", false);
  bool low = prefs.getBool("txlow", false);
  bool hard = prefs.getBool("txhard", false);      // older firmware: not known → may recover
  uint8_t died = prefs.getUChar("died", 0);        // boots that never reached 20 s
  if (esp_reset_reason() == ESP_RST_BROWNOUT && !hard) {
    low = hard = true;
    prefs.putBool("txlow", true);
    prefs.putBool("txhard", true);
  } else if (!low && died >= 2) {
    low = true;
    prefs.putBool("txlow", true);
    prefs.putBool("txhard", false);
  }
  if (died < 250) prefs.putUChar("died", died + 1);
  prefs.end();
  txLow = low;
  txLowHard = low && hard;
  return low;
}

void clearLowPower() {
  Preferences prefs;
  prefs.begin("cam", false);
  prefs.putBool("txlow", false);
  prefs.putBool("txhard", false);
  prefs.putUChar("died", 0);
  prefs.end();
}

// Low power picked only from two early restarts, and the camera has now been
// live for 10 minutes: the supply is fine — full power again from the next boot.
void lowPowerSettled(bool live) {
  static unsigned long liveSince = 0;
  static bool done = false;
  if (done || !txLow || txLowHard) return;
  if (!live) { liveSince = 0; return; }
  // 🐛 [FIX]: كانت «millis() | 1» — في أي ملّي ثانية زوجي بتطلع ١ في المستقبل، والطرح بيلف لرقم ضخم،
  //    فالباور كان بيرجع للعادي من أول فريم بدل ١٠ دقايق.
  if (!liveSince) liveSince = max(millis(), 1UL);
  if (millis() - liveSince < 600000UL) return;
  clearLowPower();
  done = true;
  Serial.println("[CAM] 10 min stable: Wi-Fi goes back to 13 dBm from the next restart");
}

// The camera has run long enough to call this boot a good one.
void bootSurvived() {
  static bool done = false;
  if (done || millis() < 20000) return;
  done = true;
  Preferences prefs;
  prefs.begin("cam", false);
  prefs.putUChar("died", 0);
  prefs.end();
}

int wifiNet = 0;                     // 0 = WIFI_SSID, 1 = WIFI_SSID2
bool wifiLow = false;
unsigned long wifiLostAt = 0;

void wifiBegin(int net) {
  wifiNet = (net && hasSecondWifi()) ? 1 : 0;
  const String& ssid = wifiNet ? cfgSsid2 : cfgSsid;
  const String& pass = wifiNet ? cfgPass2 : cfgPass;
  WiFi.disconnect();
  WiFi.setTxPower(wifiLow ? WIFI_POWER_8_5dBm : WIFI_POWER_13dBm);
  WiFi.begin(ssid.c_str(), pass.c_str());
}

bool wifiWait(unsigned long ms) {
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < ms) { delay(400); Serial.print("."); }
  return WiFi.status() == WL_CONNECTED;
}

void connectWifi() {
  // Clock (UTC) to date photos taken offline; once set it keeps running.
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  wifiLow = wifiLowPower();
  bool low = wifiLow;
  // Printed before the radio starts: if the log ends here, the board died
  // (brownout) switching the radio on — the 5 V supply, not the Wi-Fi.
  Serial.printf("[CAM] WiFi \"%s\"%s (TX %s)", cfgSsid.c_str(),
                hasSecondWifi() ? (String(" or \"") + cfgSsid2 + "\"").c_str() : "",
                low ? "8.5 dBm: low, a brownout happened before" : "13 dBm");
  WiFi.mode(WIFI_STA);
  // Power save makes the radio doze between beacons, adding up to a few
  // hundred ms to every upload: the live view crawled. The camera is on
  // mains power, so it stays awake.
  WiFi.setSleep(false);
  // 📶 The first Wi-Fi, then the second one (if set) — 15 s each.
  // 🐛 [FIX]: with no router (a power cut it's slower to come back from, or
  // one unplugged at night) the camera restarted every 30 s for ever: no
  // camera, no photos on the card — exactly when they matter. It goes on
  // without Wi-Fi now; the loop keeps reconnecting and keeps watching.
  wifiBegin(0);
  bool ok = wifiWait(hasSecondWifi() ? 15000 : 30000);
  if (!ok && hasSecondWifi()) {
    Serial.printf(" trying \"%s\"", cfgSsid2.c_str());
    wifiBegin(1);
    ok = wifiWait(15000);
  }
  if (!ok) {
    Serial.println(" no WiFi yet (wrong name/password, or the router is off): watching offline, still trying");
    wifiLostAt = millis();
    return;
  }
  // Some cores put the power back to full on connect: set once more.
  WiFi.setTxPower(low ? WIFI_POWER_8_5dBm : WIFI_POWER_13dBm);
  Serial.printf(" connected to \"%s\", IP %s (signal %d dBm)\n", (wifiNet ? cfgSsid2 : cfgSsid).c_str(),
                WiFi.localIP().toString().c_str(), (int) WiFi.RSSI());
}

// From the loop while Wi-Fi is down: reconnect every 5 s, and after 20 s without it move to the
// other network (if there's a second one). Back to the first on the next drop of the second.
void wifiKeepTrying() {
  static unsigned long lastRetry = 0;
  if (!wifiLostAt) wifiLostAt = max(millis(), 1UL);
  if (hasSecondWifi() && millis() - wifiLostAt > 20000) {
    wifiBegin(1 - wifiNet);
    Serial.printf("[CAM] Wi-Fi gone 20 s: trying \"%s\"\n", (wifiNet ? cfgSsid2 : cfgSsid).c_str());
    wifiLostAt = max(millis(), 1UL);
    lastRetry = millis();
    return;
  }
  if (millis() - lastRetry > 5000) { WiFi.reconnect(); lastRetry = millis(); }
}

bool initCamera() {
  camera_config_t c = {};   // zero every field — unset ones must not be garbage
  c.ledc_channel = LEDC_CHANNEL_0; c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM;
  c.pin_d3 = Y5_GPIO_NUM; c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM;
  c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM; c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000; c.pixel_format = PIXFORMAT_JPEG;
  // Live frames are VGA (640x480, ~20 KB): half the upload of SVGA, which a
  // 4G link can push several times a second. Part scans switch to SVGA for
  // the detail a part number needs (captureScan).
  // 🐛 [FIX]: الكاميرا كانت بتبدأ على VGA، والبافرات بتتحجز على مقاس أول دقة. مسح القطعة
  // بيقلب لـ SVGA (أكبر) فالصورة كانت بتطلع مقطوعة أو بايظة («FB-OVF» / «NO-EOI» في اللوج)
  // والسيرفر مش بيعرف القطعة. دلوقتي بتبدأ على أكبر دقة بنستعملها وبعدين تنزل لـ VGA —
  // نفس طريقة مثال CameraWebServer بتاع Espressif.
  c.frame_size = psramFound() ? FRAMESIZE_SVGA : FRAMESIZE_VGA;
  c.jpeg_quality = 14;
  // AI-Thinker has 4 MB PSRAM: two buffers + "latest" so every capture is a
  // fresh frame (a stale frame would enroll/recognize whoever stood there
  // a second ago).
  c.fb_count = psramFound() ? 2 : 1;
  c.fb_location = psramFound() ? CAMERA_FB_IN_PSRAM : CAMERA_FB_IN_DRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;
  if (esp_camera_init(&c) != ESP_OK) return false;
  sensor_t* s = esp_camera_sensor_get();
  if (s && c.frame_size != FRAMESIZE_VGA) {
    s->set_framesize(s, FRAMESIZE_VGA);            // live view; scans go up to SVGA
    camera_fb_t* f = esp_camera_fb_get();          // the first frame is still SVGA
    if (f) esp_camera_fb_return(f);
  }
  return true;
}

void noteServer(int code);
bool cameraOk = false;

// POST a JPEG as multipart/form-data with extra text fields ("k=v&k2=v2").
// Returns the HTTP code; the response body is written to `out`.
int postJpeg(const String& endpoint, camera_fb_t* fb, const String& fields, String& out) {
  return postImage(endpoint, fb->buf, fb->len, fields, out);
}

int postImage(const String& endpoint, const uint8_t* jpg, size_t jpgLen,
              const String& fields, String& out) {
  const String boundary = "----MoussTecCam";
  String head = "";
  int start = 0;
  while (start < (int)fields.length()) {
    int amp = fields.indexOf('&', start);
    if (amp < 0) amp = fields.length();
    String kv = fields.substring(start, amp);
    int eq = kv.indexOf('=');
    if (eq > 0) {
      head += "--" + boundary + "\r\nContent-Disposition: form-data; name=\"" +
              kv.substring(0, eq) + "\"\r\n\r\n" + kv.substring(eq + 1) + "\r\n";
    }
    start = amp + 1;
  }
  head += "--" + boundary + "\r\n"
          "Content-Disposition: form-data; name=\"image\"; filename=\"cam.jpg\"\r\n"
          "Content-Type: image/jpeg\r\n\r\n";
  String tail = "\r\n--" + boundary + "--\r\n";

  size_t total = head.length() + jpgLen + tail.length();
  uint8_t* body = (uint8_t*) (psramFound() ? ps_malloc(total) : malloc(total));
  if (!body) return -2;
  size_t o = 0;
  memcpy(body + o, head.c_str(), head.length()); o += head.length();
  memcpy(body + o, jpg, jpgLen);                 o += jpgLen;
  memcpy(body + o, tail.c_str(), tail.length());

  beginApi(cfgApi + endpoint);
  api.addHeader("X-Robot-Token", robotToken);
  api.addHeader("Content-Type", "multipart/form-data; boundary=" + boundary);
  api.setTimeout(8000);
  BufStream bs(body, total);
  int code = api.sendRequest("POST", &bs, total);
  out = (code > 0) ? api.getString() : "";
  endApi(code > 0);
  free(body);
  noteServer(code);
  return code;
}

// Grab a fresh frame and POST it. Returns the HTTP code.
int captureAndPost(const String& endpoint, const String& fields) {
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return -1;
  String resp;
  int code = postJpeg(endpoint, fb, fields, resp);
  esp_camera_fb_return(fb);
  Serial.printf("[CAM] %s → %d %s\n", endpoint.c_str(), code, resp.substring(0, 120).c_str());
  return code;
}

// ---------------------------------------------------------------------------
// 24/7 live push + motion + head-tracking
// ---------------------------------------------------------------------------
// The camera NEVER sleeps. Every ~1.5s it pushes the current frame to
// /camera/frame/ (dashboard live view). A cheap frame-difference (or the PIR)
// flags motion; the backend decides if it's after-hours and raises an alert.

unsigned long lastFramePush = 0;
unsigned long framePushMs = 4000;   // idle cadence; the backend sets it
// 🐛 [FIX]: the camera shares the shop's 4G line with the robot's voice. It
// pushed at the server's cadence however long each upload took — on a weak
// line that's the whole line, and the robot's answers took 10-30 s (from the
// shop's log). An upload that takes `t` is now followed by 3×t of quiet (at
// most 10 s): the camera never holds more than a quarter of the line.
unsigned long linkRestMs = 0;
bool enrollActive = false;          // a staff face-enrollment round is running
// When the shop is closed (from the server, for offline use): minutes of the
// local day, and the UTC offset the camera's UTC clock needs.
int guardFrom = 20 * 60, guardTo = 8 * 60;
long utcOffset = 0;
bool guardKnown = false;

int hhmm(const char* s) { return atoi(s) * 60 + (strchr(s, ':') ? atoi(strchr(s, ':') + 1) : 0); }

// ---------------- Updating itself (OTA) ----------------
// Same as the bridge: a new firmware from the server (robot/firmware_ota.py) goes into the other
// app slot and starts on trial; it stays once a live frame reaches the server. 5 minutes of Wi-Fi
// without the server, or 3 restarts first ⇒ back to the firmware before, by itself.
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
  Serial.println("[OTA] no firmware before it on this camera: staying on this one");
}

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
  if (trial.length()) otaForget(prefs);
  prefs.end();
}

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
  return !(bad && (badn >= 3 || millis() < 3600000UL));
}

void otaInstall(const String& build, size_t size, const String& md5) {
  if (!otaWanted(build)) return;
  otaNextTry = millis() + 3600000UL;
  Serial.printf("[OTA] new firmware %s (%u KB): downloading...\n", build.c_str(), (unsigned) (size / 1024));
  beginApi(cfgApi + "/firmware/cam/");
  api.addHeader("X-Robot-Token", robotToken);
  api.setTimeout(60000);
  int code = api.GET();
  bool ok = false;
  if (code == 200 && size > 0 && api.getSize() == (int) size) {
    if (!Update.begin(size)) {
      Serial.printf("[OTA] no room for it (%s): flash the camera once by hand — the sketch's "
                    "partitions.csv has two app slots\n", Update.errorString());
    } else {
      if (md5.length() == 32) Update.setMD5(md5.c_str());
      ok = Update.writeStream(*api.getStreamPtr()) == size && Update.end();
      if (!ok) { Serial.printf("[OTA] failed: %s\n", Update.errorString()); Update.abort(); }
    }
  } else {
    Serial.printf("[OTA] download didn't start (HTTP %d, %d bytes)\n", code, api.getSize());
  }
  endApi(false);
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

// Act on what the server put in the /camera/frame/ reply.
void handleFrameReply(const String& resp) {
  DynamicJsonDocument doc(3072);
  if (deserializeJson(doc, resp)) return;

  takeNewToken(doc["new_token"].as<const char*>());   // «تدوير توكن الجهاز» on the robot's page
  JsonObject fw = doc["firmware"];                      // 📦 a newer camera firmware
  if (!fw.isNull())
    otaInstall(String((const char*) (fw["build"] | "")), (size_t) (fw["size"] | 0UL),
               String((const char*) (fw["md5"] | "")));

  long v = doc["push_interval_ms"] | 0;
  if (v >= 100 && v <= 5000) framePushMs = (unsigned long) v;

  enrollActive = !doc["enroll"].isNull() && (doc["enroll"]["active"] | false);

  JsonObject g = doc["guard"];
  if (!g.isNull()) {
    guardFrom = hhmm(g["from"] | "20:00");
    guardTo = hhmm(g["to"] | "08:00");
    utcOffset = g["utc_offset"] | 0;
    guardKnown = true;
  }

  for (JsonObject c : doc["commands"].as<JsonArray>()) {
    long id = c["command_id"] | 0;
    String kind = c["kind"] | "";
    if (kind == "snapshot") {
      String reason = c["payload"]["reason"] | "manual";
      captureAndPost("/snapshot/", "reason=" + reason + "&command_id=" + String(id));
    } else if (kind == "scan") {
      String purpose = c["payload"]["purpose"] | "lookup";
      delay(1200);  // give them a moment to hold the part up after the prompt
      captureScan("purpose=" + purpose + "&command_id=" + String(id));
    }
  }
}

// Part scan at SVGA: the sensor switches size, the first frames after a
// switch are stale or half-exposed, so two are dropped before the capture.
void captureScan(const String& fields) {
  sensor_t* s = esp_camera_sensor_get();
  bool big = psramFound() && s;
  if (big) {
    s->set_framesize(s, FRAMESIZE_SVGA);
    for (int i = 0; i < 2; i++) { camera_fb_t* f = esp_camera_fb_get(); if (f) esp_camera_fb_return(f); }
  }
  captureAndPost("/scan/", fields);
  if (big) {
    s->set_framesize(s, FRAMESIZE_VGA);
    camera_fb_t* f = esp_camera_fb_get();
    if (f) esp_camera_fb_return(f);
  }
}

// Push the current frame to /camera/frame/ with a motion flag. Every 20
// frames the log shows the average round trip and size, so a slow link is
// visible without flooding the monitor.
void pushLiveFrame(bool motion) {
  static unsigned long sumMs = 0, sumBytes = 0;
  static int frames = 0, failed = 0;
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;
  String resp;
  unsigned long t0 = millis();
  size_t len = fb->len;
  int code = postJpeg("/camera/frame/", fb, String("motion=") + (motion ? "1" : "0") + "&fw=" + FW_BUILD, resp);
  esp_camera_fb_return(fb);
  unsigned long took = millis() - t0;
  linkRestMs = took > 400 ? min(took * 3, 10000UL) : 0;   // a quick line: the server's cadence
  sumMs += took; sumBytes += len; frames++;
  if (code != 200) failed++;
  // Each change of answer, at once: whether the server is reached (200),
  // refuses the token (401) or can't be reached (negative) shows on the
  // first frame, not twenty frames later.
  static int lastCode = 0;
  if (code != lastCode) {
    Serial.printf("[CAM] /camera/frame/ → %d%s\n", code,
                  code == 200 ? " (live)" : code == 401 ? " (bad token or domain)" :
                  code < 0 ? " (can't reach the server)" : "");
    lastCode = code;
  }
  if (frames == 20) {
    Serial.printf("[CAM] 20 frames: %lu ms each, %lu KB each, %d failed (last %d)\n",
                  sumMs / 20, sumBytes / 20 / 1024, failed, code);
    sumMs = sumBytes = 0; frames = failed = 0;
  }
  lowPowerSettled(code == 200);
  if (code == 200) otaConfirm();          // a firmware on trial reached the server: it stays
  if (code == 200) handleFrameReply(resp);
}

// Motion: the frame decoded small (1/8: 80x60) and cut into an 8x6 grid; a
// cell whose brightness left the background's by more than MOTION_STEP —
// after taking out what the whole picture moved by (the sensor's exposure) —
// has something new in it, and two such cells are motion. The background
// follows slowly, so a box left on the counter stops being motion.
// 🐛 [FIX]: the old detector averaged every 64th BYTE OF THE JPEG — compressed
// data, not brightness: random numbers. Measured on a still scene it said
// "motion" on 30% of frames, so the camera sent a face check every 4 s day
// and night, flagged motion on live frames, and offline filled the card with
// 2000 photos of an empty shop in about an hour.
#define MOTION_GRID_W 8
#define MOTION_GRID_H 6
#define MOTION_STEP 3            // of ~125: about 8 grey levels of 255
#define MOTION_CELLS 2
#define MOTION_EVERY_MS 250      // decoding costs ~40 ms: not on every pass

bool frameMoved(camera_fb_t* fb) {
  static float bg[MOTION_GRID_W * MOTION_GRID_H];
  static bool haveBg = false;
  static int8_t hiFirst = -1;                    // which byte of a pixel is RRRRRGGG
  static uint8_t* small = NULL;
  static size_t smallSize = 0;
  int w = fb->width / 8, h = fb->height / 8;
  if (w < MOTION_GRID_W || h < MOTION_GRID_H) return false;
  size_t need = (size_t) w * h * 2;
  if (need > smallSize) {
    free(small);
    small = (uint8_t*) (psramFound() ? ps_malloc(need) : malloc(need));
    smallSize = small ? need : 0;
    haveBg = false;                              // another frame size: start over
  }
  if (!small || !jpg2rgb565(fb->buf, fb->len, small, JPG_SCALE_8X)) return false;
  if (hiFirst < 0) {
    // Neighbouring pixels differ little in their high byte (red + top of
    // green) and wildly in the low one: that tells the byte order, whichever
    // this core's decoder writes.
    unsigned long d0 = 0, d1 = 0;
    for (size_t i = 0; i + 3 < need; i += 2) {
      d0 += abs((int) small[i] - (int) small[i + 2]);
      d1 += abs((int) small[i + 1] - (int) small[i + 3]);
    }
    hiFirst = d0 < d1 ? 1 : 0;
  }
  int bw = w / MOTION_GRID_W, bh = h / MOTION_GRID_H;
  unsigned long sum[MOTION_GRID_W * MOTION_GRID_H] = {0};
  for (int y = 0; y < bh * MOTION_GRID_H; y++) {
    const uint8_t* row = small + (size_t) y * w * 2;
    for (int x = 0; x < bw * MOTION_GRID_W; x++) {
      uint8_t hi = hiFirst ? row[x * 2] : row[x * 2 + 1];
      uint8_t lo = hiFirst ? row[x * 2 + 1] : row[x * 2];
      sum[(y / bh) * MOTION_GRID_W + x / bw] += (hi >> 3) + (((hi & 7) << 3) | (lo >> 5)) + (lo & 31);
    }
  }
  const int cells = MOTION_GRID_W * MOTION_GRID_H;
  float now[MOTION_GRID_W * MOTION_GRID_H], meanNow = 0, meanBg = 0;
  for (int i = 0; i < cells; i++) { now[i] = (float) sum[i] / (bw * bh); meanNow += now[i]; meanBg += bg[i]; }
  if (!haveBg) {
    for (int i = 0; i < cells; i++) bg[i] = now[i];
    haveBg = true;
    return false;
  }
  float shift = (meanNow - meanBg) / cells;      // the whole picture brighter or darker
  int moved = 0;
  for (int i = 0; i < cells; i++) {
    if (fabsf(now[i] - bg[i] - shift) > MOTION_STEP) moved++;
    bg[i] += (now[i] - bg[i]) / 4;
  }
  return moved >= MOTION_CELLS;
}

bool detectMotion() {
  static unsigned long last = 0;
  static bool moved = false;
  if (!last || millis() - last >= MOTION_EVERY_MS) {
    last = millis();
    camera_fb_t* fb = esp_camera_fb_get();
    moved = fb ? frameMoved(fb) : false;
    if (fb) esp_camera_fb_return(fb);
  }
#if HAS_PRESENCE_SENSOR
  if (!headRelays && digitalRead(PRESENCE_PIN) == HIGH) return true;
#endif
  return moved;
}

// If a face is detected off-center, tell the backend to turn the head.
// (Face box → offset in [-1,1]; feed it from a face detector if you add one.)
void trackFaceHead(float faceCenterX /* 0..1, 0.5 = centered */) {
  float offset = (faceCenterX - 0.5f) * 2.0f;   // → [-1,1]
  if (fabs(offset) < 0.12f) return;             // already looking at them
  beginApi(cfgApi + "/look/");
  api.addHeader("X-Robot-Token", robotToken);
  api.addHeader("Content-Type", "application/x-www-form-urlencoded");
  int code = api.POST("offset=" + String(offset, 3));
  if (code > 0) api.getString();
  endApi(code > 0);
  noteServer(code);
}

// ---------------------------------------------------------------------------
// Internet outage: keep watching, keep motion photos on the card, catch up
// ---------------------------------------------------------------------------
// The first upload that can't reach the server (Wi-Fi down, or a 4G router
// whose internet dropped) starts offline mode: the camera keeps checking
// for motion and saves a photo every 2 s while something moves, as
// /cam/<number>-<unix time>.jpg. A background task checks every 10 s
// whether the server answers again. Once it does, live frames resume and the
// photos go to /snapshot/ oldest first with the time they were taken (the
// server raises the after-hours alert for night ones), then one alert sums
// the outage up. A photo is deleted only once the server has it.

bool serverUp = true;
volatile bool probeOk = false;
String apiHost;
uint16_t apiPort = 443;
bool sdOk = false;
int keptPhotos = 0;                 // on the card, waiting to be sent
uint32_t photoSeq = 0;
time_t outageFrom = 0, outageTo = 0;
int outagePhotos = 0;
bool outageToReport = false;
unsigned long uploadPauseUntil = 0;

time_t wallClock() { time_t t = time(nullptr); return t > 1600000000 ? t : 0; }

void noteServer(int code) {
  if (code > 0) {
    if (!serverUp) { serverUp = true; outageTo = wallClock(); Serial.println("[NET] server back: sending the kept photos"); }
    return;
  }
  if (!serverUp) return;
  serverUp = false;
  if (!outageToReport) { outageFrom = wallClock(); outagePhotos = 0; }
  outageToReport = true;
  Serial.println("[NET] server unreachable: motion photos go to the SD card");
}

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

// Its own socket on core 0: the loop never waits for a dead connection.
void netProbeTask(void*) {
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(10000));
    if (serverUp || probeOk || WiFi.status() != WL_CONNECTED) continue;
    WiFiClient c;
    if (c.connect(apiHost.c_str(), apiPort, 3000)) probeOk = true;
    c.stop();
  }
}

// A file's own name: older cores give the whole path ("/cam/12-170….jpg"),
// whose number then read as 0 — the photos were never counted nor sent.
String photoName(const char* name) {
  String n = name;
  int slash = n.lastIndexOf('/');
  return slash >= 0 ? n.substring(slash + 1) : n;
}

void setupCard() {
#if HAS_SD_CARD
  if (headRelays) { Serial.println("[SD] off: GPIO15 drives the head relay"); return; }
  // 1-bit mode: GPIO 2/14/15 only. 4-bit would also use GPIO4 — the flash
  // LED — and light it on every write.
#if HAS_PRESENCE_SENSOR
  // GPIO13 is the card's DAT3 line: a card that sees it LOW while it starts
  // goes into SPI mode and never answers SD_MMC — and an idle PIR holds it
  // LOW. Held HIGH while the card starts, then handed back to the sensor.
  pinMode(PRESENCE_PIN, OUTPUT);
  digitalWrite(PRESENCE_PIN, HIGH);
#endif
  sdOk = SD_MMC.begin("/sdcard", true);
#if HAS_PRESENCE_SENSOR
  pinMode(PRESENCE_PIN, INPUT);
#endif
  pinMode(4, OUTPUT);
  digitalWrite(4, LOW);
  if (!sdOk) { Serial.println("[SD] no card in the camera's slot (offline photos off)"); return; }
  if (!SD_MMC.exists("/cam")) SD_MMC.mkdir("/cam");
  File dir = SD_MMC.open("/cam");
  for (File f = dir.openNextFile(); f; f = dir.openNextFile()) {
    uint32_t seq = photoName(f.name()).toInt();
    if (seq) { keptPhotos++; photoSeq = max(photoSeq, seq); }
    f.close();
  }
  dir.close();
  if (keptPhotos) { outagePhotos = keptPhotos; outageToReport = true; }   // from before a restart
  Serial.printf("[SD] card ready: %llu MB, %d photos waiting to be sent\n",
                SD_MMC.cardSize() / (1024ULL * 1024ULL), keptPhotos);
#endif
}

// Shop closed now? Unknown (no clock, never online) counts as closed: that's
// when the photos matter.
bool shopClosed() {
  time_t t = wallClock();
  if (!t || !guardKnown) return true;
  int m = (int) (((long long) t + utcOffset) / 60 % 1440);
  return guardFrom <= guardTo ? (m >= guardFrom && m <= guardTo)
                              : (m >= guardFrom || m <= guardTo);
}

// While offline: a photo every 2 s while something moves when the shop is
// closed; every 30 s in opening hours, when people walking by is normal.
void keepPhoto() {
  static unsigned long last = 0;
  unsigned long gap = shopClosed() ? 2000 : 30000;
  if (!sdOk || keptPhotos >= MAX_KEPT_PHOTOS || (last && millis() - last < gap)) return;
  last = millis();
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) return;
  char path[40];
  snprintf(path, sizeof(path), "/cam/%lu-%lu.jpg", (unsigned long) ++photoSeq, (unsigned long) wallClock());
  File f = SD_MMC.open(path, FILE_WRITE);
  bool ok = f && f.write(fb->buf, fb->len) == fb->len;
  if (f) f.close();
  esp_camera_fb_return(fb);
  if (!ok) { SD_MMC.remove(path); return; }
  keptPhotos++;
  outagePhotos++;
  Serial.printf("[SD] motion photo %s (%d kept)\n", path, keptPhotos);
}

String oldestPhoto() {
  File dir = SD_MMC.open("/cam");
  if (!dir) return "";
  String best;
  uint32_t bestSeq = 0;
  for (File f = dir.openNextFile(); f; f = dir.openNextFile()) {
    String name = photoName(f.name());
    f.close();
    uint32_t seq = name.toInt();
    if (seq && (!bestSeq || seq < bestSeq)) { bestSeq = seq; best = name; }
  }
  dir.close();
  return best;
}

// Upload the oldest kept photo; false to stop for now.
bool sendOldestPhoto() {
  String name = oldestPhoto();
  if (!name.length()) { keptPhotos = 0; return true; }
  String path = String("/cam/") + name;
  int d = name.indexOf('-'), dot = name.lastIndexOf('.');
  String when = (d > 0 && dot > d) ? name.substring(d + 1, dot) : "0";
  File f = SD_MMC.open(path, FILE_READ);
  size_t len = f ? f.size() : 0;
  uint8_t* jpg = len ? (uint8_t*) (psramFound() ? ps_malloc(len) : malloc(len)) : NULL;
  bool read = jpg && f.read(jpg, len) == len;
  if (f) f.close();
  if (!read) {
    free(jpg);
    if (!len) { SD_MMC.remove(path); keptPhotos = max(0, keptPhotos - 1); return true; }
    return false;                                   // no memory right now
  }
  String resp;
  int code = postImage("/snapshot/", jpg, len, "reason=motion&captured_at=" + when, resp);
  free(jpg);
  bool done = code == 200 || code == 201 || code == 400 || code == 413;
  if (done) { SD_MMC.remove(path); keptPhotos = max(0, keptPhotos - 1); }
  Serial.printf("[SYNC] %s → %d (%d left)\n", name.c_str(), code, keptPhotos);
  return done;
}

void reportOutage() {
  String mac = WiFi.macAddress();
  mac.replace(":", "");
  String body = String("{\"events\":[{\"client_uid\":\"camout-") + mac + "-" +
                String((unsigned long) (outageFrom ? outageFrom : millis())) +
                "\",\"kind\":\"outage\",\"payload\":{\"from\":" + String((unsigned long) outageFrom) +
                ",\"to\":" + String((unsigned long) (outageTo ? outageTo : wallClock())) +
                ",\"photos\":" + String(outagePhotos) + "}}]}";
  beginApi(cfgApi + "/sync/push/");
  api.addHeader("X-Robot-Token", robotToken);
  api.addHeader("Content-Type", "application/json");
  int code = api.POST(body);
  if (code > 0) api.getString();
  endApi(code > 0);
  noteServer(code);
}

// Online, from the loop: one photo per call so live frames keep flowing.
void catchUp() {
  if (uploadPauseUntil && (long) (millis() - uploadPauseUntil) < 0) return;
  uploadPauseUntil = 0;
  if (sdOk && keptPhotos > 0) {
    if (!sendOldestPhoto() && serverUp) uploadPauseUntil = millis() + 60000;
    return;
  }
  if (outageToReport) {
    outageToReport = false;
    if (outagePhotos > 0) reportOutage();
    outagePhotos = 0;
  }
}

// ---------------- The head motor (HEAD_RELAYS) ----------------
// Same rules as the Mega's sketch, for one motor on two relays.
const unsigned long HEAD_DEFAULT_MS = 500, HEAD_MAX_MS = 5000, HEAD_BRAKE_MS = 150;
portMUX_TYPE headMux = portMUX_INITIALIZER_UNLOCKED;
int headDir = 0, headPendingDir = 0;              // -1 left, 1 right, 0 still
unsigned long headOffAt = 0, headStoppedAt = 0, headStartAt = 0, headPendingMs = 0;
bool headCoasting = false;                         // headStoppedAt is set

void headRelay(int pin, bool on) { digitalWrite(pin, (on == (bool) RELAY_ACTIVE_LOW) ? LOW : HIGH); }

void headAllOff() {                               // both relays off = both leads on −12 V = braked
  headRelay(HEAD_LEFT_PIN, false);
  headRelay(HEAD_RIGHT_PIN, false);
  if (headDir) { headStoppedAt = millis(); headCoasting = true; }   // it still coasts a moment
  headDir = 0;
}

void headStart(int dir, unsigned long ms) {
  headRelay(dir < 0 ? HEAD_RIGHT_PIN : HEAD_LEFT_PIN, false);   // never both
  headRelay(dir < 0 ? HEAD_LEFT_PIN : HEAD_RIGHT_PIN, true);
  headDir = dir;
  headOffAt = millis() + ms;
}

// dir: -1 left, 1 right, 0 stop. ms 0 = the 500 ms default, capped at 5 s.
void headMove(int dir, unsigned long ms) {
  if (!headRelays) return;
  if (ms == 0) ms = HEAD_DEFAULT_MS;
  if (ms > HEAD_MAX_MS) ms = HEAD_MAX_MS;
  portENTER_CRITICAL(&headMux);
  if (dir == 0) { headPendingDir = 0; headAllOff(); }
  else if (headDir == dir) headOffAt = millis() + ms;            // same way: just longer
  else if (headPendingDir == dir) headPendingMs = ms;            // already waiting to go that way
  else {
    headPendingDir = 0;
    headAllOff();
    unsigned long since = millis() - headStoppedAt;
    unsigned long wait = (headCoasting && since < HEAD_BRAKE_MS) ? HEAD_BRAKE_MS - since : 0;
    if (wait) { headPendingDir = dir; headPendingMs = ms; headStartAt = millis() + wait; }
    else headStart(dir, ms);
  }
  portEXIT_CRITICAL(&headMux);
}

// Starts a move waiting out its brake, ends a move whose time is up.
void headTick() {
  portENTER_CRITICAL(&headMux);
  if (headPendingDir && (long) (millis() - headStartAt) >= 0) {
    int d = headPendingDir;
    headPendingDir = 0;
    headStart(d, headPendingMs);
  }
  if (headDir && (long) (millis() - headOffAt) >= 0) headAllOff();
  portEXIT_CRITICAL(&headMux);
}
// ---- end head rules ----

// Own task, every 5 ms: moves end on time even while the loop waits on an upload.
void headTask(void*) {
  for (;;) { headTick(); vTaskDelay(pdMS_TO_TICKS(5)); }
}

// Set at boot, before anything else: the relays start OFF.
void setupHead() {
  Preferences prefs;
  prefs.begin("cfg", false);
  if (HEAD_RELAYS >= 0 && prefs.getBool("relays", false) != (HEAD_RELAYS == 1)) prefs.putBool("relays", HEAD_RELAYS == 1);
  headRelays = prefs.getBool("relays", false);
  prefs.end();
  if (!headRelays) return;
  headRelay(HEAD_LEFT_PIN, false);                 // the level first, then the pin becomes an output
  headRelay(HEAD_RIGHT_PIN, false);
  pinMode(HEAD_LEFT_PIN, OUTPUT);
  pinMode(HEAD_RIGHT_PIN, OUTPUT);
  headAllOff();
  xTaskCreatePinnedToCore(headTask, "head", 2048, NULL, 2, NULL, 0);
}

// "<head:left:300>" → a move. Other parts of the robot aren't on this board.
void headFrame(const char* f) {
  char part[16], way[12];
  long ms = 0;
  if (!f || sscanf(f, "<%15[^:]:%11[^:]:%ld", part, way, &ms) != 3 || !strchr(f, '>') || strcmp(part, "head")) return;
  int dir = !strcmp(way, "left") ? -1 : !strcmp(way, "right") ? 1 : 0;
  headMove(dir, ms > 0 ? (unsigned long) ms : 0);
  Serial.printf("[HEAD] %s\n", f);
}

// The head's moves from the server, every 300 ms while it's reachable.
void headPoll() {
  static unsigned long last = 0;
  if (!headRelays || millis() - last < 300) return;
  last = millis();
  beginApi(cfgApi + "/motor/pending/");
  api.addHeader("X-Robot-Token", robotToken);
  api.setTimeout(5000);
  int code = api.GET();
  String resp = code > 0 ? api.getString() : "";
  endApi(code > 0);
  noteServer(code);
  if (code != 200) return;
  DynamicJsonDocument doc(2048);
  if (deserializeJson(doc, resp)) return;
  for (JsonObject c : doc["commands"].as<JsonArray>()) headFrame(c["frame"] | "");
}

void setup() {
  setupHead();                        // the relays OFF before anything else
  Serial.begin(115200);
  loadConfig();
  if (!configSaved()) Serial.println("[CAM] no Wi-Fi/key on this camera yet: fill WIFI_SSID, WIFI_PASS, "
                                     "API_BASE and ROBOT_TOKEN in the sketch and flash it once by hand");
  otaBoot();
  loadToken();
#if HAS_PRESENCE_SENSOR
  pinMode(PRESENCE_PIN, INPUT);
#endif
  Serial.println("\n[CAM] Mouss Tec camera");
  if (headRelays) Serial.printf("[HEAD] relays on GPIO%d (left) / GPIO%d (right)\n", HEAD_LEFT_PIN, HEAD_RIGHT_PIN);
  connectWifi();
  cameraOk = initCamera();
  if (!cameraOk) { Serial.println("[CAM] init failed: check the ribbon cable and the 5V supply (trying again every 10 s)"); }
  else           { Serial.printf("[CAM] ready — 24/7 (PSRAM %s)\n", psramFound() ? "yes" : "NO: enable it in Tools"); }
  setupCard();
  parseApiHost();
  xTaskCreatePinnedToCore(netProbeTask, "netprobe", 6144, NULL, 1, NULL, 0);
}

unsigned long lastFaceCheck = 0;
unsigned long lastEnrollShot = 0;

// Bench commands typed in the Serial Monitor (115200, "New Line") — like the bridge's:
//   q → status: Wi-Fi + signal, server, radio power, camera, SD card, photos waiting
//   w → forget the low radio power (after fixing the 5 V supply) and restart
//   s → one part-scan picture to /scan/ now (checks the SVGA capture end to end)
void camSerial() {
  if (!Serial.available()) return;
  String line = Serial.readStringUntil('\n');
  line.trim();
  if (line == "q") {
    Serial.printf("[CAM] Wi-Fi %s (signal %d dBm), server %s, radio %s, camera %s, PSRAM %s\n",
                  WiFi.status() == WL_CONNECTED ? "connected" : "DOWN", (int) WiFi.RSSI(),
                  serverUp ? "reachable" : "UNREACHABLE",
                  !txLow ? "13 dBm" : txLowHard ? "8.5 dBm (a brownout happened: fix the 5V, then w)"
                                                : "8.5 dBm (early restarts; back to 13 dBm after 10 stable min)",
                  cameraOk ? "ok" : "NOT STARTED", psramFound() ? "yes" : "NO");
    Serial.printf("[CAM] SD %s, %d photos waiting, key: %s\n", sdOk ? "ready" : "none", keptPhotos,
                  robotToken == cfgToken ? "the one flashed" : "handed over by the server");
    Serial.printf("[CAM] firmware build %s%s\n", FW_BUILD, AUTO_UPDATE ? " (updates itself)" : "");
    Serial.printf("[CAM] on Wi-Fi \"%s\"%s, head relays %s\n", (wifiNet ? cfgSsid2 : cfgSsid).c_str(),
                  hasSecondWifi() ? " (2 networks)" : "", headRelays ? "ON (GPIO13 left, GPIO15 right)" : "off");
  } else if (line == "w") {
    clearLowPower();
    Serial.println("[CAM] Wi-Fi back to 13 dBm, restarting");
    delay(200);
    ESP.restart();
  } else if (line == "s") {
    if (cameraOk) captureScan("purpose=lookup");
  } else if (line.startsWith("<head:")) {        // test the head with no server: <head:left:300>
    if (headRelays) headFrame(line.c_str());
    else Serial.println("[HEAD] off: set HEAD_RELAYS 1 and flash it");
  } else if (line.length()) {
    Serial.println("[CAM] type q (status), w (full Wi-Fi power again), s (test scan) or <head:left:300>");
  }
}

void loop() {
  bootSurvived();
  camSerial();
  otaWatch();
  // 🐛 [FIX]: a camera that didn't start (a ribbon not seated, the supply
  // dipping at power-on) stayed dead until someone pressed reset. Tried again.
  if (!cameraOk) {
    static unsigned long lastInit = 0;
    if (millis() - lastInit > 10000) {
      lastInit = millis();
      esp_camera_deinit();
      cameraOk = initCamera();
      Serial.println(cameraOk ? "[CAM] camera started" : "[CAM] camera still not answering: ribbon cable / 5V");
    }
    if (!cameraOk) { delay(200); return; }
  }
  // If Wi-Fi dropped, keep trying to reconnect but DON'T stop watching: an
  // unplugged router is exactly when motion photos matter (kept on the card).
  // Reconnect every 5 s: restarting the attempt every 0.5 s never let it finish.
  bool motion = detectMotion();
  if (WiFi.status() != WL_CONNECTED) {
    wifiKeepTrying();
    noteServer(-1);
    if (motion) keepPhoto();
    delay(50);
    return;
  }
  if (!serverUp) {
    // 📶 Wi-Fi up but no internet behind it (a 4G router out of credit): after a minute, the other
    // network — the phone hotspot may have it.
    if (hasSecondWifi()) {
      if (!wifiLostAt) wifiLostAt = max(millis(), 1UL);
      else if (millis() - wifiLostAt > 60000) {
        wifiBegin(1 - wifiNet);
        Serial.printf("[CAM] no server for a minute: trying \"%s\"\n", (wifiNet ? cfgSsid2 : cfgSsid).c_str());
        wifiLostAt = max(millis(), 1UL);
      }
    }
    if (motion) keepPhoto();
    // The probe saw the server answer: a live frame confirms it.
    if (probeOk) { probeOk = false; pushLiveFrame(motion); lastFramePush = millis(); }
    delay(50);
    return;
  }

  wifiLostAt = 0;
  headPoll();                         // the head's moves (HEAD_RELAYS)

  // Live frame push (throttled by the server-driven cadence) — never closes.
  // Its reply also carries snapshot/scan commands and the enrollment state.
  if (millis() - lastFramePush > max(framePushMs, linkRestMs)) {
    pushLiveFrame(motion);
    lastFramePush = millis();
  }

  // Photos kept during an outage, one per pass, between live frames.
  static unsigned long lastCatchUp = 0;
  if (millis() - lastCatchUp > 700) { catchUp(); lastCatchUp = millis(); }

  // Staff face enrollment: keep sending captures of whoever was just called
  // until the server says they're enrolled (it moves on by itself).
  if (enrollActive) {
    if (millis() - lastEnrollShot > 900) {
      captureAndPost("/enroll/capture/", "");
      lastEnrollShot = millis();
    }
    delay(50);
    return;  // no attendance checks while enrolling
  }

  // Someone in front of the robot: passive face check (clock-in on first
  // sighting, authorizes the next few minutes of actions). Throttled.
  if (motion && millis() - lastFaceCheck > max(4000UL, linkRestMs * 2)) {
    captureAndPost("/face/", "purpose=authorize");
    lastFaceCheck = millis();
  }
  delay(50);
}
