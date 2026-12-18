"""
Database layer. Writes happen in a separate thread so that if PostgreSQL is down or slow,
room control doesn't stall. If the database is unavailable, the system continues with default values
and retries the connection every 10 seconds.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from typing import Any, Optional

import psycopg2

log = logging.getLogger("smartcampus.db")


class Database:
    def __init__(self, config: dict):
        self.config = config
        self.ok = False
        self._q: "queue.Queue[tuple[str, tuple]]" = queue.Queue(maxsize=5000)
        self._conn = None
        self.room_ids: dict[int, int] = {}     # hw_channel -> room_id
        self.device_ids: dict[int, int] = {}   # hw_channel -> device_id
        threading.Thread(target=self._writer, daemon=True, name="db-writer").start()

    # ------------------------------------------------------------ Connection
    def _connect(self):
        if self._conn is not None and not self._conn.closed:
            return self._conn
        self._conn = psycopg2.connect(connect_timeout=3, **self.config)
        self._conn.autocommit = True
        if not self.ok:
            log.info("PostgreSQL connected")
        self.ok = True
        return self._conn

    def _fail(self, err: Exception):
        if self.ok:
            log.warning("PostgreSQL error, running without DB: %s", err)
        self.ok = False
        try:
            if self._conn:
                self._conn.close()
        except Exception:
            pass
        self._conn = None

    def query(self, sql: str, params: tuple = ()) -> list[tuple]:
        """Synchronous read (used at startup and in the endpoints)."""
        try:
            with self._connect().cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []
        except Exception as e:  # noqa: BLE001
            self._fail(e)
            return []

    def execute(self, sql: str, params: tuple = ()) -> None:
        """Background write."""
        try:
            self._q.put_nowait((sql, params))
        except queue.Full:
            pass

    def _writer(self):
        while True:
            sql, params = self._q.get()
            for attempt in range(2):
                try:
                    with self._connect().cursor() as cur:
                        cur.execute(sql, params)
                    break
                except Exception as e:  # noqa: BLE001
                    self._fail(e)
                    if attempt == 0:
                        time.sleep(0.2)
            if not self.ok:
                # database is down: drain the queue and wait before the next attempt
                while not self._q.empty():
                    try:
                        self._q.get_nowait()
                    except queue.Empty:
                        break
                time.sleep(10)

    # ------------------------------------------------------------ Startup reads
    def load_rooms(self) -> dict[int, str]:
        rows = self.query("SELECT r.hw_channel, r.room_id, r.room_name, "
                          "(SELECT MIN(device_id) FROM iot_devices d WHERE d.room_id = r.room_id) "
                          "FROM rooms r WHERE r.hw_channel IS NOT NULL")
        names = {}
        for ch, room_id, name, dev in rows:
            self.room_ids[ch] = room_id
            if dev:
                self.device_ids[ch] = dev
            names[ch] = name
        return names

    def load_settings(self) -> dict[str, str]:
        return {k: v for k, v in self.query("SELECT key, value FROM settings")}

    def load_demo_schedule(self) -> dict[int, list[str]]:
        rows = self.query("SELECT r.hw_channel, s.course_name FROM demo_schedule s "
                          "JOIN rooms r ON r.room_id = s.room_id "
                          "WHERE r.hw_channel IS NOT NULL ORDER BY r.hw_channel, s.lecture_order")
        out: dict[int, list[str]] = {}
        for ch, course in rows:
            out.setdefault(ch, []).append(course)
        return out

    def save_demo_schedule(self, ch: int, lectures: list[str]) -> None:
        rid = self.room_ids.get(ch)
        if not rid:
            return
        self.execute("DELETE FROM demo_schedule WHERE room_id = %s", (rid,))
        for i, name in enumerate(lectures, 1):
            self.execute("INSERT INTO demo_schedule (room_id, lecture_order, course_name, instructor_id) "
                         "VALUES (%s, %s, %s, (SELECT MIN(instructor_id) FROM instructors))",
                         (rid, i, name))

    def recent_events(self, limit: int = 60) -> list[dict]:
        rows = self.query("SELECT e.created_at, r.hw_channel, e.kind, e.message FROM events e "
                          "LEFT JOIN rooms r ON r.room_id = e.room_id "
                          "ORDER BY e.event_id DESC LIMIT %s", (limit,))
        return [{"ts": ts.timestamp(), "ch": ch, "kind": k, "msg": m} for ts, ch, k, m in rows]

    # ------------------------------------------------------------ Writes
    def start_run(self, mode: str) -> Optional[int]:
        rows = self.query("INSERT INTO scenario_runs (mode) VALUES (%s) RETURNING run_id", (mode,))
        return rows[0][0] if rows else None

    def end_run(self, run_id: Optional[int], status: str) -> None:
        if run_id:
            self.execute("UPDATE scenario_runs SET ended_at = now(), status = %s WHERE run_id = %s",
                         (status, run_id))

    def event(self, ch: Optional[int], kind: str, msg: str, run_id: Optional[int]) -> None:
        self.execute("INSERT INTO events (room_id, run_id, kind, message) VALUES (%s, %s, %s, %s)",
                     (self.room_ids.get(ch) if ch else None, run_id, kind, msg))

    def command(self, ch: int, target: str, action: str, reason: str, source: str) -> None:
        rid, dev = self.room_ids.get(ch), self.device_ids.get(ch)
        if rid and dev:
            self.execute("INSERT INTO device_commands (room_id, device_id, target, action, reason, source) "
                         "VALUES (%s, %s, %s, %s, %s, %s)", (rid, dev, target, action, reason[:100], source))

    def reading(self, ch: int, s: dict, source: str) -> None:
        rid, dev = self.room_ids.get(ch), self.device_ids.get(ch)
        if rid and dev:
            self.execute("INSERT INTO sensor_readings (device_id, room_id, temperature, humidity, "
                         "motion_detected, flame_detected, flame_raw, source) "
                         "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                         (dev, rid, s.get("temp"), s.get("hum"), s.get("motion"), s.get("fire"),
                          s.get("flame_raw"), source))

    def status(self, ch: int, snap: dict) -> None:
        rid = self.room_ids.get(ch)
        if not rid:
            return
        o = snap["outputs"]
        self.execute(
            "INSERT INTO device_status (room_id, light_state, ac_state, received_at, tec_on, fan_on, "
            "light_on, door_open, buzzer_on, fire, phase, overrides) "
            "VALUES (%s, %s, %s, now(), %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (room_id) DO UPDATE SET light_state = EXCLUDED.light_state, "
            "ac_state = EXCLUDED.ac_state, received_at = now(), tec_on = EXCLUDED.tec_on, "
            "fan_on = EXCLUDED.fan_on, light_on = EXCLUDED.light_on, door_open = EXCLUDED.door_open, "
            "buzzer_on = EXCLUDED.buzzer_on, fire = EXCLUDED.fire, phase = EXCLUDED.phase, "
            "overrides = EXCLUDED.overrides",
            (rid, "ON" if o["light"] else "OFF", "ON" if (o["tec"] or o["fan"]) else "OFF",
             o["tec"], o["fan"], o["light"], o["door"], o["buzzer"], snap["fire"], snap["phase"],
             json.dumps(snap["overrides"])))

    def fire_alert(self, ch: int, started: bool) -> None:
        rid, dev = self.room_ids.get(ch), self.device_ids.get(ch)
        if not (rid and dev):
            return
        if started:
            self.execute("INSERT INTO fire_alert (room_id, device_id) VALUES (%s, %s)", (rid, dev))
        else:
            self.execute("UPDATE fire_alert SET status = 'RESOLVED', resolved_at = now() "
                         "WHERE room_id = %s AND status = 'ACTIVE'", (rid,))

    def device_seen(self, online: bool) -> None:
        self.execute("UPDATE iot_devices SET status = %s, last_seen = CASE WHEN %s THEN now() ELSE last_seen END "
                     "WHERE device_id = ANY(%s)", ("online" if online else "offline", online,
                                                    list(self.device_ids.values()) or [0]))


def as_float(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default
