"""윈도우 TaskbarPlayer.cs의 Dsp 클래스와 MainForm.Smooth를 그대로 옮긴 것.

숫자가 원본과 같아야 한다 (tests/golden의 C# 실행 결과와 비교).
스칼라 연산은 원본과 같은 함수(math.pow, math.ceil, 짝수 반올림 round)를 쓴다.
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Sequence

import numpy as np

FMIN = 40.0
GAIN_DB_START = 6.0


def clamp01(v: float) -> float:
    if math.isnan(v):
        return 0.0
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


def fmax(rate: float) -> float:
    return min(16000.0, rate * 0.45)


def band_edge(rate: float, i: int, count: int) -> float:
    return FMIN * math.pow(fmax(rate) / FMIN, i / count)


def band_center(rate: float, i: int, count: int) -> float:
    return math.sqrt(band_edge(rate, i, count) * band_edge(rate, i + 1, count))


def hann(n: int) -> np.ndarray:
    i = np.arange(n, dtype=np.float64)
    return 0.5 - 0.5 * np.cos(2.0 * math.pi * i / (n - 1))


def spectrum(samples: np.ndarray, window: np.ndarray) -> np.ndarray:
    """크기 스펙트럼 (길이 n//2), 원본처럼 2/Σw로 맞춘다."""
    n = len(samples)
    x = np.fft.rfft(np.asarray(samples, dtype=np.float64) * window)[: n // 2]
    return np.abs(x) * (2.0 / float(np.sum(window)))


def bands(mag: np.ndarray, rate: float, gain_db: float, count: int) -> np.ndarray:
    half = len(mag)
    res = rate / (2.0 * half)
    levels = np.empty(count, dtype=np.float64)
    for i in range(count):
        f0 = band_edge(rate, i, count)
        f1 = band_edge(rate, i + 1, count)
        fc = math.sqrt(f0 * f1)
        b0 = int(math.ceil(f0 / res))
        b1 = int(math.ceil(f1 / res))
        if b1 <= b0:
            b0 = int(round(fc / res))
            b1 = b0 + 1
        if b0 < 1:
            b0 = 1
        if b1 > half:
            b1 = half
        if b0 >= b1:
            b0 = b1 - 1
        peak = 0.0
        for b in range(b0, b1):
            if mag[b] > peak:
                peak = float(mag[b])
        db = 20.0 * math.log10(peak + 1e-12) + 3.0 * math.log(fc / 300.0, 2.0) + gain_db
        levels[i] = clamp01((db + 62.0) / 54.0)
    return levels


def adjust_gain(gain_db: float, max_level: float, dt: float) -> float:
    """자동 감도: 가장 높은 막대가 0.8~0.97 사이에 머물도록 천천히 조절."""
    if max_level > 0.97:
        gain_db -= 12.0 * dt
    elif 0.03 < max_level < 0.8:
        gain_db += 3.0 * dt
    if gain_db < -24.0:
        gain_db = -24.0
    if gain_db > 30.0:
        gain_db = 30.0
    return gain_db


def smooth(target: np.ndarray, level: np.ndarray, dt: float) -> None:
    """MainForm.Smooth: 올라갈 땐 빠르게, 내려갈 땐 1.6/s로. level을 제자리에서 바꾼다."""
    for i in range(len(level)):
        if target[i] > level[i]:
            level[i] += (target[i] - level[i]) * min(1.0, dt * 30.0)
        else:
            level[i] = max(target[i], level[i] - 1.6 * dt)


def overall(levels: Sequence[float]) -> float:
    if len(levels) == 0:
        return 0.0
    mx, total = 0.0, 0.0
    for v in levels:
        c = clamp01(float(v))
        if c > mx:
            mx = c
        total += c
    return clamp01(0.5 * mx + 0.5 * total / len(levels))


def hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    h = math.fmod(math.fmod(h, 360.0) + 360.0, 360.0)
    s = clamp01(s)
    v = clamp01(v)
    c = v * s
    x = c * (1.0 - abs(math.fmod(h / 60.0, 2.0) - 1.0))
    m = v - c
    if h < 60.0:
        r, g, b = c, x, 0.0
    elif h < 120.0:
        r, g, b = x, c, 0.0
    elif h < 180.0:
        r, g, b = 0.0, c, x
    elif h < 240.0:
        r, g, b = 0.0, x, c
    elif h < 300.0:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    return (int(round((r + m) * 255.0)), int(round((g + m) * 255.0)), int(round((b + m) * 255.0)))


def freq_label(f: float) -> str:
    if f < 1000.0:
        return f"{int(round(f))}Hz"
    k = Decimal(f / 1000.0).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    text = f"{k:f}"
    if text.endswith(".0"):
        text = text[:-2]
    return text + "kHz"
