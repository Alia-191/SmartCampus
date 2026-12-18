"""
بورد وهمية: بتستخدم لما الـ ESP32 مش متوصل، عشان تقدر تجرب السيناريو كله
على اللابتوب. بتعمل نفس اللي البورد الحقيقية بتعمله: بتقرا الأوامر وبترجع
حرارة/رطوبة/حركة/لهب. الحرارة بتتحسب بموديل بسيط:
  * الـ TEC + المراوح مع بعض بيبردوا بسرعة
  * TEC من غير مراوح تبريده ضعيف (الهوا البارد مش بيتوزع)
  * المراوح لوحدها تقلب الهوا بس
  * الناس في المحاضرة بيسخنوا الغرفة، والغرفة بتميل لحرارة الجو برا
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
        self.force_motion = None   # None = طبيعي، True = حد جوه، False = القاعة فاضية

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

        # حركة: في المحاضرة فيه ناس بيتحركوا، والباب مفتوح فيه دخول وخروج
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
