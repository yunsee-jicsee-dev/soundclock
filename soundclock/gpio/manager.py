"""등록한 핀을 열고, 값을 바꾸고, 바뀔 때마다 사건(PinEvent)을 낸다.

- set()은 어느 스레드에서 불러도 된다 (LCD·소켓·서비스).
- 입력 가장자리는 백엔드 스레드에서 대기열에 넣기만 하고, tick()(서비스 스레드, 20Hz)이
  사건으로 바꾼다. 그래서 통계·기록은 한 스레드에서만 돈다.
- count 핀은 펄스마다가 아니라 1초 합계로 사건(kind="pulse")을 낸다.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .spec import GpioConfig, PinSpec, parse_value, value_ok

FOLLOW_PAUSE_S = 30.0
REPEAT_DELAY_S = 0.5
REPEAT_EVERY_S = 0.15
BUTTON_CMDS = {"up": "up", "down": "down", "left": "left", "right": "right", "ok": "enter", "back": "back"}

SOURCES = ("lcd", "note", "melody", "clap", "knock", "morse", "button", "schedule", "scene",
           "terminal", "follow", "fan", "blink", "play", "alarm", "auto_off", "zero", "external", "net",
           "start", "end", "mqtt")


@dataclass
class PinEvent:
    name: str
    old: str
    new: str
    source: str
    mono: float
    wall: float
    kind: str = "change"         # change · pulse
    on_before: bool = False
    on_after: bool = False
    duty: float = 0.0            # 바뀐 뒤 출력 비율 (pwm 0~1, 디지털 0/1)
    count: int = 0               # kind="pulse"일 때 그 1초의 펄스 수


class _Pin:
    def __init__(self, spec: PinSpec, now: float):
        self.spec = spec
        self.dev = None
        self.error = ""
        self.level = 1.0 if (spec.initial and spec.is_output and spec.mode != "servo") else 0.0
        self.angle: float | None = None
        self.last_on_level = 1.0
        self.since = now
        self.last_source = "start"
        self.last_wall = 0.0
        self.pulse_until: float | None = None
        self.pulse_restore = 0.0
        self.pulse_source = ""
        self.quiet_from: tuple[str, bool] | None = None
        self.follow_pause_until = 0.0
        self.warned = False
        self.edges: deque = deque(maxlen=4096)    # count 핀: 가장자리 monotonic
        self.total = 0
        self.sec_pending = 0
        self.sec_counts: deque = deque(maxlen=60)

    @property
    def on(self) -> bool:
        if self.spec.mode == "servo":
            return self.angle is not None
        return self.level > 0.0

    def text(self) -> str:
        m = self.spec.mode
        if m == "servo":
            return "-" if self.angle is None else f"{self.angle:.0f}°"
        if m == "pwm":
            return f"{round(self.level * 100)}%"
        return "1" if self.level > 0 else "0"


# 장치에 닿는 칸 (이것이 바뀌면 장치를 닫고 다시 연다)
_DEVICE_FIELDS = ("pin", "mode", "active_high", "initial", "pull", "bounce_ms", "passive", "min_us", "max_us",
                  "edge")


def _same_device(a: PinSpec, b: PinSpec) -> bool:
    return all(getattr(a, f) == getattr(b, f) for f in _DEVICE_FIELDS)


class GpioManager:
    def __init__(self, cfg: GpioConfig, backend, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time,
                 on_event: Callable[[PinEvent], None] | None = None,
                 on_button: Callable[[str], None] | None = None,
                 on_notice: Callable[[str, str], None] | None = None):
        self.cfg = cfg
        self.backend = backend
        self.error = backend.error
        self.clock, self.wall = clock, wall
        self.on_event = on_event or (lambda ev: None)
        self.on_button = on_button or (lambda cmd: None)
        self.on_notice = on_notice or (lambda name, what: None)
        self._lock = threading.RLock()
        self._inputs: deque = deque()
        self._buttons: deque = deque()
        self._held: dict[str, tuple[float, float]] = {}   # 역할 → (누른 시각, 다음 반복 시각)
        self._button_devs = []
        self._next_sec = None
        now, w = clock(), wall()
        self.pins: dict[str, _Pin] = {}
        for spec in cfg.pins:
            self.pins[spec.name] = self._open_pin(spec, now, w)
        self._open_buttons(cfg.buttons)
        for p in self.pins.values():
            if p.dev is not None:
                self.on_event(PinEvent(p.spec.name, "-", p.text(), "start", now, w,
                                       on_after=p.on, duty=self._duty(p)))

    def _open_pin(self, spec: PinSpec, now: float, w: float) -> _Pin:
        p = _Pin(spec, now)
        try:
            p.dev = self.backend.open(spec, self._edge_cb(spec.name))
        except Exception as e:
            p.error = str(e).splitlines()[0][:40] if str(e) else type(e).__name__
            return p
        if spec.mode in ("in", "count"):
            try:
                p.level = 1.0 if p.dev.read() else 0.0
            except Exception:
                pass
        p.last_wall = w
        return p

    def _open_buttons(self, buttons) -> None:
        for role, pin in buttons.pins().items():
            try:
                self._button_devs.append(self.backend.open_button(pin, buttons.pull, self._button_cb(role)))
            except Exception:
                pass

    def _close_buttons(self) -> None:
        for d in self._button_devs:
            try:
                d.close()
            except Exception:
                pass
        self._button_devs = []
        self._held.clear()

    # ── 다시 설정 (LCD에서 핀을 더하거나 고치거나 지울 때) ──
    def reconfigure(self, cfg: GpioConfig, source: str = "lcd") -> None:
        """핀 목록을 새 설정으로 맞춘다. 장치에 닿는 칸이 그대로면 장치를 다시 열지 않는다."""
        now, w = self.clock(), self.wall()
        events: list[PinEvent] = []
        new_specs = {s.name: s for s in cfg.pins}
        with self._lock:
            for name, p in list(self.pins.items()):
                ns = new_specs.get(name)
                if ns is not None and _same_device(p.spec, ns):
                    p.spec = ns
                    continue
                if p.dev is not None:
                    if p.spec.is_output and p.on and p.spec.mode != "servo":
                        try:
                            events += self._apply(p, 0.0, None, source, now)
                        except Exception:
                            pass
                    try:
                        p.dev.close()
                    except Exception:
                        pass
                    p.dev = None
                del self.pins[name]
            # 이전 핀을 다 닫은 뒤에 새 핀을 연다 (같은 번호를 다른 이름이 쓸 수 있게)
            pins: dict[str, _Pin] = {}
            for spec in cfg.pins:
                p = self.pins.get(spec.name)
                if p is None:
                    p = self._open_pin(spec, now, w)
                    if p.dev is not None:
                        events.append(PinEvent(spec.name, "-", p.text(), source, now, w,
                                               on_after=p.on, duty=self._duty(p)))
                pins[spec.name] = p
            self.pins = pins
            if cfg.buttons != self.cfg.buttons:
                self._close_buttons()
                self._open_buttons(cfg.buttons)
            self.cfg = cfg
        self._emit(events)

    # ── 읽기 ──
    @property
    def names(self) -> list[str]:
        return list(self.pins)

    def spec(self, name: str) -> PinSpec | None:
        p = self.pins.get(name)
        return p.spec if p else None

    def value(self, name: str) -> str:
        with self._lock:
            return self.pins[name].text()

    def is_on(self, name: str) -> bool:
        with self._lock:
            return self.pins[name].on

    def level(self, name: str) -> float:
        with self._lock:
            return self.pins[name].level

    def state_value(self, name: str) -> str:
        """지금 상태를 그대로 다시 만드는 값 말 (연결 되돌리기용). 잠깐 켜기 중이면 끝난 뒤 값."""
        with self._lock:
            p = self.pins[name]
            lvl = p.pulse_restore if p.pulse_until is not None else p.level
            if p.spec.mode == "servo":
                return "off" if p.angle is None else f"{int(round(p.angle))}deg"
            if p.spec.mode == "pwm":
                return f"{int(round(lvl * 100))}%"
            return "on" if lvl > 0 else "off"

    def on_since(self, name: str) -> float:
        with self._lock:
            return self.pins[name].since

    def last_change(self, name: str) -> tuple[str, float]:
        with self._lock:
            p = self.pins[name]
            return p.last_source, p.last_wall

    def pin_error(self, name: str) -> str:
        p = self.pins[name]
        return p.error or getattr(p.dev, "remote_error", "")

    def is_remote(self, name: str) -> bool:
        """제로 핀인지 (장치가 다른 기기에 있다)."""
        p = self.pins.get(name)
        return p is not None and bool(getattr(p.dev, "remote", False))

    def remote_online(self, name: str) -> bool:
        """제로 핀이면 지금 제로와 붙어 있는지 (Pi 4 핀은 늘 True)."""
        p = self.pins.get(name)
        if p is None or not getattr(p.dev, "remote", False):
            return True
        return bool(p.dev.online)

    def pulse_info(self, name: str) -> tuple[float, float, int]:
        """count 핀: (지금 Hz — 1초 창, 1분 평균 Hz, 처음부터 합계)."""
        now = self.clock()
        with self._lock:
            p = self.pins[name]
            hz = sum(1 for t in p.edges if now - t <= 1.0)
            secs = list(p.sec_counts)
            avg = sum(secs) / len(secs) if secs else float(hz)
            return float(hz), avg, p.total

    # ── 바꾸기 ──
    def set(self, name: str, value: str, source: str, now: float | None = None,
            quiet: bool = False) -> str | None:
        """값을 바꾼다. 문제가 있으면 사람이 읽을 문장을, 없으면 None."""
        p = self.pins.get(name)
        if p is None:
            return f"'{name}' 핀이 없어요"
        if not p.spec.is_output:
            return "입력 핀은 바꿀 수 없어요"
        if p.dev is None:
            return f"핀을 열지 못했어요 ({p.error})"
        try:
            kind, arg = parse_value(value)
        except ValueError:
            return f"모르는 값이에요: {value}"
        if not value_ok(p.spec.mode, kind):
            return f"{p.spec.mode} 핀에는 '{value}'를 쓸 수 없어요"
        now = self.clock() if now is None else now
        events = []
        with self._lock:
            if source not in ("follow", "fan", "start") and p.spec.follow:
                p.follow_pause_until = now + FOLLOW_PAUSE_S
            if kind == "pulse":
                if p.pulse_until is None:
                    p.pulse_restore = p.level
                p.pulse_until = now + arg / 1000.0
                p.pulse_source = source
                events += self._apply(p, 1.0, None, source, now)
            else:
                p.pulse_until = None
                if p.spec.mode == "servo":
                    angle = None if kind == "off" else (arg if kind == "deg" else -90.0 + 180.0 * arg)
                    events += self._apply(p, p.level, angle, source, now)
                else:
                    if kind == "on":
                        lvl = p.last_on_level if p.spec.mode == "pwm" else 1.0
                    elif kind == "off":
                        lvl = 0.0
                    elif kind == "toggle":
                        lvl = 0.0 if p.on else (p.last_on_level if p.spec.mode == "pwm" else 1.0)
                    else:
                        lvl = arg
                    events += self._apply(p, lvl, None, source, now, quiet)
        self._emit(events)
        return None

    def _duty(self, p: _Pin) -> float:
        if p.spec.mode == "servo":
            return 0.0
        return p.level

    def _apply(self, p: _Pin, level: float, angle, source: str, now: float,
               quiet: bool = False) -> list[PinEvent]:
        """잠금 안에서 부른다. 장치에 쓰고 바뀌었으면 사건을 돌려준다.

        quiet=True(장면 서서히 바꾸기의 중간 단계)는 사건을 내지 않고 시작 값을 기억했다가,
        다음 보통 변경 때 시작 값 → 마지막 값으로 사건 하나를 낸다.
        """
        before = (p.text(), p.on)
        base_text, base_on = p.quiet_from or before
        if p.spec.mode == "servo":
            if angle != p.angle:
                p.dev.write_angle(angle)
                p.angle = angle
        else:
            level = max(0.0, min(1.0, level))
            if level != p.level:
                p.dev.write(level)
                p.level = level
                if level > 0:
                    p.last_on_level = level
        if quiet:
            if p.quiet_from is None and (p.text(), p.on) != before:
                p.quiet_from = before
            return []
        p.quiet_from = None
        new_text = p.text()
        if new_text == base_text and p.on == base_on:
            return []
        if p.on != base_on:
            p.since = now
            p.warned = False
        p.last_source = source
        p.last_wall = self.wall()
        return [PinEvent(p.spec.name, base_text, new_text, source, now, p.last_wall,
                         on_before=base_on, on_after=p.on, duty=self._duty(p))]

    def _emit(self, events: list[PinEvent]) -> None:
        for ev in events:
            try:
                self.on_event(ev)
            except Exception:
                pass

    def external(self, name: str, high: bool, now: float | None = None) -> None:
        """pinctrl이 본, 우리가 바꾸지 않은 출력 핀의 변화를 기록한다 (장치에는 쓰지 않음)."""
        p = self.pins.get(name)
        if p is None or not p.spec.is_output or p.spec.mode in ("servo", "pwm"):
            return
        active = high if p.spec.active_high else not high
        now = self.clock() if now is None else now
        with self._lock:
            if active == p.on:
                return
            old_text, old_on = p.text(), p.on
            p.level = 1.0 if active else 0.0
            p.since = now
            p.last_source = "external"
            p.last_wall = self.wall()
            ev = PinEvent(name, old_text, p.text(), "external", now, p.last_wall,
                          on_before=old_on, on_after=p.on, duty=p.level)
        self._emit([ev])

    def remote_state(self, name: str, level: float, angle=None, source: str = "zero",
                     now: float | None = None) -> None:
        """다른 기기(제로)의 실제 출력 값을 받아들인다 (장치에는 쓰지 않음)."""
        p = self.pins.get(name)
        if p is None or not p.spec.is_output:
            return
        now = self.clock() if now is None else now
        with self._lock:
            old_text, old_on = p.text(), p.on
            if p.spec.mode == "servo":
                p.angle = angle
            else:
                p.level = max(0.0, min(1.0, float(level)))
                if p.level > 0:
                    p.last_on_level = p.level
            if (p.text(), p.on) == (old_text, old_on):
                return
            if p.on != old_on:
                p.since = now
                p.warned = False
            p.last_source = source
            p.last_wall = self.wall()
            ev = PinEvent(name, old_text, p.text(), source, now, p.last_wall,
                          on_before=old_on, on_after=p.on, duty=self._duty(p))
        self._emit([ev])

    # ── 입력 ──
    def _edge_cb(self, name: str):
        def cb(active: bool) -> None:
            t = self.clock()
            p = self.pins.get(name)
            if p is None:                       # 방금 지운 핀
                return
            if p.spec.mode == "count":
                with self._lock:
                    p.edges.append(t)
                    p.total += 1
                    p.sec_pending += 1
            else:
                self._inputs.append((name, active, t, self.wall()))
        return cb

    def _button_cb(self, role: str):
        def cb(active: bool) -> None:
            self._buttons.append((role, active, self.clock()))
        return cb

    # ── 매 틱 (서비스 스레드) ──
    def tick(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        events: list[PinEvent] = []
        while self._inputs:
            name, active, t, w = self._inputs.popleft()
            with self._lock:
                p = self.pins.get(name)
                if p is None or (p.level > 0) == active:
                    continue
                old_text, old_on = p.text(), p.on
                src = "zero" if getattr(p.dev, "remote", False) else "button"
                p.level = 1.0 if active else 0.0
                p.since = t
                p.last_source = src
                p.last_wall = w
                events.append(PinEvent(name, old_text, p.text(), src, t, w,
                                       on_before=old_on, on_after=p.on, duty=p.level))
        self._tick_buttons(now)
        with self._lock:
            if self._next_sec is None:
                self._next_sec = now + 1.0
            new_second = now >= self._next_sec
            if new_second:
                self._next_sec = max(self._next_sec + 1.0, now - 0.5)
            for p in self.pins.values():
                if p.dev is None:
                    continue
                if p.pulse_until is not None and now >= p.pulse_until:
                    p.pulse_until = None
                    events += self._apply(p, p.pulse_restore, None, p.pulse_source, now)
                if p.spec.mode == "count" and new_second:
                    n, p.sec_pending = p.sec_pending, 0
                    p.sec_counts.append(n)
                    if n:
                        src = "zero" if getattr(p.dev, "remote", False) else "button"
                        events.append(PinEvent(p.spec.name, "", str(n), src, now, self.wall(),
                                               kind="pulse", count=n))
                if p.spec.is_output and p.on and p.spec.mode != "servo":
                    on_for = now - p.since
                    if p.spec.auto_off_min > 0 and on_for >= p.spec.auto_off_min * 60:
                        p.pulse_until = None
                        events += self._apply(p, 0.0, None, "auto_off", now)
                        self.on_notice(p.spec.name, "auto_off")
                    elif p.spec.warn_on_min > 0 and not p.warned and on_for >= p.spec.warn_on_min * 60:
                        p.warned = True
                        self.on_notice(p.spec.name, "warn_on")
        self._emit(events)

    def _tick_buttons(self, now: float) -> None:
        while self._buttons:
            role, active, t = self._buttons.popleft()
            if active:
                self._held[role] = (t, t + REPEAT_DELAY_S)
                self.on_button(BUTTON_CMDS[role])
            else:
                start = self._held.pop(role, (t, t))[0]
                if role == "back" and t - start >= self.cfg.buttons.long_s:
                    self.on_button("home")
        for role in ("up", "down", "left", "right"):
            if role in self._held:
                start, nxt = self._held[role]
                if now >= nxt:
                    self._held[role] = (start, now + REPEAT_EVERY_S)
                    self.on_button(BUTTON_CMDS[role] + ":rep")

    # ── 소리 따라가기 ──
    def follow_update(self, level: float, voiced: bool, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        events: list[PinEvent] = []
        with self._lock:
            for p in self.pins.values():
                f = p.spec.follow
                if not f or p.dev is None or now < p.follow_pause_until or p.pulse_until is not None:
                    continue
                if f == "voiced":
                    target = 1.0 if voiced else 0.0
                elif p.spec.mode == "pwm":
                    target = round(max(0.0, min(1.0, level)), 2)
                else:   # out 핀: 50% 넘으면 켜짐, 40% 밑이면 꺼짐
                    target = 1.0 if level > 0.5 else (0.0 if level < 0.4 else p.level)
                if p.spec.mode == "pwm" and f == "level":
                    # 밝기는 계속 바꾸되, 사건은 켜짐/꺼짐이 바뀔 때만 (기록이 넘치지 않게)
                    was_on = p.on
                    evs = self._apply(p, target, None, "follow", now)
                    if evs and evs[0].on_before != evs[0].on_after:
                        events += evs
                    elif evs:
                        p.since = p.since if p.on == was_on else now
                else:
                    events += self._apply(p, target, None, "follow", now)
        self._emit(events)

    # ── 끝 ──
    def close(self) -> None:
        now = self.clock()
        events: list[PinEvent] = []
        with self._lock:
            for p in self.pins.values():
                if p.dev is None or getattr(p.dev, "remote", False):
                    continue                    # 제로 핀은 제로의 "끊기면" 설정을 따른다
                if p.spec.is_output and p.on:
                    try:
                        if p.spec.mode == "servo":
                            events += self._apply(p, p.level, None, "end", now)
                        else:
                            events += self._apply(p, 0.0, None, "end", now)
                    except Exception:
                        pass
        self._emit(events)
        with self._lock:
            for p in self.pins.values():
                if p.dev is not None:
                    try:
                        p.dev.close()
                    except Exception:
                        pass
                    p.dev = None
            self._close_buttons()
