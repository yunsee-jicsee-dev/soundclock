"""제로 핀 백엔드: 이름이 "zero."로 시작하는 핀은 제로 에이전트로 보낸다.

GpioManager는 제로 핀도 Pi 4 핀처럼 다룬다 (통계·기록·장면·예약·연결이 그대로 된다).
- 바꾸기: 붙어 있으면 바로 보내고, 끊겨 있으면 원하는 값으로 기억했다가 다시 붙을 때 맞춘다.
- 입력: 제로가 보낸 변화(pin)·1초 펄스 수(pulse)가 on_edge로 들어간다.
"""
from __future__ import annotations

ZERO_PREFIX = "zero."
ZERO_LOCKED = {0: "ID EEPROM", 1: "ID EEPROM"}
MAX_PULSES = 5000


def is_zero(name: str) -> bool:
    return name.startswith(ZERO_PREFIX)


def short_name(name: str) -> str:
    return name[len(ZERO_PREFIX):] if is_zero(name) else name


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
    name = "zero"

    def __init__(self, link):
        self.link = link
        self.error = ""

    def open(self, spec, on_edge=None) -> ZeroDevice:
        dev = ZeroDevice(self.link, spec, on_edge)
        self.link.attach(dev)
        return dev

    def open_button(self, pin, pull, on_edge):
        raise OSError("제로 핀은 화면 버튼으로 쓸 수 없어요")


class RoutingBackend:
    """Pi 4 핀은 local로, zero.* 핀은 제로로."""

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
