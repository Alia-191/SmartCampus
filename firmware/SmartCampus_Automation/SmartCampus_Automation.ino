/*
 * =====================================================================
 *  SmartCampus Automation — ESP32-S3-N16R8 (two rooms: Classroom + Hall)
 * =====================================================================
 *  Pins match SmartCampus_WiFi.ino and the wiring diagram (REV v2.1):
 *
 *   Relay HW-281 (Active-LOW)        |  Sensors
 *   CH1 IN1 GPIO1  -> TEC2 Hall      |  DHT22 #1  GPIO5  (Classroom)
 *   CH2 IN2 GPIO2  -> TEC1 Classroom |  DHT22 #2  GPIO12 (Hall)
 *   CH3 IN3 GPIO42 -> FAN1 Classroom |  RCWL #1   GPIO6
 *   CH4 IN4 GPIO41 -> FAN2 Hall      |  RCWL #2   GPIO14
 *   CH5 IN5 GPIO40 -> LED1 Classroom |  FLAME #1  GPIO4  (ADC1)
 *   CH6 IN6 GPIO39 -> LED2 Hall      |  FLAME #2  GPIO10 (ADC1)
 *   Buzzer 1 GPIO7, Buzzer 2 GPIO21  |  RGB status GPIO48, BOOT GPIO0
 *   Door 1 SG90 GPIO15, Door 2 SG90 GPIO47
 *
 *  ⚠ Do not use GPIO19/20 (USB), GPIO35-37 (PSRAM) or the strapping pins.
 *
 *  How it works:
 *   * MQTT via Mosquitto on the laptop (192.168.137.1:1883):
 *       smartcampus/classroom/<id>/sensor   ← board sends readings every second (and immediately on change)
 *       smartcampus/classroom/<id>/command  → backend sends the desired state for each load
 *       smartcampus/classroom/<id>/status   ← board sends the actual relay states (retained)
 *       smartcampus/device/status           ← online/offline (Last Will)
 *     id: 1 = Classroom, 2 = Hall
 *     MQTT runs in its own task on Core 0 so doors and fire handling
 *     are not affected if the network is slow.
 *   * Fire handling runs here locally and immediately, even if WiFi or the backend is down:
 *       TEC + fans OFF, door opens, lights ON, room buzzer ON.
 *   * If the backend does not respond, loads stay at the last received state.
 *
 *  Libraries (Arduino Library Manager):
 *   - ESP32Servo (Kevin Harrington)
 *   - DHT sensor library (Adafruit) + Adafruit Unified Sensor
 *   - ArduinoJson (Benoit Blanchon) v7
 *   - PubSubClient (Nick O'Leary)
 *  Board: "ESP32S3 Dev Module", Flash 16MB, PSRAM OPI, USB CDC On Boot: Disabled
 * =====================================================================
 */
#include <WiFi.h>
#include <WebServer.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <ESP32Servo.h>
#include <DHT.h>
#include <math.h>
#include <soc/usb_serial_jtag_reg.h>
#include <esp_system.h>
#include <Preferences.h>

// Output must always go to the right-hand UART port. If "USB CDC On Boot" is set to Enabled
// by mistake, Serial goes to the internal USB (which we disable because GPIO20 = FAN2)
// so nothing would appear after the boot lines. This forces UART0 in both cases.
#if defined(ARDUINO_USB_CDC_ON_BOOT) && ARDUINO_USB_CDC_ON_BOOT
  #warning "USB CDC On Boot is Enabled: set it to Disabled in Tools. Logging is forced to UART0 (Serial0)."
  #undef Serial
  #define Serial Serial0
#endif

// ===================== WI-FI + MQTT =====================
constexpr const char* WIFI_SSID     = "DESKTOP";         // laptop hotspot
constexpr const char* WIFI_PASS     = "YOUR_WIFI_PASSWORD";
constexpr const char* MQTT_SERVER   = "192.168.137.1";   // IP of the laptop running Mosquitto
constexpr int         MQTT_PORT     = 1883;
constexpr const char* MQTT_USER     = "";                // if Mosquitto has a username and password, put them here
constexpr const char* MQTT_PASS     = "";
constexpr const char* FW_VERSION    = "automation-2.0-mqtt";

// ===================== PINS (new wiring) =====================
// Relay: CH1=GPIO1 TEC Hall | CH2=GPIO2 TEC Classroom | CH3=42 FAN Classroom | CH4=41 FAN Hall | CH5=40 LED Classroom | CH6=39 LED Hall
// Classroom: Flame 4, DHT 5, RCWL 6, Buzzer 7, Servo 15
// Hall:      DHT 12, Flame 8 (⚠ not 13: 13 is on ADC2 and doesn't read correctly while WiFi is on), RCWL 14, Servo 47, Buzzer 21
constexpr uint8_t RELAY_TEC1_PIN = 2;
constexpr uint8_t RELAY_TEC2_PIN = 1;
constexpr uint8_t RELAY_FAN1_PIN = 42;
constexpr uint8_t RELAY_FAN2_PIN = 41;
constexpr uint8_t RELAY_LED1_PIN = 40;
constexpr uint8_t RELAY_LED2_PIN = 39;
constexpr uint8_t BUZZER1_PIN    = 7;
constexpr uint8_t BUZZER2_PIN    = 21;
constexpr uint8_t SERVO1_PIN     = 15;
constexpr uint8_t SERVO2_PIN     = 47;
constexpr uint8_t DHT1_PIN       = 5;
constexpr uint8_t DHT2_PIN       = 12;
constexpr uint8_t RCWL1_PIN      = 6;
constexpr uint8_t RCWL2_PIN      = 14;
constexpr uint8_t FLAME1_PIN     = 4;
constexpr uint8_t FLAME2_PIN     = 10;
constexpr uint8_t RGB_PIN        = 48;
constexpr uint8_t BOOT_BTN_PIN   = 0;

// ===================== LOGIC LEVELS & THRESHOLDS =====================
constexpr uint8_t RELAY_ON  = LOW;
constexpr uint8_t RELAY_OFF = HIGH;
constexpr uint8_t BUZZER_ON = HIGH, BUZZER_OFF = LOW;
// Flame sensor: same approach as the old working code (baseline drifts slowly with room lighting)
// fire = reading deviates from the baseline by more than FLAME_DELTA (in either direction)
//       or drops below FLAME_THRESHOLD (flame very close).
// For calibration: type p in the Serial Monitor to print AO and baseline every quarter second.
constexpr int   FLAME_DELTA       = 100;    // same as the old code. If there are false alarms, increase it (150-250)
constexpr int   FLAME_THRESHOLD   = 1500;   // AO <= 1500 => definitely fire regardless of baseline
constexpr uint8_t FLAME_DEBOUNCE  = 2;      // two consecutive readings (100ms) = fire
constexpr uint8_t FLAME_CLEAR     = 8;      // 8 consecutive normal readings (~0.4s) = flame gone (so flame flicker doesn't interrupt the sound)
constexpr float FLAME_BASE_ALPHA  = 0.01f;
constexpr unsigned long FIRE_HOLD_MS = 0;
// "Stuck fire" protection: if the alarm is on and the reading is steady (not flickering like a flame) for FLAME_STUCK_MS
// it is a change in light/voltage level (USB plugged in, lights turned on, relay switched), not fire:
// the board learns a new baseline and cancels the alarm. A real flame flickers, so it is unaffected.
constexpr int   FLAME_STABLE_BAND = 40;     // max-min reading difference below this = steady
constexpr unsigned long FLAME_STUCK_MS = 6000;
constexpr unsigned long FLAME_CALIB_MS = 5000; // baseline calibration after boot (average, not a single reading)      // alarm stops as soon as the flame disappears (no extra duration)
constexpr unsigned long ALARM_ON_MS  = 500;    // continuous sound while the flame is present
constexpr unsigned long ALARM_OFF_MS = 0;  // baseline tracking speed (same as old 0.98/0.02)
constexpr int   DOOR_CLOSED_ANGLE = 0;
constexpr int   DOOR_OPEN_ANGLE   = 90;
constexpr unsigned long DOOR_STEP_MS   = 10;
constexpr unsigned long DHT_MS         = 2500;
constexpr unsigned long FLAME_MS       = 50;
constexpr unsigned long MOTION_MS      = 100;
constexpr uint8_t MOTION_CONFIRM       = 3;     // 3 consecutive readings = real change
constexpr unsigned long BACKEND_LOST_MS = 5000;   // no command from the backend for 5 seconds = backend down
constexpr unsigned long SENSOR_PUB_MS   = 1000;
constexpr unsigned long STATUS_PUB_MS   = 5000;

// ===================== ROOM STATE =====================
struct Room {
  // hardware
  uint8_t tecPin, fanPin, ledPin, buzPin, servoPin, rcwlPin, flamePin;
  const char* name;
  Servo servo;
  int doorAngle, doorTarget;
  unsigned long lastStep;
  // sensors
  float temp, hum;
  bool motion;
  int flameRaw;
  uint8_t flameHits, flameClears;
  float flameBase;                      // moving baseline (-1 = not yet)
  bool fire;                            // fire state (while the flame is present)
  bool flameNow;                        // flame currently detected
  unsigned long fireHoldUntil;
  int stMin, stMax;                     // max/min reading in the stability window
  unsigned long stSince;                // start of the stability window
  bool buzLevel;                        // actual buzzer pin level (for the intermittent tone)
  // desired (from backend) and applied outputs
  bool wTec, wFan, wLed, wDoor, wBuz;   // what the backend wants
  bool backendFireAck;                  // backend has seen the fire (may silence the buzzer)
  bool tec, fan, led, door, buz;        // actually applied
};

Room rooms[2] = {
  { RELAY_TEC1_PIN, RELAY_FAN1_PIN, RELAY_LED1_PIN, BUZZER1_PIN, SERVO1_PIN, RCWL1_PIN, FLAME1_PIN, "Classroom" },
  { RELAY_TEC2_PIN, RELAY_FAN2_PIN, RELAY_LED2_PIN, BUZZER2_PIN, SERVO2_PIN, RCWL2_PIN, FLAME2_PIN, "Hall" },
};

DHT dht1(DHT1_PIN, DHT22);
DHT dht2(DHT2_PIN, DHT22);
WebServer server(80);
WiFiClient netClient;
PubSubClient mqtt(netClient);
volatile bool mqttUp = false;   // read from the loop on Core 1 (PubSubClient itself is only touched from the task)

portMUX_TYPE stateMux = portMUX_INITIALIZER_UNLOCKED;
volatile unsigned long lastBackendOkMs = 0;
volatile bool backendEverOk = false;

// ===================== OUTPUT HELPERS =====================
inline void relay(uint8_t pin, bool on) { digitalWrite(pin, on ? RELAY_ON : RELAY_OFF); }

void applyRoom(Room& r, uint8_t idx) {
  bool tec, fan, led, door, buz;
  portENTER_CRITICAL(&stateMux);
  tec = r.wTec; fan = r.wFan; led = r.wLed; door = r.wDoor; buz = r.wBuz;
  if (tec && !fan) tec = false;            // protection: the TEC never runs without the fans
  bool ack = r.backendFireAck;
  portEXIT_CRITICAL(&stateMux);

  (void)ack;
  if (r.fire) {                 // local safety: fire overrides any command, and the buzzer is not silenced during a fire
    tec = false; fan = false; door = true; led = true; buz = true;
  }

  if (tec != r.tec)  { r.tec = tec;  relay(r.tecPin, tec);  Serial.printf("[%s] TEC  -> %s\n", r.name, tec ? "ON" : "OFF"); }
  if (fan != r.fan)  { r.fan = fan;  relay(r.fanPin, fan);  Serial.printf("[%s] FANS -> %s\n", r.name, fan ? "ON" : "OFF"); }
  if (led != r.led)  { r.led = led;  relay(r.ledPin, led);  Serial.printf("[%s] LED  -> %s\n", r.name, led ? "ON" : "OFF"); }
  if (buz != r.buz)  { r.buz = buz;  Serial.printf("[%s] BUZZ -> %s\n", r.name, buz ? (r.fire ? "ALARM" : "ON") : "OFF"); }
  // buzzer: intermittent alarm tone during fire, continuous sound in manual mode
  bool level = r.buz && (!r.fire || (millis() % (ALARM_ON_MS + ALARM_OFF_MS)) < ALARM_ON_MS);
  if (level != r.buzLevel) { r.buzLevel = level; digitalWrite(r.buzPin, level ? BUZZER_ON : BUZZER_OFF); }
  if (door != r.door) {
    r.door = door;
    r.doorTarget = door ? DOOR_OPEN_ANGLE : DOOR_CLOSED_ANGLE;
    Serial.printf("[%s] DOOR -> %s\n", r.name, door ? "OPEN" : "CLOSED");
  }
}

void stepDoors(unsigned long now) {
  for (auto& r : rooms) {
    if (r.doorAngle == r.doorTarget || now - r.lastStep < DOOR_STEP_MS) continue;
    r.lastStep = now;
    // during a fire the door opens immediately without ramping
    if (r.fire) r.doorAngle = r.doorTarget;
    else r.doorAngle += (r.doorTarget > r.doorAngle) ? 1 : -1;
    r.servo.write(r.doorAngle);
  }
}

// ===================== SENSORS =====================
bool fakeFire[2] = { false, false };   // test fire from serial (f / g)
unsigned long lastDht = 0, lastFlame = 0, lastMotion = 0;

void pollDht(unsigned long now) {
  if (now - lastDht < DHT_MS) return;
  lastDht = now;
  DHT* d[2] = { &dht1, &dht2 };
  for (uint8_t i = 0; i < 2; i++) {
    float t = d[i]->readTemperature(), h = d[i]->readHumidity();
    if (!isnan(t) && !isnan(h)) { rooms[i].temp = t; rooms[i].hum = h; }
  }
}

bool flameTrace = false;               // p on serial: continuous printing for calibration
unsigned long lastFlameTrace = 0;
int flameMin[2] = { 4095, 4095 };      // lowest reading since the last printed line

void flameRelearn(Room& r, const char* why) {
  r.flameBase = r.flameRaw;
  r.flameHits = r.flameClears = 0;
  r.flameNow = false;
  r.stMin = r.stMax = r.flameRaw; r.stSince = millis();
  Serial.printf("[%s] flame baseline re-learned = %d (%s)\n", r.name, r.flameRaw, why);
}

bool fireEnabled = true;               // x on serial or BOOT button: enable/disable the fire system
volatile int8_t backendFireEn = -1;    // last fire_enabled value received from the dashboard (-1 = not yet)
int8_t appliedBackendFireEn = -1;

// ===================== State persistence (NVS) =====================
// The board saves its last state to flash and resumes from it when power returns instead of starting from scratch:
// fire system ON/OFF + last load commands (AC/fans/light/door/buzzer) + the flame baseline.
// Writes happen only when something changes (to preserve flash). The fire state itself is not saved: it is re-measured from the sensor.
Preferences prefs;
uint8_t savedOut[2] = { 0xFF, 0xFF };
float savedBase[2] = { -1, -1 };
bool savedFireEn = true;
unsigned long lastSaveCheck = 0;

uint8_t packOut(const Room& r) {
  return r.wTec | r.wFan << 1 | r.wLed << 2 | r.wDoor << 3 | r.wBuz << 4;
}

void loadState() {
  prefs.begin("smartcampus", true);
  bool has = prefs.isKey("fireEn");
  if (has) {
    fireEnabled = savedFireEn = prefs.getBool("fireEn", true);
    for (uint8_t i = 0; i < 2; i++) {
      char k[8];
      snprintf(k, sizeof k, "out%u", i);  uint8_t o = prefs.getUChar(k, 0);
      snprintf(k, sizeof k, "base%u", i); float b = prefs.getFloat(k, -1);
      Room& r = rooms[i];
      r.wTec = o & 1; r.wFan = o >> 1 & 1; r.wLed = o >> 2 & 1; r.wDoor = o >> 3 & 1; r.wBuz = o >> 4 & 1;
      r.flameBase = b;
      savedOut[i] = o; savedBase[i] = b;
      Serial.printf("[SAVE] %s restored: TEC=%d FAN=%d LED=%d DOOR=%d BUZ=%d flameBase=%d\n",
                    r.name, r.wTec, r.wFan, r.wLed, r.wDoor, r.wBuz, (int)b);
    }
    Serial.printf("[SAVE] fire system restored: %s\n", fireEnabled ? "ON" : "OFF");
  } else Serial.println("[SAVE] no saved state yet (first boot)");
  prefs.end();
}

void saveStateIfChanged(unsigned long now) {
  if (now - lastSaveCheck < 2000) return;    // check only every two seconds
  lastSaveCheck = now;
  if (now < FLAME_CALIB_MS) return;          // wait for the board to settle after boot
  bool dirty = fireEnabled != savedFireEn;
  uint8_t out[2];
  portENTER_CRITICAL(&stateMux);
  out[0] = packOut(rooms[0]); out[1] = packOut(rooms[1]);
  portEXIT_CRITICAL(&stateMux);
  for (uint8_t i = 0; i < 2; i++) {
    if (out[i] != savedOut[i]) dirty = true;
    if (fabsf(rooms[i].flameBase - savedBase[i]) > 30 && !rooms[i].flameNow) dirty = true;  // baseline has actually moved
  }
  if (!dirty) return;
  prefs.begin("smartcampus", false);
  prefs.putBool("fireEn", fireEnabled); savedFireEn = fireEnabled;
  for (uint8_t i = 0; i < 2; i++) {
    char k[8];
    snprintf(k, sizeof k, "out%u", i);  prefs.putUChar(k, out[i]); savedOut[i] = out[i];
    if (!rooms[i].flameNow) {
      snprintf(k, sizeof k, "base%u", i); prefs.putFloat(k, rooms[i].flameBase); savedBase[i] = rooms[i].flameBase;
    }
  }
  prefs.end();
  Serial.println("[SAVE] state saved");
}

void setFireEnabled(bool on) {
  fireEnabled = on;
  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    fakeFire[i] = false;
    r.fire = false;
    r.flameRaw = analogRead(r.flamePin);
    flameRelearn(r, on ? "fire system ON" : "fire system OFF");
  }
  Serial.printf("[FIRE] fire detection %s\n", on ? "ENABLED" : "DISABLED");
}

void pollBootButton(unsigned long now) {
  static bool last = HIGH;
  static unsigned long lastChange = 0;
  bool v = digitalRead(BOOT_BTN_PIN);
  if (v != last && now - lastChange > 50) {
    lastChange = now; last = v;
    if (v == LOW) setFireEnabled(!fireEnabled);   // BOOT press = toggle state
  }
}

void pollFlame(unsigned long now) {
  if (now - lastFlame < FLAME_MS) return;
  lastFlame = now;
  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    r.flameRaw = analogRead(r.flamePin);
    if (r.flameRaw < flameMin[i]) flameMin[i] = r.flameRaw;

    // calibration at boot: average readings over FLAME_CALIB_MS (no alarm during this time)
    if (now < FLAME_CALIB_MS) {
      r.flameBase = r.flameBase < 0 ? r.flameRaw : r.flameBase * 0.8f + r.flameRaw * 0.2f;
      continue;
    }
    if (r.flameBase < 0) r.flameBase = r.flameRaw;
    if (fakeFire[i]) continue;
    if (!fireEnabled) continue;           // system disabled: read the sensor only, no alarm

    // A flame only "lowers" the AO reading. If the reading goes up (voltage rose when USB was plugged in, or the room got dark)
    // it is not a fire: the baseline follows it up immediately.
    int drop = (int)r.flameBase - r.flameRaw;
    if (drop < 0 && !r.flameNow) r.flameBase = r.flameRaw;
    // the absolute threshold applies only if the normal reading is clearly above it (if the sensor normally reads low, it won't latch)
    bool absHot = r.flameRaw <= FLAME_THRESHOLD && r.flameBase > FLAME_THRESHOLD + FLAME_DELTA;
    bool hot = drop > FLAME_DELTA || absHot;

    if (!r.flameNow) {
      r.flameClears = 0;
      if (hot) {
        if (++r.flameHits >= FLAME_DEBOUNCE) {
          r.flameNow = true; r.flameHits = 0;
          r.stMin = r.stMax = r.flameRaw; r.stSince = now;
          if (!r.fire) Serial.printf("[%s] *** FIRE *** (AO=%d, baseline=%d)\n", r.name, r.flameRaw, (int)r.flameBase);
          r.fire = true;
        }
      } else {
        r.flameHits = 0;
        if (abs(drop) < FLAME_DELTA / 2)
          r.flameBase = r.flameBase * (1.0f - FLAME_BASE_ALPHA) + r.flameRaw * FLAME_BASE_ALPHA;
      }
    } else {
      r.flameHits = 0;
      if (drop < FLAME_DELTA * 6 / 10 && !absHot) {
        if (++r.flameClears >= FLAME_CLEAR) {
          r.flameNow = false; r.flameClears = 0;
          Serial.printf("[%s] flame gone (AO=%d)\n", r.name, r.flameRaw);
        }
      } else r.flameClears = 0;

      // stuck protection: a steady reading for a long time = not a flame
      if (r.flameNow) {
        if (r.flameRaw < r.stMin) r.stMin = r.flameRaw;
        if (r.flameRaw > r.stMax) r.stMax = r.flameRaw;
        if (r.stMax - r.stMin > FLAME_STABLE_BAND) {        // flickering = real flame, restart the window
          r.stMin = r.stMax = r.flameRaw; r.stSince = now;
        }
      }
    }
    if (r.flameNow) r.fireHoldUntil = now + FIRE_HOLD_MS;
    else if (r.fire && (long)(now - r.fireHoldUntil) >= 0) {
      r.fire = false;
      Serial.printf("[%s] fire cleared\n", r.name);
    }
  }
  if (flameTrace && now - lastFlameTrace >= 250) {
    lastFlameTrace = now;
    Serial.printf("[FLAME] Classroom(IO%d) AO=%4d min=%4d base=%4d %s | Hall(IO%d) AO=%4d min=%4d base=%4d %s\n",
                  rooms[0].flamePin, rooms[0].flameRaw, flameMin[0], (int)rooms[0].flameBase, rooms[0].fire ? "FIRE" : "ok",
                  rooms[1].flamePin, rooms[1].flameRaw, flameMin[1], (int)rooms[1].flameBase, rooms[1].fire ? "FIRE" : "ok");
    flameMin[0] = flameMin[1] = 4095;
  }
}

void pollMotion(unsigned long now) {
  if (now - lastMotion < MOTION_MS) return;
  lastMotion = now;
  // filter: the reading must be stable 3 times in a row (300ms) before it changes,
  // so false pulses from relay clicks or WiFi are not counted as motion
  static uint8_t same[2] = { 0, 0 };
  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    bool v = digitalRead(r.rcwlPin) == HIGH;
    if (v == r.motion) { same[i] = 0; continue; }
    if (++same[i] >= MOTION_CONFIRM) { r.motion = v; same[i] = 0; }
  }
}

// ===================== MQTT (Core 0 task) =====================
const char* onOff(bool v) { return v ? "ON" : "OFF"; }

// command from the backend: {"tec":1,"fan":1,"light":1,"door":1,"buzzer":0,"fire":0}
// or the legacy format: {"target":"light","action":"ON"}  (targets: tec fan light door door_lock buzzer)
void onMqttMessage(char* topic, byte* payload, unsigned int len) {
  int ch = 0;
  if (sscanf(topic, "smartcampus/classroom/%d/command", &ch) != 1 || ch < 1 || ch > 2) return;
  JsonDocument d;
  if (deserializeJson(d, payload, len)) { Serial.printf("[MQTT] bad JSON on %s\n", topic); return; }
  Room& r = rooms[ch - 1];
  portENTER_CRITICAL(&stateMux);
  if (d["tec"].is<int>() || d["tec"].is<bool>()) {
    r.wTec  = (d["tec"]    | 0) != 0;
    r.wFan  = (d["fan"]    | 0) != 0;
    r.wLed  = (d["light"]  | 0) != 0;
    r.wDoor = (d["door"]   | 0) != 0;
    r.wBuz  = (d["buzzer"] | 0) != 0;
    r.backendFireAck = r.fire && ((d["fire"] | 0) != 0);
    if (d["fire_enabled"].is<int>()) backendFireEn = (d["fire_enabled"] | 1) ? 1 : 0;
  } else {
    const char* t = d["target"] | "";
    const char* a = d["action"] | "";
    bool on = !strcmp(a, "ON") || !strcmp(a, "OPEN") || !strcmp(a, "UNLOCK");
    if      (!strcmp(t, "tec"))    r.wTec = on;
    else if (!strcmp(t, "fan"))    r.wFan = on;
    else if (!strcmp(t, "light"))  r.wLed = on;
    else if (!strcmp(t, "door") || !strcmp(t, "door_lock")) r.wDoor = on;
    else if (!strcmp(t, "buzzer")) r.wBuz = on;
  }
  portEXIT_CRITICAL(&stateMux);
  if (!backendEverOk) Serial.println("[MQTT] commands from backend arriving");
  lastBackendOkMs = millis();
  backendEverOk = true;
}

void publishSensor(uint8_t i) {
  Room& r = rooms[i];
  JsonDocument d;
  d["room_id"] = i + 1;
  d["mac"] = WiFi.macAddress();
  if (!isnan(r.temp)) d["temperature"] = roundf(r.temp * 10) / 10.0f; else d["temperature"] = nullptr;
  if (!isnan(r.hum))  d["humidity"]    = roundf(r.hum * 10) / 10.0f;  else d["humidity"]    = nullptr;
  d["motion_detected"] = r.motion;
  d["flame_detected"] = r.fire;
  d["flame_raw"] = r.flameRaw;
  char buf[256]; size_t n = serializeJson(d, buf, sizeof(buf));
  char topic[48]; snprintf(topic, sizeof(topic), "smartcampus/classroom/%u/sensor", i + 1);
  mqtt.publish(topic, (const uint8_t*)buf, n, false);
}

void publishStatus(uint8_t i) {
  Room& r = rooms[i];
  JsonDocument d;
  d["tec"] = onOff(r.tec); d["fan"] = onOff(r.fan); d["light"] = onOff(r.led);
  d["door"] = r.door ? "OPEN" : "CLOSED"; d["buzzer"] = onOff(r.buz);
  d["fire"] = r.fire; d["ac"] = onOff(r.tec || r.fan);
  char buf[192]; size_t n = serializeJson(d, buf, sizeof(buf));
  char topic[48]; snprintf(topic, sizeof(topic), "smartcampus/classroom/%u/status", i + 1);
  mqtt.publish(topic, (const uint8_t*)buf, n, true);   // retained
}

void publishDevice() {
  JsonDocument d;
  d["online"] = true; d["ip"] = WiFi.localIP().toString(); d["mac"] = WiFi.macAddress();
  d["rssi"] = WiFi.RSSI(); d["uptime"] = millis() / 1000; d["fw"] = FW_VERSION;
  char buf[192]; size_t n = serializeJson(d, buf, sizeof(buf));
  mqtt.publish("smartcampus/device/status", (const uint8_t*)buf, n, true);
}

void mqttTask(void*) {
  mqtt.setServer(MQTT_SERVER, MQTT_PORT);
  mqtt.setCallback(onMqttMessage);
  mqtt.setBufferSize(512);
  mqtt.setKeepAlive(15);
  mqtt.setSocketTimeout(3);
  unsigned long lastTry = 0, lastSensor = 0, lastStatus = 0;
  bool prevMotion[2] = { false, false }, prevFire[2] = { false, false };
  uint8_t prevOut[2] = { 255, 255 };
  for (;;) {
    unsigned long now = millis();
    if (WiFi.status() != WL_CONNECTED) { mqttUp = false; vTaskDelay(pdMS_TO_TICKS(300)); continue; }

    mqttUp = mqtt.connected();
    if (!mqttUp) {
      if (now - lastTry > 3000) {
        lastTry = now;
        String id = "SmartCampus-ESP32-" + WiFi.macAddress();
        Serial.printf("[MQTT] connecting to %s:%d ... ", MQTT_SERVER, MQTT_PORT);
        bool ok = strlen(MQTT_USER)
          ? mqtt.connect(id.c_str(), MQTT_USER, MQTT_PASS, "smartcampus/device/status", 0, true, "{\"online\":false}")
          : mqtt.connect(id.c_str(), "smartcampus/device/status", 0, true, "{\"online\":false}");
        if (ok) {
          Serial.println("connected");
          mqtt.subscribe("smartcampus/classroom/1/command");
          mqtt.subscribe("smartcampus/classroom/2/command");
          publishDevice();
          prevOut[0] = prevOut[1] = 255;   // resend the state
          lastSensor = 0;
        } else {
          Serial.printf("failed rc=%d (Is Mosquitto running? listener 1883 + allow_anonymous? firewall?)\n", mqtt.state());
        }
      }
      vTaskDelay(pdMS_TO_TICKS(200));
      continue;
    }

    mqtt.loop();
    for (uint8_t i = 0; i < 2; i++) {
      Room& r = rooms[i];
      bool changed = r.motion != prevMotion[i] || r.fire != prevFire[i];
      if (changed || now - lastSensor >= SENSOR_PUB_MS) {
        prevMotion[i] = r.motion; prevFire[i] = r.fire;
        publishSensor(i);
      }
      uint8_t out = r.tec | r.fan << 1 | r.led << 2 | r.door << 3 | r.buz << 4 | r.fire << 5;
      if (out != prevOut[i] || now - lastStatus >= STATUS_PUB_MS) {
        prevOut[i] = out;
        publishStatus(i);
      }
    }
    if (now - lastSensor >= SENSOR_PUB_MS) lastSensor = now;
    if (now - lastStatus >= STATUS_PUB_MS) { lastStatus = now; publishDevice(); }
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

// ===================== LOCAL HTTP (debug / test) =====================
//  GET http://<ip>/api/status            readings and state of everything
//  GET http://<ip>/api/set?tec1=0&fan1=1 direct manual commands (for testing without the backend;
//                                         if the backend is connected it will restore its state on the next sync)
void handleStatus() {
  JsonDocument d;
  d["backend"] = backendEverOk && (millis() - lastBackendOkMs < BACKEND_LOST_MS);
  d["rssi"] = WiFi.RSSI();
  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    JsonObject o = d["rooms"].add<JsonObject>();
    o["ch"] = i + 1; o["name"] = r.name;
    o["temp"] = r.temp; o["hum"] = r.hum; o["motion"] = r.motion;
    o["fire"] = r.fire; o["flame_raw"] = r.flameRaw;
    o["tec"] = r.tec; o["fan"] = r.fan; o["light"] = r.led; o["door"] = r.door; o["buzzer"] = r.buz;
  }
  String s; serializeJson(d, s);
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", s);
}

void handleSet() {
  const char* keys[] = { "tec", "fan", "light", "door", "buzzer" };
  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    bool* w[] = { &r.wTec, &r.wFan, &r.wLed, &r.wDoor, &r.wBuz };
    for (uint8_t k = 0; k < 5; k++) {
      String key = String(keys[k]) + String(i + 1);
      if (server.hasArg(key)) {
        String v = server.arg(key);
        portENTER_CRITICAL(&stateMux);
        *w[k] = (v == "1" || v == "on" || v == "open" || v == "true");
        portEXIT_CRITICAL(&stateMux);
      }
    }
  }
  handleStatus();
}

// ===================== RGB STATUS =====================
void rgb(uint8_t r, uint8_t g, uint8_t b, uint8_t s) {
#if defined(ESP_ARDUINO_VERSION_MAJOR) && (ESP_ARDUINO_VERSION_MAJOR >= 3)
  rgbLedWriteOrdered(RGB_PIN, LED_COLOR_ORDER_GRB, r * s / 255, g * s / 255, b * s / 255);
#else
  neopixelWrite(RGB_PIN, r * s / 255, g * s / 255, b * s / 255);
#endif
}

unsigned long lastRgb = 0;
void updateRgb(unsigned long now) {
  if (now - lastRgb < 30) return;
  lastRgb = now;
  bool blinkFast = (now / 150) % 2, blinkSlow = (now / 400) % 2;
  bool backendOk = backendEverOk && (now - lastBackendOkMs < BACKEND_LOST_MS);
  if (rooms[0].fire || rooms[1].fire)        rgb(255, 0, 0, blinkFast ? 120 : 0);        // fire: fast red
  else if (WiFi.status() != WL_CONNECTED)    rgb(0, 80, 255, blinkSlow ? 95 : 0);        // searching for WiFi
  else if (!mqttUp)                          rgb(255, 0, 180, blinkSlow ? 90 : 0);       // WiFi OK but Mosquitto not responding
  else if (!backendOk)                       rgb(255, 120, 0, blinkSlow ? 90 : 0);       // broker OK but backend not running
  else if (rooms[0].tec || rooms[1].tec) {                                               // cooling
    float w = 0.5f - 0.5f * cosf((now % 2000) / 2000.0f * 2 * PI);
    rgb(0, 220, 255, 18 + 77 * w);
  }
  else if (rooms[0].motion || rooms[1].motion) rgb(185, 0, 255, 80);                    // motion
  else                                         rgb(0, 230, 70, 65);                      // ready
}

// ===================== WI-FI =====================
unsigned long lastWifiTry = 0;
bool wifiWasUp = false, httpStarted = false;

void handleWifi(unsigned long now) {
  if (WiFi.status() == WL_CONNECTED) {
    if (!wifiWasUp) {
      wifiWasUp = true;
      Serial.printf("[WIFI] connected: http://%s  -> MQTT %s:%d\n", WiFi.localIP().toString().c_str(), MQTT_SERVER, MQTT_PORT);
      if (!httpStarted) {
        server.on("/api/status", HTTP_GET, handleStatus);
        server.on("/api/set", HTTP_GET, handleSet);
        server.begin();
        httpStarted = true;
      }
    }
    server.handleClient();
  } else {
    if (wifiWasUp) { wifiWasUp = false; Serial.println("[WIFI] lost, reconnecting..."); }
    if (now - lastWifiTry > 5000) {
      lastWifiTry = now;
      WiFi.disconnect(false);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    }
  }
}

// ===================== SERIAL TEST COMMANDS =====================
//  c = recalibrate flame sensors and clear fire | s = print status | p = continuously print flame readings (calibration) | f/g = simulate fire in room 1/2 (toggle) for testing without real fire
void handleSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 's') {
      for (auto& r : rooms)
        Serial.printf("[%s] T=%.1f H=%.0f motion=%d flame=%d fire=%d | TEC=%d FAN=%d LED=%d DOOR=%d BUZ=%d\n",
                      r.name, r.temp, r.hum, r.motion, r.flameRaw, r.fire, r.tec, r.fan, r.led, r.door, r.buz);
    } else if (c == 'x') {
      setFireEnabled(!fireEnabled);
    } else if (c == 'c') {
      for (uint8_t i = 0; i < 2; i++) { fakeFire[i] = false; rooms[i].flameRaw = analogRead(rooms[i].flamePin); flameRelearn(rooms[i], "manual c"); }
    } else if (c == 'p') {
      flameTrace = !flameTrace;
      Serial.printf("[FLAME] live trace %s\n", flameTrace ? "ON (type p again to stop)" : "OFF");
    } else if (c == 'f' || c == 'g') {
      uint8_t i = c == 'f' ? 0 : 1;
      fakeFire[i] = !fakeFire[i];
      rooms[i].fire = fakeFire[i];
      portENTER_CRITICAL(&stateMux); rooms[i].backendFireAck = false; portEXIT_CRITICAL(&stateMux);
      Serial.printf("[%s] test fire -> %d\n", rooms[i].name, fakeFire[i]);
    }
  }
}

// ===================== SETUP / LOOP =====================
void setup() {
  // very first thing: buzzer and relays OFF, so it doesn't beep/click while booting after a power loss
  for (auto& r : rooms) {
    digitalWrite(r.buzPin, BUZZER_OFF); pinMode(r.buzPin, OUTPUT);
    digitalWrite(r.tecPin, RELAY_OFF);  pinMode(r.tecPin, OUTPUT);
    digitalWrite(r.fanPin, RELAY_OFF);  pinMode(r.fanPin, OUTPUT);
    digitalWrite(r.ledPin, RELAY_OFF);  pinMode(r.ledPin, OUTPUT);
  }
  Serial.begin(115200);
  delay(600);
  Serial.println("\n=== SmartCampus Automation (2 rooms) ===");
  Serial.printf("[BOOT] fw %s | reset reason %d | PSRAM %u KB | flash %u MB\n", FW_VERSION,
                (int)esp_reset_reason(), (unsigned)(ESP.getPsramSize() / 1024), (unsigned)(ESP.getFlashChipSize() / (1024 * 1024)));
  Serial.flush();

  // detach internal USB from GPIO20 (FAN2) — use the right-hand UART port
  CLEAR_PERI_REG_MASK(USB_SERIAL_JTAG_CONF0_REG, USB_SERIAL_JTAG_USB_PAD_ENABLE | USB_SERIAL_JTAG_DP_PULLUP);

  pinMode(BOOT_BTN_PIN, INPUT_PULLUP);
  // ADC at default settings like the old working code (12bit, 0..4095)
  dht1.begin();
  dht2.begin();
  Serial.println("[BOOT] sensors ready, setting up relays and doors...");

  for (uint8_t i = 0; i < 2; i++) {
    Room& r = rooms[i];
    // relay OFF before the pin becomes OUTPUT so it doesn't click at startup
    digitalWrite(r.tecPin, RELAY_OFF); pinMode(r.tecPin, OUTPUT);
    digitalWrite(r.fanPin, RELAY_OFF); pinMode(r.fanPin, OUTPUT);
    digitalWrite(r.ledPin, RELAY_OFF); pinMode(r.ledPin, OUTPUT);
    pinMode(r.buzPin, OUTPUT); digitalWrite(r.buzPin, BUZZER_OFF);
    pinMode(r.rcwlPin, INPUT_PULLDOWN);
    ESP32PWM::allocateTimer(i);
    r.servo.setPeriodHertz(50);
    r.servo.attach(r.servoPin, 500, 2400);
    r.doorAngle = r.doorTarget = DOOR_CLOSED_ANGLE;
    r.servo.write(DOOR_CLOSED_ANGLE);
    r.temp = r.hum = NAN;
    r.flameRaw = 4095;
    r.flameBase = -1;
  }

  loadState();          // resume from the last state before power loss

  rgb(0, 80, 255, 95);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  lastWifiTry = millis();

  xTaskCreatePinnedToCore(mqttTask, "mqtt", 8192, nullptr, 1, nullptr, 0);
  Serial.printf("[BOOT] ready, joining Wi-Fi \"%s\" (type s for status)\n", WIFI_SSID);
}

void loop() {
  unsigned long now = millis();
  handleSerial();
  pollBootButton(now);
  if (backendFireEn >= 0 && backendFireEn != appliedBackendFireEn) {   // dashboard toggled the Fire system button
    appliedBackendFireEn = backendFireEn;
    if ((backendFireEn == 1) != fireEnabled) setFireEnabled(backendFireEn == 1);
  }
  pollFlame(now);
  for (uint8_t i = 0; i < 2; i++) applyRoom(rooms[i], i);
  stepDoors(now);
  pollMotion(now);
  pollDht(now);
  handleWifi(now);
  updateRgb(now);
  saveStateIfChanged(now);
}
