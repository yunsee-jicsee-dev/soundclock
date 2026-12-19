"""음높이(YIN), 음이름·계이름, 음량(dBFS), 방 잡음에 맞춰 움직이는 게이트."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

SOLFEGE = {"C": "도", "D": "레", "E": "미", "F": "파", "G": "솔", "A": "라", "B": "시"}
_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@dataclass(frozen=True)
class PitchResult:
    f0: float | None
    aperiodicity: float


@dataclass(frozen=True)
class NoteInfo:
    midi: int
    letter: str
    octave: int
    cents: int
    solfege: str | None

    @property
    def name(self) -> str:
        return f"{self.letter}{self.octave}"


def _difference(x: np.ndarray, w: int) -> np.ndarray:
    """d(τ) = Σ_{j<W} (x_j − x_{j+τ})², τ = 0..W−1, FFT 상호상관으로 계산."""
    n = len(x)
    size = 1 << int(math.ceil(math.log2(n + w)))
    a = np.fft.rfft(x[:w], size)
    b = np.fft.rfft(x, size)
    r = np.fft.irfft(np.conj(a) * b, size)[:w]
    sq = np.concatenate(([0.0], np.cumsum(x * x)))
    e0 = sq[w]
    tau = np.arange(w)
    et = sq[tau + w] - sq[tau]
    d = e0 + et - 2.0 * r
    return np.maximum(d, 0.0)


def yin(samples: np.ndarray, rate: int, fmin: float = 70.0, fmax: float = 4000.0,
        threshold: float = 0.12) -> PitchResult:
    x = np.asarray(samples, dtype=np.float64)
    if not np.any(x):
        return PitchResult(None, 1.0)
    w = len(x) // 2
    tau_min = max(2, int(math.floor(rate / fmax)))
    tau_max = min(int(math.ceil(rate / fmin)), w - 2)
    if tau_max <= tau_min:
        return PitchResult(None, 1.0)
    d = _difference(x, w)

    cum = np.cumsum(d[1:])
    dn = np.ones_like(d)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = d[1:] * np.arange(1, w) / cum
    dn[1:] = np.where(cum > 0, ratio, 1.0)

    seg = dn[tau_min:tau_max + 1]
    below = np.nonzero(seg < threshold)[0]
    if below.size:
        tau = tau_min + int(below[0])
        while tau + 1 <= tau_max and dn[tau + 1] < dn[tau]:
            tau += 1
    else:
        tau = tau_min + int(np.argmin(seg))
    aperiodicity = float(dn[tau])

    shift = 0.0
    if 1 <= tau - 1 and tau + 1 < w:
        a, b, c = d[tau - 1], d[tau], d[tau + 1]
        denom = a - 2.0 * b + c
        if denom > 0:
            shift = max(-1.0, min(1.0, 0.5 * (a - c) / denom))
    return PitchResult(rate / (tau + shift), aperiodicity)


def note_of(f: float, a4_hz: float = 440.0) -> NoteInfo:
    midi = int(round(69 + 12 * math.log2(f / a4_hz)))
    ref = a4_hz * 2.0 ** ((midi - 69) / 12)
    cents = int(round(1200 * math.log2(f / ref)))
    letter = _NAMES[midi % 12]
    return NoteInfo(midi=midi, letter=letter, octave=midi // 12 - 1, cents=cents,
                    solfege=SOLFEGE.get(letter))


def rms_dbfs(samples: np.ndarray) -> float:
    x = np.asarray(samples, dtype=np.float64)
    if x.size == 0:
        return -120.0
    rms = math.sqrt(float(np.mean(x * x)))
    if rms <= 1e-6:
        return -120.0
    return 20.0 * math.log10(rms)


class AdaptiveGate:
    """게이트 = max(floor_db, 최근 window_s초 '잡음' 음량의 하위 10% + margin_db).

    음높이가 또렷한(periodic) 프레임은 잡음 기록에 넣지 않는다. 그렇지 않으면
    오래 이어지는 휘파람이나 음악이 스스로 소음 바닥이 되어 게이트에 막힌다.
    """

    def __init__(self, floor_db: float = -45.0, margin_db: float = 12.0, window_s: float = 10.0,
                 min_samples: int = 47):
        self.floor_db = floor_db
        self.margin_db = margin_db
        self.window_s = window_s
        self.min_samples = min_samples   # 잡음 표본이 약 1초(47프레임)는 쌓여야 바닥을 믿는다
        self._hist: deque[tuple[float, float]] = deque()

    def update(self, level_db: float, now: float, periodic: bool = False) -> float:
        if not periodic:
            self._hist.append((now, level_db))
        while self._hist and self._hist[0][0] < now - self.window_s:
            self._hist.popleft()
        if len(self._hist) < self.min_samples:
            return self.floor_db
        noise = float(np.percentile([v for _, v in self._hist], 10))
        return max(self.floor_db, noise + self.margin_db)
