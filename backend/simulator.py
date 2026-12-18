"""
Virtual board: used when the ESP32 is not connected, so the whole scenario can be tested
on the laptop. It does what the real board does: reads commands and returns
temperature/humidity/motion/flame. Temperature uses a simple model:
  * TEC + fans together cool quickly
  * TEC without fans cools weakly (cold air is not distributed)
  * fans alone only circulate the air
  * people in a lecture heat the room, and the room drifts toward the outside temperature
"""
from __future__ import annotations

import random


class SimRoom:
    def __init__(self, temp: float):
        self.temp = temp
        self.hum = 55.0
        self.motion = False
        self.fire = False
        self._motion_hold = 0.0
        self.force_motion = None   # None = normal, True = someone inside, False = hall is empty

    def step(self, dt: float, out: dict, occupied: bool, ambient: float) -> None:
        cool = 0.0
        if out.get("tec") and out.get("fan"):
            cool = 0.16
        elif out.get("tec"):
            cool = 0.04
        elif out.get("fan"):
            cool = 0.01
        heat = 0.004 * (ambient - self.temp) + (0.03 if occupied else 0.0)
        if self.fire:
            heat += 0.25
        self.temp += (heat - cool) * dt + random.uniform(-0.01, 0.01)
        self.temp = max(12.0, min(60.0, self.temp))
        self.hum += ((48.0 if out.get("tec") else 58.0) - self.hum) * 0.01 * dt

        # motion: during a lecture people move around; with the door open people come and go
        self._motion_hold -= dt
        if self._motion_hold <= 0:
            p = 0.85 if occupied else (0.35 if out.get("door") else 0.0)
            self.motion = random.random() < p
            self._motion_hold = random.uniform(1.0, 3.0)
        if self.force_motion is not None:
            self.motion = self.force_motion

    def sensors(self) -> dict:
        return {"temp": round(self.temp, 1), "hum": round(self.hum, 1), "motion": self.motion,
                "fire": self.fire, "flame_raw": 900 if self.fire else 4000}


class Simulator:
    def __init__(self, ambient: float = 31.0):
        self.ambient = ambient
        self.rooms = {1: SimRoom(28.5), 2: SimRoom(27.0)}

    def reset(self) -> None:
        self.rooms[1].temp, self.rooms[2].temp = 28.5, 27.0
