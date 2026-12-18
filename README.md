# SmartCampus: Smart Classroom Automation (Classroom + Hall 1)

IoT system that automatically controls cooling, lighting, and doors in two rooms based on the lecture schedule and real occupancy, with autonomous on-board fire safety and a live 3D dashboard.

```
smartcampus/
├── database/smartcampus.sql          PostgreSQL database schema
├── backend/                          FastAPI backend + dashboard
│   ├── main.py                       REST API and main control loop
│   ├── controller.py                 Per-room scenario logic
│   ├── db.py                         PostgreSQL reads/writes
│   ├── mqtt_link.py                  Board connection over MQTT (Mosquitto)
│   ├── simulator.py                  Virtual board for testing without hardware
│   ├── static/index.html             Dashboard (3D view + manual control)
│   ├── static/three.min.js           3D library (bundled for offline use)
│   ├── requirements.txt
│   └── run.bat
├── mosquitto/                        Mosquitto setup for Windows
│   ├── mosquitto.conf                listener 1883 0.0.0.0 + allow_anonymous true
│   ├── run_mosquitto.bat             Starts Mosquitto with this config
│   └── open_firewall_1883.bat        Opens port 1883 in Windows Firewall
└── firmware/SmartCampus_Automation/SmartCampus_Automation.ino   ESP32-S3 firmware
```

## Getting Started

1. **Database:** Open pgAdmin or psql on the `SmartCampus` database and run `database/smartcampus.sql`. The script is safe on an existing database: it deletes nothing and only adds missing tables and columns.
2. **Mosquitto** (installed on the PC): in the `mosquitto` folder, right-click `open_firewall_1883.bat` → Run as administrator (once only), then right-click `run_mosquitto.bat` → Run as administrator, and keep the window open. Without this config, Mosquitto 2 listens on localhost only and rejects the board.
3. **Backend:** in the `backend` folder run `run.bat` (or `pip install -r requirements.txt` then `uvicorn main:app --host 0.0.0.0 --port 8000`). Set the database password in the `DB_PASSWORD` environment variable (or replace `YOUR_DB_PASSWORD` in `main.py`).
4. **Dashboard:** open `http://localhost:8000/`. If no board is connected you will see "No board connected" and no readings (--). To test without hardware, use the **Simulation** section at the bottom of the dashboard: it runs a virtual board, its readings are marked SIM, and it never touches the real board.
5. **Board:** open `SmartCampus_Automation.ino` in the Arduino IDE.
   - Libraries: ESP32Servo, DHT sensor library (Adafruit) + Adafruit Unified Sensor, ArduinoJson v7, PubSubClient
   - Board: ESP32S3 Dev Module, Flash 16MB, PSRAM OPI
   - `MQTT_SERVER` = `192.168.137.1` (Windows hotspot IP), Wi-Fi SSID `DESKTOP`; put your Wi-Fi password in place of `YOUR_WIFI_PASSWORD` in `WIFI_PASS`
   - Upload and use the UART port only
   - Turn on the "DESKTOP" hotspot on the laptop; the board connects automatically and the dashboard shows "Board connected"

> On-board RGB LED: blue = searching for Wi-Fi, purple = Wi-Fi OK but Mosquitto not responding, orange = Mosquitto OK but backend not running, green = all OK, fast red = fire.

## Pin Map (ESP32-S3-N16R8)

| Function | Classroom (room 1) | Hall 1 (room 2) |
|---|---|---|
| TEC relay | CH2 · GPIO2 | CH1 · GPIO1 |
| Fan relay | CH3 · GPIO42 | CH4 · GPIO41 |
| LED relay | CH5 · GPIO40 | CH6 · GPIO39 |
| DHT22 | GPIO5 | GPIO12 |
| RCWL-0516 | GPIO6 | GPIO14 |
| Flame sensor (ADC1) | GPIO4 | GPIO10 |
| Buzzer | GPIO7 | GPIO21 |
| Door servo (SG90) | GPIO15 | GPIO47 |

RGB status LED: GPIO48. Relays are active-LOW.

## MQTT Topics (room_id: 1 = Classroom, 2 = Hall 1)

| Topic | Direction | Payload |
|---|---|---|
| smartcampus/classroom/{id}/sensor | Board → Backend (every 1 s) | `{"temperature":24.1,"humidity":55,"motion_detected":false,"flame_detected":false,"flame_raw":3900}` |
| smartcampus/classroom/{id}/command | Backend → Board | `{"tec":1,"fan":1,"light":1,"door":1,"buzzer":0,"fire":0}` or `{"target":"light","action":"ON"}` |
| smartcampus/classroom/{id}/status | Board → (retained) | Actual relay states |
| smartcampus/device/status | Board (retained + Last Will) | online / offline |

Quick test without the backend:
`mosquitto_sub -h 192.168.137.1 -t "smartcampus/#" -v` and
`mosquitto_pub -h 192.168.137.1 -t smartcampus/classroom/1/command -m "{\"target\":\"light\",\"action\":\"ON\"}"`

## Scenario (each room runs independently)

| Time from Start | What happens |
|---|---|
| 0 s | Cooling (TEC + fans) is enabled: on above 25 °C, off at 24 °C |
| 30 s | Lights turn on and the door opens |
| 60 s | Lecture starts (2 minutes long) |
| Lecture ends | Another lecture next? The door stays open and it starts. None? Wait 30 s, then close the door and turn off lights and cooling |
| Fire (any time) | TEC + fans OFF immediately, door opens, lights ON, room buzzer ON |

All timings and temperature thresholds are stored in the `settings` table. The demo schedule is in `demo_schedule` (by default the Classroom has two lectures and Hall 1 has one, to show the difference) and can be edited from the dashboard.

## Motion Sensor (RCWL-0516)

- **During a lecture:** no motion for a full minute turns off lights and cooling while the door stays open; they return as soon as motion returns.
- **Room closed:** any motion raises a security alert and turns the lights on; they turn off 30 s after the last motion.
- **Stuck sensor:** continuous motion for 3 minutes is ignored until the sensor reads "no motion" again. It can also be disabled from the dashboard.
- The board debounces the signal: motion must be stable for 300 ms before it counts.

## Manual Control

Each load in each room has three modes: **Auto / On / Off**. TEC and fans are on separate relays, so the TEC can be turned off alone while the fans keep running. "Reset all to Auto" returns the room to the scenario. Fire overrides manual control for everything except the buzzer (so it can be silenced).

## On-Board Fire Handling

The board executes the fire response on its own, immediately, even if Wi-Fi or the backend is down. To test without a real flame, type `f` (Classroom) or `g` (Hall 1) in the Serial Monitor; `s` prints the status.

## API Reference

| Method | Path | Purpose |
|---|---|---|
| POST | /api/scenario/start | Start the scenario |
| POST | /api/scenario/stop | Stop the scenario |
| POST | /api/rooms/{1,2}/override | `{"device":"tec","value":false}`; `null` = auto |
| POST | /api/rooms/{1,2}/auto | Reset all loads to auto |
| POST | /api/all-off | Turn everything off and close the doors |
| PUT  | /api/rooms/{1,2}/schedule | `{"lectures":["...","..."]}` |
| GET  | /api/state | Full state for the dashboard |
| POST | /api/device/sync | HTTP fallback for MQTT (testing only) |

Interactive API docs: `http://localhost:8000/docs`.
