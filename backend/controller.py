"""
منطق التحكم لكل غرفة (من غير أي شبكة أو داتا بيز) — سهل تختبره لوحده.

السيناريو (بعد ما تدوس Start، التوقيتات من جدول settings):
  t = 0        التكييف يتسمح له يشتغل (ثرموستات: يشتغل فوق 25، يطفي عند 21)
  t = 30 ث     الأنوار تنور والباب يتفتح (لمنع الزحام)
  t = 60 ث     المحاضرة تبدأ، مدتها 120 ث
  نهاية المحاضرة: نبص على الجدول
      فيه محاضرة بعدها  -> الباب والأنوار والتكييف يفضلوا شغالين والمحاضرة اللي بعدها تبدأ
      مفيش              -> نستنى 30 ث وبعدين نقفل الباب والأنوار والتكييف
  حريق (في أي وقت): التكييف (TEC + المراوح) يطفي فورًا، الباب يفتح فورًا،
      الأنوار تنور (ولو منورة تفضل زي ما هي)، والبازر بتاع الغرفة يشتغل.

حساس الحركة (RCWL-0516):
  * وقت المحاضرة: لو مفيش حركة دقيقة كاملة، الأنوار والتكييف يطفوا (الباب يفضل
    مفتوح)، وأول ما ترجع حركة يرجعوا يشتغلوا.
  * والغرفة مقفولة (قبل Start أو بعد القفل): أي حركة = تنبيه أمان والأنوار تنور،
    وتطفي بعد 30 ثانية من آخر حركة.
  * لو الحساس فضل يقرا حركة 3 دقايق من غير انقطاع، بيتعتبر معلّق وبيتجاهل لحد
    ما يقرا "لا"، وتقدر تقفل استخدامه خالص من الداشبورد.

التحكم اليدوي: لكل حمل (tec, fan, light, door, buzzer) ممكن تثبّت قيمة
(تشغيل/إيقاف) فوق الأوتوميشن، أو ترجعه "تلقائي". كده تقدر تفصل شريحة
الـ TEC لوحدها وتسيب المراوح شغالة. الحريق بيكسب على اليدوي في كل حاجة
ما عدا البازر (عشان تقدر تسكّته).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

DEVICES = ("tec", "fan", "light", "door", "buzzer")

PHASE_LABELS = {
    "idle": "Standby",
    "precool": "Pre-cooling",
    "opening": "Doors open",
    "lecture": "Lecture",
    "closing": "Closing soon",
    "done": "Closed",
}


@dataclass
class Timing:
    ac_lead: float = 60.0          # التكييف قبل المحاضرة بكام ثانية
    open_after_ac: float = 30.0    # الأنوار والأبواب بعد التكييف بكام ثانية
    lecture: float = 120.0         # مدة المحاضرة
    close_delay: float = 30.0      # الانتظار قبل القفل لو مفيش محاضرة بعدها
    temp_on: float = 25.0          # التكييف يشتغل لو الحرارة أعلى من كده
    temp_off: float = 24.0         # ويطفي أول ما يوصل للدرجة دي
    empty_timeout: float = 60.0    # مفيش حركة المدة دي وقت المحاضرة = الغرفة فاضية
    intruder_hold: float = 30.0    # بعد آخر حركة في غرفة مقفولة، النور يفضل منور المدة دي
    stuck_after: float = 180.0     # حركة من غير انقطاع المدة دي = الحساس غالبًا معلّق


@dataclass
class Sensors:
    temp: Optional[float] = None
    hum: Optional[float] = None
    motion: Optional[bool] = None   # None = no sensor data (no board)
    fire: bool = False
    flame_raw: Optional[int] = None


@dataclass
class RoomController:
    ch: int                                   # قناة الهاردوير 1 أو 2
    name: str
    timing: Timing
    get_lectures: Callable[[], list]          # بترجع جدول محاضرات الغرفة (يتقرا وقت الفحص)
    emit: Callable[[int, str, str], None]     # (ch, kind, message)

    sensors: Sensors = field(default_factory=Sensors)
    overrides: dict = field(default_factory=lambda: {d: None for d in DEVICES})
    phase: str = "idle"
    lecture_idx: int = 0                      # رقم المحاضرة الحالية (1..n)
    t0: float = 0.0
    lec_end: float = 0.0
    close_at: float = 0.0
    cooling: bool = False                     # حالة الثرموستات (hysteresis)
    fire: bool = False
    last_motion: float = 0.0
    empty: bool = False                       # توفير طاقة: محاضرة شغالة ومفيش حركة
    intruder: bool = False                    # حركة والغرفة مقفولة
    closed_at: float = -1e9
    fire_enabled: bool = True                 # نظام الحريق شغال (زرار Fire system في الداشبورد)
    motion_enabled: bool = True               # تقدر تقفل استخدام الحساس من الداشبورد
    high_since: Optional[float] = None
    stuck: bool = False                       # الحساس معلّق على "فيه حركة"
    outputs: dict = field(default_factory=lambda: {d: False for d in DEVICES})

    # ------------------------------------------------------------ السيناريو
    def start(self, now: float) -> None:
        self.t0 = now
        self.phase = "precool"
        self.lecture_idx = 0
        self.cooling = False
        self.empty = False
        if any(v is not None for v in self.overrides.values()):
            self.clear_overrides()
            self.emit(self.ch, "manual", "Start: manual settings cleared, all loads follow the scenario")
        self.emit(self.ch, "scenario", "Scenario started: AC enabled 1 min before the lecture")

    def stop(self) -> None:
        if self.phase != "idle":
            self.emit(self.ch, "scenario", "Scenario stopped manually")
        self.phase = "idle"
        self.lecture_idx = 0
        self.cooling = False

    def next_event_at(self) -> Optional[float]:
        t = self.timing
        return {
            "precool": self.t0 + t.open_after_ac,
            "opening": self.t0 + t.ac_lead,
            "lecture": self.lec_end,
            "closing": self.close_at,
        }.get(self.phase)

    def _advance(self, now: float) -> None:
        t = self.timing
        # while: لو التيك اتأخر، نعدي كل المراحل اللي فاتت بالترتيب
        for _ in range(20):
            if self.phase == "precool" and now >= self.t0 + t.open_after_ac:
                self.phase = "opening"
                self._release()
                self.emit(self.ch, "door", "Lights on and door opened (30 s before the lecture)")
            elif self.phase == "opening" and now >= self.t0 + t.ac_lead:
                self.phase = "lecture"
                self._release()
                self.lecture_idx = 1
                self.last_motion = max(self.last_motion, self.t0 + t.ac_lead)
                self.lec_end = self.t0 + t.ac_lead + t.lecture
                self._announce_lecture()
            elif self.phase == "lecture" and now >= self.lec_end:
                lectures = self.get_lectures() or []
                self.emit(self.ch, "scenario", f"Lecture {self.lecture_idx} ended, checking the schedule")
                if self.lecture_idx < len(lectures):
                    self.lecture_idx += 1
                    self.lec_end += t.lecture
                    self.emit(self.ch, "scenario", "Another lecture follows: door, lights and AC stay on")
                    self._announce_lecture()
                else:
                    self.phase = "closing"
                    self._release()
                    self.close_at = self.lec_end + t.close_delay
                    self.emit(self.ch, "scenario", f"No lecture after this: closing in {int(t.close_delay)} s")
            elif self.phase == "closing" and now >= self.close_at:
                self.phase = "done"
                self._release()
                self.closed_at = now
                self.cooling = False
                self.emit(self.ch, "door", "Door closed, lights and AC off")
            else:
                return

    def _release(self) -> None:
        """At each scenario step the door and lights go back to Auto, so a manual
        open/close holds only until the scenario moves on."""
        held = [d for d in ("light", "door") if self.overrides[d] is not None]
        for d in held:
            self.overrides[d] = None
        if held:
            self.emit(self.ch, "manual", " and ".join("Lights" if d == "light" else "Door" for d in held)
                      + " back to Auto for the next scenario step")

    def _announce_lecture(self) -> None:
        lectures = self.get_lectures() or []
        name = lectures[self.lecture_idx - 1] if self.lecture_idx <= len(lectures) else ""
        self.emit(self.ch, "scenario", f"Lecture {self.lecture_idx} started" + (f": {name}" if name else ""))

    # ------------------------------------------------------------ الحساب
    def ac_window(self) -> bool:
        return self.phase in ("precool", "opening", "lecture", "closing")

    def _motion_rules(self, now: float) -> None:
        t = self.timing
        raw = self.sensors.motion
        # كشف الحساس المعلّق: بيقرا حركة من غير انقطاع مدة طويلة
        if raw:
            if self.high_since is None:
                self.high_since = now
        else:
            self.high_since = None
            if self.stuck:
                self.stuck = False
                self.emit(self.ch, "motion", "Motion sensor back to normal readings")
        if raw and not self.stuck and now - self.high_since >= t.stuck_after:
            self.stuck = True
            self.emit(self.ch, "motion", f"Motion sensor stuck HIGH for {int(t.stuck_after)} s: "
                                         "likely a false reading, ignored until it reads LOW")
        # No reading at all (no board): motion rules stay off, the scenario runs as planned
        usable = self.motion_enabled and not self.stuck and raw is not None
        motion = bool(raw) and usable
        if motion:
            self.last_motion = now
        quiet = now - self.last_motion

        # 1) توفير طاقة وقت المحاضرة (بس لو الحساس شغال وموثوق)
        if self.phase == "lecture" and not self.fire and usable:
            if not self.empty and quiet >= t.empty_timeout:
                self.empty = True
                self.emit(self.ch, "motion", f"No motion for {int(t.empty_timeout)} s: lights and AC off to save energy (door stays open)")
            elif self.empty and motion:
                self.empty = False
                self.emit(self.ch, "motion", "Motion detected again: lights and AC back on")
        elif self.empty:
            self.empty = False

        # 2) تنبيه أمان والغرفة مقفولة
        # مهلة 10 ثواني بعد القفل عشان آخر ناس خارجين ميعملوش إنذار
        closed = self.phase == "idle" or (self.phase == "done" and now - self.closed_at > 10)
        if closed and motion and not self.intruder:
            self.intruder = True
            self.emit(self.ch, "security", "Security alert: motion in a closed room, lights on")
        elif self.intruder and (not closed or not usable or quiet >= t.intruder_hold):
            self.intruder = False
            if closed:
                self.emit(self.ch, "security", "Security alert cleared: lights off")

    def auto_outputs(self) -> dict:
        t = self.timing
        if not self.ac_window() or (self.sensors.fire and self.fire_enabled) or self.empty:
            self.cooling = False
            self.blind = False
        elif self.sensors.temp is None:
            # No temperature reading (no board / no DHT): run the AC on the schedule alone
            if not self.cooling:
                self.cooling = True
                self.blind = True
                self.emit(self.ch, "ac", "No temperature reading: AC (TEC + fans) on for the scenario")
        else:
            if getattr(self, "blind", False):
                # first real reading after running blind: decide from scratch
                self.blind = False
                if self.cooling and self.sensors.temp <= t.temp_on:
                    self.cooling = False
                    self.emit(self.ch, "ac", f"Temperature {self.sensors.temp:.1f}°C is not above {t.temp_on:g}°C: AC off")
            if not self.cooling and self.sensors.temp > t.temp_on:
                self.cooling = True
                self.emit(self.ch, "ac", f"Temperature {self.sensors.temp:.1f}°C above {t.temp_on:g}°C: AC on")
            elif self.cooling and self.sensors.temp <= t.temp_off:
                self.cooling = False
                self.emit(self.ch, "ac", f"Temperature reached {self.sensors.temp:.1f}°C: AC off")
        room_open = self.phase in ("opening", "lecture", "closing")
        return {"tec": self.cooling, "fan": self.cooling,
                "light": (room_open and not self.empty) or self.intruder,
                "door": room_open, "buzzer": False}

    def step(self, now: float) -> dict:
        self._advance(now)
        self._motion_rules(now)
        auto = self.auto_outputs()
        out = {d: (self.overrides[d] if self.overrides[d] is not None else auto[d]) for d in DEVICES}
        # TEC and fans are one AC unit: in Auto both follow the same cooling flag.
        # A Peltier must never run without its fans, so fans off also means TEC off.
        # (Fans on with TEC off stays allowed: the manual "TEC off, keep fans on".)
        if out["tec"] and not out["fan"]:
            out["tec"] = False

        sensor_fire = self.sensors.fire and self.fire_enabled
        if sensor_fire and not self.fire:
            self.emit(self.ch, "fire", "FIRE: AC off, door open, lights on, buzzer on")
        elif not sensor_fire and self.fire:
            self.emit(self.ch, "fire", "Fire cleared: room back to normal")
        self.fire = sensor_fire

        if self.fire:
            out.update(tec=False, fan=False, door=True, light=True)
            out["buzzer"] = True   # the board keeps the alarm on for the whole fire anyway

        self.outputs = out
        return out

    # ------------------------------------------------------------ اليدوي
    def set_override(self, device: str, value: Optional[bool]) -> None:
        if device not in DEVICES:
            raise ValueError(device)
        self.overrides[device] = value
        # TEC on needs the fans: switching the TEC on manually switches the fans on too,
        # and switching the fans off manually switches the TEC off too.
        if device == "tec" and value is True:
            self.overrides["fan"] = True
        if device == "fan" and value is False:
            self.overrides["tec"] = False
        # Back to Auto on either part of the AC puts both back on Auto, so they run together
        if value is None and device in ("tec", "fan"):
            self.overrides["tec"] = self.overrides["fan"] = None

    def clear_overrides(self) -> None:
        for d in DEVICES:
            self.overrides[d] = None

    def snapshot(self, now: float) -> dict:
        nxt = self.next_event_at()
        return {
            "ch": self.ch,
            "name": self.name,
            "phase": self.phase,
            "phase_label": PHASE_LABELS[self.phase],
            "lecture_idx": self.lecture_idx,
            "elapsed": (None if self.phase == "idle" else
                        round((self.closed_at if self.phase == "done" else now) - self.t0, 1)),
            "next_in": round(max(0.0, nxt - now), 1) if nxt else None,
            "cooling_auto": self.cooling,
            "empty": self.empty,
            "intruder": self.intruder,
            "motion_enabled": self.motion_enabled,
            "motion_stuck": self.stuck,
            "fire": self.fire,
            "sensors": vars(self.sensors).copy(),
            "outputs": dict(self.outputs),
            "overrides": dict(self.overrides),
        }
