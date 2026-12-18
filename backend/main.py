"""
SmartCampus Backend (FastAPI)
=============================
Running:
    pip install -r requirements.txt
    uvicorn main:app --host 0.0.0.0 --port 8000

Dashboard:   http://localhost:8000/
API:         http://localhost:8000/docs

How the parts communicate:
  * MQTT via Mosquitto (MQTT_HOST:1883). Topics in mqtt_link.py:
      smartcampus/classroom/<room_id>/sensor   board -> backend (every second)
      smartcampus/classroom/<room_id>/command  backend -> board (on change + every second)
      smartcampus/classroom/<room_id>/status   board -> backend (actual relay states)
    room_id: 1 = Classroom, 2 = Hall 1
  * (still available for testing: POST /api/device/sync, same idea over HTTP)
  * The backend runs the scenario (schedule + thermostat + manual control).
  * Fire handling runs on the board itself immediately, even if the network is down; the backend logs it.
  * If the board is not connected, the backend runs a virtual board (simulator.py) for testing.

Settings come from environment variables (or edit the defaults below):
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD
    MQTT_HOST (default localhost, since Mosquitto runs on the same laptop), MQTT_PORT (1883)
    SIMULATE = off | on        (on: start with the simulation running. It can be toggled from the dashboard)
    TIME_SCALE = 1              (testing only: 10 means the scenario runs 10x faster)
"""
from __future__ import annotations

import collections
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from controller import DEVICES, RoomController, Sensors, Timing
from db import Database, as_float
from mqtt_link import MqttLink, as_bool, as_num
from simulator import Simulator

# ------------------------------------------------------------------ Settings
DB_CONFIG = dict(
    host=os.getenv("DB_HOST", "localhost"),
    port=int(os.getenv("DB_PORT", "5432")),
    dbname=os.getenv("DB_NAME", "smartcampus"),
    user=os.getenv("DB_USER", "postgres"),
    password=os.getenv("DB_PASSWORD", "YOUR_DB_PASSWORD"),
)
MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
SIMULATE = os.getenv("SIMULATE", "off").lower()
TIME_SCALE = float(os.getenv("TIME_SCALE", "1"))
DEVICE_TIMEOUT = 5.0          # seconds without sync = board considered offline
READING_EVERY = 5.0           # log sensor readings to the database
TICK = 0.2

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("smartcampus")
STATIC = Path(__file__).parent / "static"


def clock() -> float:
    return time.monotonic() * TIME_SCALE


# ------------------------------------------------------------------ State
class System:
    def __init__(self):
        self.lock = threading.RLock()
        self.db = Database(DB_CONFIG)
        names = self.db.load_rooms() or {1: "Classroom", 2: "Hall 1"}
        st = self.db.load_settings()
        self.timing = Timing(
            ac_lead=as_float(st.get("ac_lead_seconds"), 60),
            open_after_ac=as_float(st.get("open_after_ac_seconds"), 30),
            lecture=as_float(st.get("lecture_seconds"), 120),
            close_delay=as_float(st.get("close_delay_seconds"), 30),
            temp_on=as_float(st.get("temp_on_c"), 25),
            temp_off=as_float(st.get("temp_off_c"), 24),
            empty_timeout=as_float(st.get("motion_empty_seconds"), 60),
            intruder_hold=as_float(st.get("intruder_hold_seconds"), 30),
            stuck_after=as_float(st.get("motion_stuck_seconds"), 180),
        )
        self.schedule = self.db.load_demo_schedule() or {
            1: ["Embedded Systems", "IoT Networks"], 2: ["Control Engineering"]}
        self.events: collections.deque = collections.deque(maxlen=120)
        self.history = {1: collections.deque(maxlen=900), 2: collections.deque(maxlen=900)}
        self.run_id: Optional[int] = None
        self.running = False
        self.sim = Simulator()
        self.sim_enabled = SIMULATE in ("on", "auto", "1", "true")
        self.last_sync = -1e9
        self.device_info: dict = {}
        self.rooms = {ch: RoomController(ch=ch, name=names.get(ch, f"Room {ch}"), timing=self.timing,
                                         get_lectures=(lambda c=ch: self.schedule.get(c, [])),
                                         emit=self.emit)
                      for ch in (1, 2)}
        motion_on = str(st.get("motion_enabled", "true")).lower() != "false"
        for r in self.rooms.values():
            r.motion_enabled = motion_on
        self.prev_out = {ch: dict(r.outputs) for ch, r in self.rooms.items()}
        self.prev_fire = {1: False, 2: False}
        self._last_reading = 0.0
        self._last_hist = 0.0
        self._was_online = False
        self.board_status: dict = {1: {}, 2: {}}
        self._last_cmd = {1: None, 2: None}
        self._last_cmd_t = 0.0
        self.mqtt = MqttLink(MQTT_HOST, MQTT_PORT, self.mqtt_sensor, self.mqtt_status, self.mqtt_device)

    # -------------------------------------------------------------- Helpers
    def emit(self, ch: Optional[int], kind: str, msg: str) -> None:
        self.events.appendleft({"ts": time.time(), "ch": ch, "kind": kind, "msg": msg})
        self.db.event(ch, kind, msg, self.run_id)
        log.info("[%s] %s", self.rooms[ch].name if ch and hasattr(self, "rooms") else "system", msg)

    def device_online(self) -> bool:
        return (time.monotonic() - self.last_sync) < DEVICE_TIMEOUT

    def mode(self) -> str:
        if self.device_online():
            return "device"
        return "sim" if self.sim_enabled else "offline"

    # -------------------------------------------------------------- Loop
    def tick(self, dt: float) -> None:
        with self.lock:
            now = clock()
            mode = self.mode()
            online = mode == "device"
            if online != self._was_online:
                self._was_online = online
                self.db.device_seen(online)
                self.emit(None, "system", "Board connected: controlling real hardware" if online
                          else ("Simulation mode on (virtual data)" if mode == "sim" else "No board connected"))

            if mode == "offline":
                # no board and no simulation: no readings at all (dashboard shows --)
                for r in self.rooms.values():
                    if r.sensors.temp is not None or r.sensors.motion or r.sensors.fire or r.sensors.hum is not None:
                        r.sensors = Sensors()
            if mode == "sim":
                for ch, r in self.rooms.items():
                    sr = self.sim.rooms[ch]
                    sr.step(dt * TIME_SCALE, r.outputs, r.phase == "lecture", self.sim.ambient)
                    r.sensors = Sensors(**sr.sensors())

            for ch, r in self.rooms.items():
                out = r.step(now)
                self._log_changes(ch, r, out)

            self.publish_commands()

            if self.running and all(r.phase in ("idle", "done") for r in self.rooms.values()):
                self.running = False
                self.db.end_run(self.run_id, "finished")
                self.emit(None, "scenario", "Scenario finished in both rooms")

            t = time.monotonic()
            if t - self._last_hist >= 1.0:
                self._last_hist = t
                for ch, r in self.rooms.items():
                    if r.sensors.temp is not None:
                        self.history[ch].append((round(time.time(), 1), r.sensors.temp,
                                                 1 if r.outputs["tec"] else 0))
            if t - self._last_reading >= READING_EVERY:
                self._last_reading = t
                for ch, r in self.rooms.items():
                    if r.sensors.temp is not None or mode == "device":
                        self.db.reading(ch, vars(r.sensors), "sim" if mode == "sim" else "device")
                    self.db.status(ch, r.snapshot(now))

    def _log_changes(self, ch: int, r: RoomController, out: dict) -> None:
        if r.fire != self.prev_fire[ch]:
            self.prev_fire[ch] = r.fire
            self.db.fire_alert(ch, r.fire)
        prev = self.prev_out[ch]
        for d in DEVICES:
            if out[d] != prev.get(d):
                if r.fire:
                    src = "fire"
                else:
                    src = "manual" if r.overrides[d] is not None else "auto"
                if d == "door":
                    action = "OPEN" if out[d] else "CLOSE"
                else:
                    action = "ON" if out[d] else "OFF"
                self.db.command(ch, d, action, f"{r.phase}", src)
        self.prev_out[ch] = dict(out)

    # -------------------------------------------------------------- Commands
    def start(self) -> None:
        with self.lock:
            if self.running:
                self.stop("stopped")
            if self.mode() == "sim":
                self.sim.reset()
            self.run_id = self.db.start_run(self.mode() if self.mode() != "offline" else "device")
            self.running = True
            now = clock()
            self.emit(None, "scenario", "Start pressed")
            for r in self.rooms.values():
                r.start(now)

    def stop(self, status: str = "stopped") -> None:
        with self.lock:
            for r in self.rooms.values():
                r.stop()
            if self.running:
                self.db.end_run(self.run_id, status)
            self.running = False

    # -------------------------------------------------------------- MQTT
    def publish_commands(self, force: bool = False) -> None:
        """Sends each room's wanted outputs to the board: right away on any change,
        and again every second so the board knows the backend is alive."""
        if self.mode() == "sim":
            return
        t = time.monotonic()
        beat = force or t - self._last_cmd_t >= 1.0
        for ch, r in self.rooms.items():
            cmd = (tuple(r.outputs[d] for d in DEVICES), r.fire, r.fire_enabled)
            if beat or cmd != self._last_cmd[ch]:
                self._last_cmd[ch] = cmd
                self.mqtt.send_command(ch, r.outputs, r.fire, r.fire_enabled)
        if beat:
            self._last_cmd_t = t

    def mqtt_sensor(self, ch: int, d: dict) -> None:
        with self.lock:
            if ch not in self.rooms:
                return
            self.last_sync = time.monotonic()
            if d.get("mac"):
                self.device_info.setdefault("mac", d.get("mac"))
            temp, hum = as_num(d.get("temperature")), as_num(d.get("humidity"))
            raw = d.get("flame_raw")
            self.rooms[ch].sensors = Sensors(
                temp=temp, hum=hum,
                motion=bool(as_bool(d.get("motion_detected"))),
                fire=bool(as_bool(d.get("flame_detected"))),
                flame_raw=int(raw) if isinstance(raw, (int, float)) else None)
            r = self.rooms[ch]
            self._log_changes(ch, r, r.step(clock()))
            self.publish_commands()

    def mqtt_status(self, ch: int, d: dict) -> None:
        with self.lock:
            if ch in self.rooms:
                self.board_status[ch] = {k: as_bool(d.get(k)) for k in ("tec", "fan", "light", "door", "buzzer", "fire")}

    def mqtt_device(self, d: dict) -> None:
        with self.lock:
            if d.get("online") is False or str(d.get("online")).lower() == "false":
                if self.device_online():
                    self.last_sync = -1e9   # Last Will: board disconnected
            else:
                self.device_info = {k: d.get(k) for k in ("mac", "ip", "rssi", "uptime", "fw")}

    def sync_from_device(self, payload: "DeviceSync") -> dict:
        with self.lock:
            self.last_sync = time.monotonic()
            self.device_info = {"mac": payload.mac, "ip": payload.ip, "rssi": payload.rssi,
                                "uptime": payload.uptime, "fw": payload.fw}
            for room in payload.rooms:
                if room.ch in self.rooms:
                    self.rooms[room.ch].sensors = Sensors(
                        temp=room.temp, hum=room.hum, motion=room.motion,
                        fire=room.fire, flame_raw=room.flame_raw)
            # compute immediately so the response reflects the latest state
            now = clock()
            for ch, r in self.rooms.items():
                self._log_changes(ch, r, r.step(now))
            return {"rooms": [{"ch": ch, "fire": int(r.fire), **{d: int(v) for d, v in r.outputs.items()}}
                              for ch, r in self.rooms.items()],
                    "poll_ms": 500}

    def state(self) -> dict:
        with self.lock:
            now = clock()
            t = self.timing
            return {
                "mode": self.mode(),
                "db_ok": self.db.ok,
                "mqtt_ok": self.mqtt.connected,
                "mqtt_host": f"{MQTT_HOST}:{MQTT_PORT}",
                "board_status": self.board_status if self.device_online() else None,
                "running": self.running,
                "fire_enabled": all(r.fire_enabled for r in self.rooms.values()),
                "sim_enabled": self.sim_enabled,
                "device": self.device_info if self.device_online() else None,
                "timing": vars(t),
                "time_scale": TIME_SCALE,
                "rooms": [{**r.snapshot(now), "schedule": self.schedule.get(ch, [])}
                          for ch, r in self.rooms.items()],
                "events": list(self.events)[:60],
                "sim_motion": {str(c): r.force_motion for c, r in self.sim.rooms.items()},
            }


sys_ = System()


def loop():
    last = time.monotonic()
    while True:
        time.sleep(TICK)
        t = time.monotonic()
        try:
            sys_.tick(t - last)
        except Exception:  # noqa: BLE001
            log.exception("tick failed")
        last = t


# ------------------------------------------------------------------ API
app = FastAPI(title="SmartCampus")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def no_cache_pages(request, call_next):
    """Prevent the browser from caching an old copy of the dashboard after any update."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith(".html") or path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.on_event("startup")
def _startup():
    sys_.emit(None, "system", "Backend started" + ("" if sys_.db.ok else " (no database)"))
    threading.Thread(target=loop, daemon=True, name="control-loop").start()
    sys_.mqtt.start()


@app.on_event("shutdown")
def _shutdown():
    sys_.mqtt.stop()


class RoomIn(BaseModel):
    ch: int
    temp: Optional[float] = None
    hum: Optional[float] = None
    motion: bool = False
    fire: bool = False
    flame_raw: Optional[int] = None


class DeviceSync(BaseModel):
    mac: str = ""
    ip: str = ""
    rssi: int = 0
    uptime: int = 0
    fw: str = ""
    rooms: list[RoomIn] = []


class OverrideIn(BaseModel):
    device: str
    value: Optional[bool] = None      # null = set back to auto


class ScheduleIn(BaseModel):
    lectures: list[str]


class FireIn(BaseModel):
    on: bool


class TempIn(BaseModel):
    delta: float


class MotionIn(BaseModel):
    mode: Optional[bool] = None   # null = normal, true = someone inside, false = empty


def _room(ch: int) -> RoomController:
    if ch not in sys_.rooms:
        raise HTTPException(404, "room channel must be 1 or 2")
    return sys_.rooms[ch]


@app.get("/")
def dashboard():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"ok": True, "db": sys_.db.ok, "mode": sys_.mode()}


@app.get("/api/state")
def api_state():
    return sys_.state()


@app.get("/api/history")
def api_history():
    with sys_.lock:
        return {str(ch): list(h) for ch, h in sys_.history.items()}


@app.post("/api/scenario/start")
def api_start():
    sys_.start()
    return sys_.state()


@app.post("/api/scenario/stop")
def api_stop():
    sys_.stop()
    sys_.emit(None, "scenario", "Scenario stopped")
    return sys_.state()


@app.post("/api/rooms/{ch}/override")
def api_override(ch: int, body: OverrideIn):
    r = _room(ch)
    if body.device not in DEVICES:
        raise HTTPException(400, f"device must be one of {DEVICES}")
    with sys_.lock:
        r.set_override(body.device, body.value)
        names = {"tec": "TEC cooler", "fan": "Fans", "light": "Lights",
                 "door": "Door", "buzzer": "Buzzer"}
        if body.value is None:
            txt = "back to auto"
        elif body.device == "door":
            txt = "opened manually" if body.value else "closed manually"
        else:
            txt = "turned on manually" if body.value else "turned off manually"
        sys_.emit(ch, "manual", f"{names[body.device]} {txt}")
        sys_.tick(0)
    return sys_.state()


@app.post("/api/rooms/{ch}/auto")
def api_auto(ch: int):
    r = _room(ch)
    with sys_.lock:
        r.clear_overrides()
        sys_.emit(ch, "manual", "All loads back to auto")
        sys_.tick(0)
    return sys_.state()


@app.post("/api/all-off")
def api_all_off():
    """Emergency button: all loads off and doors closed (manual, until set back to auto)."""
    with sys_.lock:
        # also stop the scenario; otherwise the next step would set door and lights back to Auto and reopen them
        if sys_.running:
            sys_.stop("stopped")
            sys_.emit(None, "scenario", "Scenario stopped by All off")
        for r in sys_.rooms.values():
            for d in DEVICES:
                r.set_override(d, False)
        sys_.emit(None, "manual", "All loads off and doors closed (stays off until Start or a manual press)")
        sys_.tick(0)
    return sys_.state()


class MotionEnabledIn(BaseModel):
    enabled: bool


@app.post("/api/rooms/{ch}/motion-enabled")
def api_motion_enabled(ch: int, body: MotionEnabledIn):
    r = _room(ch)
    with sys_.lock:
        r.motion_enabled = body.enabled
        sys_.emit(ch, "manual", "Motion sensor enabled" if body.enabled else "Motion sensor ignored (no effect on decisions)")
        sys_.tick(0)
    return sys_.state()


class FireEnabledIn(BaseModel):
    enabled: bool


@app.post("/api/fire-enabled")
def api_fire_enabled(body: FireEnabledIn):
    """Enable/disable the fire system in both rooms (backend + board)."""
    with sys_.lock:
        for r in sys_.rooms.values():
            r.fire_enabled = body.enabled
        sys_.emit(None, "fire", "Fire system ON" if body.enabled else "Fire system OFF: flame sensors ignored")
        sys_.tick(0)
        sys_.publish_commands(force=True)
    return sys_.state()


@app.put("/api/rooms/{ch}/schedule")
def api_schedule(ch: int, body: ScheduleIn):
    _room(ch)
    lectures = [s.strip()[:100] for s in body.lectures if s.strip()][:6]
    with sys_.lock:
        sys_.schedule[ch] = lectures
        sys_.db.save_demo_schedule(ch, lectures)
        sys_.emit(ch, "scenario", f"Schedule updated: {len(lectures)} back-to-back lecture(s)")
    return sys_.state()


class SimEnableIn(BaseModel):
    on: bool


@app.post("/api/sim/enable")
def api_sim_enable(body: SimEnableIn):
    """Enable/disable the simulation (virtual board). Only active when the real board is not connected."""
    with sys_.lock:
        sys_.sim_enabled = body.on
        sys_.sim = Simulator()
        for h in sys_.history.values():
            h.clear()
        if not body.on:
            for r in sys_.rooms.values():
                r.sensors = Sensors()
        sys_.emit(None, "system", "Simulation mode ON: all readings are virtual" if body.on
                  else "Simulation mode OFF")
        sys_.tick(0)
    return sys_.state()


@app.post("/api/sim/{ch}/fire")
def api_sim_fire(ch: int, body: FireIn):
    _room(ch)
    if sys_.mode() != "sim":
        raise HTTPException(409, "Simulated fire is only available in simulation mode")
    with sys_.lock:
        sys_.sim.rooms[ch].fire = body.on
        sys_.tick(0)
    return sys_.state()


@app.post("/api/sim/{ch}/temp")
def api_sim_temp(ch: int, body: TempIn):
    _room(ch)
    if sys_.mode() != "sim":
        raise HTTPException(409, "Temperature adjust is only available in simulation mode")
    with sys_.lock:
        sys_.sim.rooms[ch].temp += max(-10, min(10, body.delta))
    return sys_.state()


@app.post("/api/sim/{ch}/motion")
def api_sim_motion(ch: int, body: MotionIn):
    _room(ch)
    if sys_.mode() != "sim":
        raise HTTPException(409, "Simulated motion is only available in simulation mode")
    with sys_.lock:
        sys_.sim.rooms[ch].force_motion = body.mode
        sys_.sim.rooms[ch]._motion_hold = 0
        sys_.tick(0)
    return {**sys_.state(), "sim_motion": {c: r.force_motion for c, r in sys_.sim.rooms.items()}}


@app.post("/api/device/sync")
def api_device_sync(body: DeviceSync):
    return sys_.sync_from_device(body)
