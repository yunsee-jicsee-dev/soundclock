"""낼 소리 만들기 (48kHz float32 모노, 순수 함수)."""
from __future__ import annotations

import numpy as np

RATE = 48000
KINDS = ("beep", "chime", "click", "alarm", "ref")


def _t(dur: float) -> np.ndarray:
    return np.arange(int(round(dur * RATE)), dtype=np.float64) / RATE


def fade(x: np.ndarray, ms: float = 5.0) -> np.ndarray:
    n = min(len(x) // 2, int(RATE * ms / 1000))
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n)
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


def sine(hz: float, dur: float, amp: float = 0.8, fade_ms: float = 5.0) -> np.ndarray:
    return fade(amp * np.sin(2 * np.pi * hz * _t(dur)), fade_ms)


def silence(dur: float) -> np.ndarray:
    return np.zeros(int(round(dur * RATE)))


def pluck(hz: float, dur: float = 0.3, amp: float = 0.7) -> np.ndarray:
    """배음이 조금 섞이고 감쇠하는 음 (연주·차임)."""
    t = _t(dur)
    x = np.sin(2 * np.pi * hz * t) + 0.3 * np.sin(4 * np.pi * hz * t) + 0.1 * np.sin(6 * np.pi * hz * t)
    return fade(amp / 1.4 * x * np.exp(-t * 6.0 / dur), 3.0)


def beep() -> np.ndarray:
    return sine(880, 0.12)


def chime() -> np.ndarray:
    return np.concatenate([pluck(659.3, 0.35), pluck(880.0, 0.6)])


def click(first: bool = False) -> np.ndarray:
    return sine(1500 if first else 1000, 0.015, 0.9, 2.0)


def alarm_round() -> np.ndarray:
    """알람 한 번: 880Hz 0.12초 × 3, 사이 0.08초 (뒤의 1초 쉼은 부르는 쪽이 둔다)."""
    parts = []
    for i in range(3):
        parts.append(sine(880, 0.12))
        if i < 2:
            parts.append(silence(0.08))
    return np.concatenate(parts)


def reference(hz: float, dur: float = 2.0) -> np.ndarray:
    return sine(hz, dur, 0.6, 20.0)


def make(kind: str) -> np.ndarray:
    if kind == "beep":
        return beep()
    if kind == "chime":
        return chime()
    if kind == "click":
        return click()
    if kind == "alarm":
        return alarm_round()
    if kind == "ref":
        return reference(440.0)
    raise ValueError(kind)
