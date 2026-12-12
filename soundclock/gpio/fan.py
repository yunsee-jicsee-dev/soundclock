"""CPU 온도로 팬 핀을 켜고 끈다 (히스테리시스). pwm 팬은 on_c 50% → on_c+15 100%."""
from __future__ import annotations

from pathlib import Path

THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")
EVERY_S = 2.0
MODES = ("auto", "on", "off")


def read_cpu_temp(path: Path = THERMAL) -> float | None:
    try:
        return int(path.read_text().strip()) / 1000.0
    except (OSError, ValueError):
        return None


class FanService:
    def __init__(self, gpio, fan_cfg, mode: str = "auto", read_temp=read_cpu_temp):
        self.gpio = gpio
        self.cfg = fan_cfg
        self.mode = mode if mode in MODES else "auto"
        self.read_temp = read_temp
        self.temp: float | None = None
        self.want_on = False
        self._next = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.pin) and self.gpio is not None and self.cfg.pin in self.gpio.pins

    def set_mode(self, mode: str, now: float) -> None:
        self.mode = mode
        self._next = 0.0
        self.tick(now)

    def duty(self, temp: float) -> float:
        span = 15.0
        return max(0.5, min(1.0, 0.5 + 0.5 * (temp - self.cfg.on_c) / span))

    def tick(self, now: float) -> None:
        if not self.enabled or now < self._next:
            return
        self._next = now + EVERY_S
        self.temp = self.read_temp()
        pwm = self.gpio.spec(self.cfg.pin).mode == "pwm"
        if self.mode == "on":
            self.want_on, value = True, "on" if not pwm else "100%"
        elif self.mode == "off":
            self.want_on, value = False, "off"
        else:
            t = self.temp
            if t is None:
                return
            if t >= self.cfg.on_c:
                self.want_on = True
            elif t <= self.cfg.off_c:
                self.want_on = False
            if not self.want_on:
                value = "off"
            elif pwm:
                value = f"{round(self.duty(t) * 100)}%"
            else:
                value = "on"
        self.gpio.set(self.cfg.pin, value, "fan", now)
