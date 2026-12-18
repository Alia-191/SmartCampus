"""
MQTT link between the backend and the ESP32-S3 (through Mosquitto).

Topics (room_id = hardware channel: 1 = Classroom, 2 = Hall 1):
  smartcampus/classroom/<room_id>/sensor   board -> backend   every 1 s + on change
      {"room_id":1,"mac":"..","temperature":24.1,"humidity":55.0,
       "motion_detected":false,"flame_detected":false,"flame_raw":3900}
  smartcampus/classroom/<room_id>/status   board -> backend   retained, relay states actually applied
      {"tec":"ON","fan":"ON","light":"ON","door":"OPEN","buzzer":"OFF","fire":false,"ac":"ON"}
  smartcampus/classroom/<room_id>/command  backend -> board   on change + every 1 s
      {"tec":1,"fan":1,"light":1,"door":1,"buzzer":0,"fire":0}
      (the board also accepts the old single form {"target":"light","action":"ON"})
  smartcampus/device/status                board, retained + Last Will
      {"online":true,"ip":"..","mac":"..","rssi":-60,"fw":".."}  /  {"online":false}
"""
from __future__ import annotations

import json
import os
import uuid
import logging
import threading
from typing import Callable, Optional

import paho.mqtt.client as mqtt

log = logging.getLogger("smartcampus.mqtt")
BASE = "smartcampus/classroom"
DEVICE_TOPIC = "smartcampus/device/status"


class MqttLink:
    def __init__(self, host: str, port: int,
                 on_sensor: Callable[[int, dict], None],
                 on_status: Callable[[int, dict], None],
                 on_device: Callable[[dict], None]):
        self.host, self.port = host, port
        self.on_sensor, self.on_status, self.on_device = on_sensor, on_status, on_device
        self.connected = False
        self._lock = threading.Lock()
        # client id must be unique: if two share a name, Mosquitto keeps kicking one of them off
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"smartcampus-backend-{os.getpid()}-{uuid.uuid4().hex[:6]}")
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)

    def start(self) -> None:
        try:
            self.client.connect_async(self.host, self.port, keepalive=15)
        except Exception as e:  # keeps retrying on its own
            log.warning("MQTT connect error: %s", e)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.loop_stop()
        try:
            self.client.disconnect()
        except Exception:
            pass

    # ------------------------------------------------------------ callbacks
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            log.warning("MQTT broker refused the connection: %s", reason_code)
            return
        self.connected = True
        log.info("MQTT connected to %s:%s", self.host, self.port)
        client.subscribe([(f"{BASE}/+/sensor", 0), (f"{BASE}/+/status", 0), (DEVICE_TOPIC, 0)])

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        if self.connected:
            log.warning("MQTT disconnected (%s), retrying... "
                        "(if this repeats every few seconds, another backend or client is using the same id: "
                        "close the other backend windows)", reason_code)
        self.connected = False

    def _on_message(self, client, userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8") or "{}")
        except Exception:
            log.warning("Bad JSON on %s", msg.topic)
            return
        try:
            if msg.topic == DEVICE_TOPIC:
                self.on_device(data if isinstance(data, dict) else {})
                return
            parts = msg.topic.split("/")
            if len(parts) != 4:
                return
            ch = int(parts[2])
            if parts[3] == "sensor":
                self.on_sensor(ch, data)
            elif parts[3] == "status":
                self.on_status(ch, data)
        except Exception:
            log.exception("MQTT message %s failed", msg.topic)

    # ------------------------------------------------------------ publish
    def send_command(self, ch: int, outputs: dict, fire: bool, fire_enabled: bool = True) -> None:
        if not self.connected:
            return
        payload = {d: int(bool(v)) for d, v in outputs.items()}
        payload["fire"] = int(bool(fire))
        payload["fire_enabled"] = int(bool(fire_enabled))
        self.client.publish(f"{BASE}/{ch}/command", json.dumps(payload, separators=(",", ":")), qos=0)


def as_bool(v) -> Optional[bool]:
    """Accepts true/false, 1/0, "ON"/"OFF", "OPEN"/"CLOSED"."""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().upper() in ("1", "ON", "TRUE", "OPEN", "UNLOCK", "YES")


def as_num(v) -> Optional[float]:
    try:
        f = float(v)
        return None if f != f else f   # NaN -> None
    except (TypeError, ValueError):
        return None
