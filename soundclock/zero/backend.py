"""제로 핀 백엔드: 이름이 "zero."(제로 1)·"zero2."(제로 2)…로 시작하는 핀은 그 제로의 에이전트로 보낸다.

GpioManager는 제로 핀도 Pi 4 핀처럼 다룬다 (통계·기록·장면·예약·연결이 그대로 된다).
- 바꾸기: 붙어 있으면 바로 보내고, 끊겨 있으면 원하는 값으로 기억했다가 다시 붙을 때 맞춘다.
- 입력: 제로가 보낸 변화(pin)·1초 펄스 수(pulse)가 on_edge로 들어간다.
- 제로 1은 예전 이름(zero.fan) 그대로라서 3.2까지 만든 핀·장면·연결·HA가 바뀌지 않는다.
"""
from __future__ import annotations

import re

MAX_ZEROS = 4
ZERO_PREFIX = "zero."                      # 제로 1
ZERO_LOCKED = {0: "ID EEPROM", 1: "ID EEPROM"}
MAX_PULSES = 5000
_PREFIX_RE = re.compile(r"^zero([2-4])?\.")


def zero_prefix(slot: int) -> str:
    """제로 칸 번호 → 핀 이름 앞 (1 → "zero.", 2 → "zero2.")."""
    return ZERO_PREFIX if slot <= 1 else f"zero{int(slot)}."


def zero_slot(name: str) -> int:
    """핀 이름 → 제로 칸 번호 (Pi 4 핀은 0)."""
    m = _PREFIX_RE.match(name)
    return 0 if m is None else int(m.group(1) or 1)


def is_zero(name: str) -> bool:
    return zero_slot(name) > 0


def zero_tag(name: str) -> str:
    """목록에서 제로 핀 앞에 붙이는 짧은 표시: 제로 1 "Z", 제로 2 "Z2", Pi 4 핀은 ""."""
    n = zero_slot(name)
    return "" if n == 0 else ("Z" if n == 1 else f"Z{n}")


def short_name(name: str) -> str:
    m = _PREFIX_RE.match(name)
    return name[m.end():] if m is not None else name


class ZeroDevice:
    remote = True

    def __init__(self, link, spec, on_edge):
        self.link = link
        self.spec = spec
        self.short = short_name(spec.name)
        self.on_edge = on_edge
        self.level = 1.0 if (spec.initial and spec.is_output and spec.mode != "servo") else 0.0
        self.angle = None
        self.remote_error = ""
        self.fresh = True          # Pi 4가 아직 값을 쓴 적 없음 (처음 연결 때 제로 값을 따른다)

    # GpioManager가 부른다
    def write(self, level: float) -> None:
        self.level = level
        self.fresh = False
        self.link.device_write(self, {"op": "set", "pin": self.short, "level": level})

    def write_angle(self, deg) -> None:
        self.angle = deg
        self.fresh = False
        self.link.device_write(self, {"op": "set", "pin": self.short, "angle": deg})

    def read(self) -> bool:
        return self.level >= 0.5

    def close(self) -> None:
        self.link.detach(self)

    @property
    def online(self) -> bool:
        return bool(self.link.online)

    def wire(self) -> dict:
        """setup에 실을 핀 하나 (원하는 지금 값 포함)."""
        s = self.spec
        return {"name": self.short, "pin": s.pin, "mode": s.mode, "active_high": s.active_high, "pull": s.pull,
                "bounce_ms": s.bounce_ms, "passive": s.passive, "min_us": s.min_us, "max_us": s.max_us,
                "edge": s.edge, "level": self.level if s.mode != "servo" else 0.0, "angle": self.angle}

    # 연결 스레드가 부른다
    def remote_input(self, active: bool) -> None:
        lv = 1.0 if active else 0.0
        if lv == self.level:
            return
        self.level = lv
        if self.on_edge is not None:
            self.on_edge(bool(active))

    def remote_pulses(self, n: int) -> None:
        if self.on_edge is None:
            return
        for _ in range(min(int(n), MAX_PULSES)):
            self.on_edge(True)

    def adopt(self, level, angle) -> None:
        """제로의 실제 출력 값을 Pi 4 쪽에 받아들인다 (장치에 다시 쓰지 않는다)."""
        try:
            lv = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            return
        if self.spec.mode == "servo":
            self.angle = None if angle is None else float(angle)
        else:
            self.level = lv
        cb = getattr(self.link, "on_remote", None)
        if cb is not None:
            cb(self.spec.name, lv, self.angle)


class ZeroBackend:
    """제로 핀을 그 제로의 연결로. zeros는 ZeroFleet(여러 대) 또는 ZeroLink 하나(제로 1)."""
    name = "zero"

    def __init__(self, zeros):
        self.zeros = zeros
        self.error = ""

    def link_for(self, slot: int):
        z = self.zeros
        if hasattr(z, "link") and callable(z.link):
            return z.link(slot)
        return z if slot == 1 else None

    def open(self, spec, on_edge=None) -> ZeroDevice:
        slot = zero_slot(spec.name) or 1
        link = self.link_for(slot)
        if link is None:
            raise OSError(f"제로 {slot}이(가) 없어요")
        dev = ZeroDevice(link, spec, on_edge)
        link.attach(dev)
        return dev

    def open_button(self, pin, pull, on_edge):
        raise OSError("제로 핀은 화면 버튼으로 쓸 수 없어요")


class RoutingBackend:
    """Pi 4 핀은 local로, zero.*·zero2.* 핀은 그 제로로."""

    def __init__(self, local, zero: ZeroBackend):
        self.local = local
        self.zero = zero
        self.name = local.name
        self.error = local.error

    def open(self, spec, on_edge=None):
        if is_zero(spec.name):
            return self.zero.open(spec, on_edge)
        return self.local.open(spec, on_edge)

    def open_button(self, pin, pull, on_edge):
        return self.local.open_button(pin, pull, on_edge)

    def __getattr__(self, item):              # FakeBackend.drive·devices (테스트·시뮬레이터)
        return getattr(self.local, item)
