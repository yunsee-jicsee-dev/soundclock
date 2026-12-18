"""부드러운 움직임: 속도가 이어지는 스프링.

ease 곡선은 목표가 바뀔 때마다 속도 0에서 다시 출발해서, 키를 빨리 연달아 누르면 덜컥거린다.
스프링은 지금 위치와 속도를 그대로 가지고 새 목표로 휘어 가므로 몇 번을 눌러도 매끄럽다.

닫힌 식(정확한 해)으로 움직여서 프레임 간격(30fps·60fps·끊김)과 상관없이 같은 길을 간다.
화면은 LCD 스레드에서만 만진다 (잠금 없음).
"""
from __future__ import annotations

import math

# 반응 빠르기 (rad/s). 임계 감쇠에서 목표의 99%까지 약 6.6/ω초.
QUICK = 30.0       # 선택 막대·격자 커서 (약 0.22초)
GENTLE = 22.0      # 스크롤 (약 0.3초)
SNAPPY = 34.0      # 스위치 손잡이 (조금 튕김)


class Spring:
    """목표(target)를 따라가는 값. damping=1이면 넘치지 않고, 1보다 작으면 살짝 튕겼다 선다."""

    __slots__ = ("x", "v", "target", "omega", "damping")

    def __init__(self, value: float = 0.0, omega: float = QUICK, damping: float = 1.0):
        self.x = float(value)
        self.v = 0.0
        self.target = float(value)
        self.omega = float(omega)
        self.damping = float(damping)

    @property
    def value(self) -> float:
        return self.x

    @property
    def settled(self) -> bool:
        return self.x == self.target and self.v == 0.0

    def set(self, target: float) -> None:
        """새 목표. 지금 위치와 속도는 그대로 (그래서 매끄럽다)."""
        self.target = float(target)

    def jump(self, value: float) -> None:
        """움직이지 않고 바로 그 자리로."""
        self.x = self.target = float(value)
        self.v = 0.0

    def nudge(self, dx: float) -> None:
        """위치만 옮긴다 (목표는 그대로). 목록이 한 칸 밀렸을 때 보이는 자리를 지키는 데 쓴다."""
        self.x += dx

    def step(self, dt: float) -> float:
        if dt <= 0 or self.settled:
            return self.x
        w, z = self.omega, self.damping
        y0, v0 = self.x - self.target, self.v
        if z >= 1.0:                                   # 임계 감쇠 (넘치지 않음)
            e = math.exp(-w * dt)
            c = v0 + w * y0
            y = (y0 + c * dt) * e
            v = (v0 - w * dt * c) * e
        else:                                          # 덜 감쇠 (살짝 튕김)
            wd = w * math.sqrt(1.0 - z * z)
            e = math.exp(-z * w * dt)
            cos, sin = math.cos(wd * dt), math.sin(wd * dt)
            y = e * (y0 * cos + (v0 + z * w * y0) / wd * sin)
            v = e * (v0 * cos - (z * w * v0 + w * w * y0) / wd * sin)
        if abs(y) < 1e-3 and abs(v) < 1e-2:            # 거의 섰으면 딱 맞춘다 (같은 그림이 되도록)
            self.x, self.v = self.target, 0.0
        else:
            self.x, self.v = self.target + y, v
        return self.x


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smoothstep(t: float) -> float:
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return t * t * (3.0 - 2.0 * t)


def ease_out(t: float) -> float:
    """빨리 출발해서 살며시 서는 곡선 (세제곱)."""
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return 1.0 - (1.0 - t) ** 3
