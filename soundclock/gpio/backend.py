"""GPIO 장치 백엔드: gpiozero(실제 Pi)와 가짜(테스트·시뮬레이터·Pi가 아닐 때).

장치는 모두 같은 몇 가지 메서드만 갖는다:
  write(level 0~1)  — out·pwm·buzzer
  write_angle(deg | None) — servo (None = 힘 빼기)
  read() -> bool    — 지금 활성인지
  close()
입력(in·count·버튼)은 열 때 받은 on_edge(level: bool)를 백엔드 스레드에서 부른다.
"""
from __future__ import annotations

from typing import Callable

Edge = Callable[[bool], None]


class FakeDevice:
    def __init__(self, pin: int, mode: str, level: float, on_edge: Edge | None):
        self.pin = pin
        self.mode = mode
        self.level = level
        self.angle: float | None = None
        self.on_edge = on_edge
        self.closed = False

    def write(self, level: float) -> None:
        self.level = level

    def write_angle(self, deg: float | None) -> None:
        self.angle = deg

    def read(self) -> bool:
        return self.level >= 0.5

    def close(self) -> None:
        self.closed = True


class FakeBackend:
    """하드웨어 없이 돈다. drive()로 입력 핀을 흉내 낸다."""

    name = "fake"

    def __init__(self, error: str = "", fail_pins: tuple = ()):
        self.error = error
        self.fail_pins = set(fail_pins)
        self.devices: dict[int, FakeDevice] = {}

    def open(self, spec, on_edge: Edge | None = None) -> FakeDevice:
        if spec.pin in self.fail_pins:
            raise OSError(f"GPIO{spec.pin} busy")
        level = 1.0 if (spec.initial and spec.is_output) else 0.0
        dev = FakeDevice(spec.pin, spec.mode, level, on_edge)
        self.devices[spec.pin] = dev
        return dev

    def open_button(self, pin: int, pull: str, on_edge: Edge) -> FakeDevice:
        dev = FakeDevice(pin, "in", 0.0, on_edge)
        self.devices[pin] = dev
        return dev

    def drive(self, pin: int, active: bool) -> None:
        """입력 핀을 누르거나(활성) 놓는다."""
        dev = self.devices[pin]
        dev.level = 1.0 if active else 0.0
        if dev.on_edge is not None:
            dev.on_edge(active)


def _pull_args(pull: str) -> dict:
    if pull == "up":
        return {"pull_up": True}
    if pull == "down":
        return {"pull_up": False}
    return {"pull_up": None, "active_state": True}


class _GzOut:
    def __init__(self, dev, pwm: bool):
        self.dev, self.pwm = dev, pwm

    def write(self, level: float) -> None:
        if self.pwm:
            self.dev.value = max(0.0, min(1.0, level))
        elif level >= 0.5:
            self.dev.on()
        else:
            self.dev.off()

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> bool:
        return bool(self.dev.value)

    def close(self) -> None:
        self.dev.close()


class _GzTonal:
    def __init__(self, dev, tone_cls):
        self.dev, self.tone_cls, self.on = dev, tone_cls, False

    def write(self, level: float) -> None:
        self.on = level >= 0.5
        if self.on:
            self.dev.play(self.tone_cls(880.0))
        else:
            self.dev.stop()

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> bool:
        return self.on

    def close(self) -> None:
        self.dev.close()


class _GzServo:
    def __init__(self, dev):
        self.dev = dev

    def write(self, level: float) -> None:
        pass

    def write_angle(self, deg) -> None:
        if deg is None:
            self.dev.detach()
        else:
            self.dev.angle = deg

    def read(self) -> bool:
        return self.dev.value is not None

    def close(self) -> None:
        self.dev.close()


class _GzIn:
    def __init__(self, dev):
        self.dev = dev

    def write(self, level: float) -> None:
        pass

    def write_angle(self, deg) -> None:
        pass

    def read(self) -> bool:
        return bool(self.dev.is_active)

    def close(self) -> None:
        self.dev.close()


class GpiozeroBackend:
    name = "gpiozero"

    def __init__(self):
        import gpiozero  # Pi OS 기본 (lgpio pin factory)
        self.gz = gpiozero
        self.error = ""
        if gpiozero.Device.pin_factory is None:
            gpiozero.Device.pin_factory = gpiozero.Device._default_pin_factory()

    def open(self, spec, on_edge: Edge | None = None):
        gz = self.gz
        if spec.mode == "out":
            return _GzOut(gz.DigitalOutputDevice(spec.pin, active_high=spec.active_high,
                                                 initial_value=spec.initial), pwm=False)
        if spec.mode == "pwm":
            return _GzOut(gz.PWMOutputDevice(spec.pin, active_high=spec.active_high,
                                             initial_value=1.0 if spec.initial else 0.0,
                                             frequency=500), pwm=True)
        if spec.mode == "buzzer":
            if spec.passive:
                return _GzTonal(gz.TonalBuzzer(spec.pin), gz.tones.Tone)
            return _GzOut(gz.Buzzer(spec.pin, active_high=spec.active_high,
                                    initial_value=spec.initial), pwm=False)
        if spec.mode == "servo":
            return _GzServo(gz.AngularServo(spec.pin, initial_angle=None, min_angle=-90, max_angle=90,
                                            min_pulse_width=spec.min_us / 1e6,
                                            max_pulse_width=spec.max_us / 1e6))
        if spec.mode == "in":
            dev = gz.DigitalInputDevice(spec.pin, bounce_time=(spec.bounce_ms / 1000) or None,
                                        **_pull_args(spec.pull))
            if on_edge is not None:
                dev.when_activated = lambda: on_edge(True)
                dev.when_deactivated = lambda: on_edge(False)
            return _GzIn(dev)
        if spec.mode == "count":
            dev = gz.DigitalInputDevice(spec.pin, bounce_time=None, **_pull_args(spec.pull))
            if on_edge is not None:
                # edge는 전기적인 오름·내림. 풀업이면 활성 = LOW라서 뒤집힌다.
                active_is_high = spec.pull != "up"
                want_high = spec.edge in ("rising", "both")
                want_low = spec.edge in ("falling", "both")
                if (want_high and active_is_high) or (want_low and not active_is_high):
                    dev.when_activated = lambda: on_edge(True)
                if (want_high and not active_is_high) or (want_low and active_is_high):
                    dev.when_deactivated = lambda: on_edge(False)
            return _GzIn(dev)
        raise ValueError(spec.mode)

    def open_button(self, pin: int, pull: str, on_edge: Edge):
        dev = self.gz.DigitalInputDevice(pin, bounce_time=0.03, **_pull_args(pull))
        dev.when_activated = lambda: on_edge(True)
        dev.when_deactivated = lambda: on_edge(False)
        return _GzIn(dev)


def make_backend(enabled: bool = True):
    """gpiozero를 열고, 안 되면 까닭을 적은 가짜 백엔드를 돌려준다. 시작은 실패하지 않는다."""
    if not enabled:
        return FakeBackend(error="GPIO가 꺼져 있어요")
    try:
        return GpiozeroBackend()
    except Exception as e:   # gpiozero 없음, Pi가 아님, 권한 없음
        reason = type(e).__name__ if not str(e) else str(e).splitlines()[0][:60]
        return FakeBackend(error=f"GPIO를 쓸 수 없어요 ({reason})")
