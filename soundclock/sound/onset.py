"""순간 소리(박수·두드림) 찾기와 세기.

- OnsetDetector: 256샘플(5.3ms) 묶음의 에너지(dB)를 본다. 직전 0.2초 평균보다 sens_db 넘게
  갑자기 커지고, 0.12초 안에 10dB 넘게 줄어들면 순간 소리 하나.
- ClapCounter: 박수 사이 0.15~0.6초. 마지막 박수 뒤 wait_s(0.6초, 비밀 박자가 있으면 1.2초)를
  기다렸다가 2번이면 "2", 1.2초 안에 3번이면 "3". 4번 이상은 박수가 아니다.
- KnockLine: 두드림 줄. 마지막 두드림 뒤 1.2초 조용하면 줄이 끝난다 (4~10번).
- knock_ratios / knock_match: 간격을 전체 길이로 나눈 비율로 비교 (템포가 달라도 맞음).
"""
from __future__ import annotations

from collections import deque

import numpy as np

from .tones import RATE

BLOCK = 256
BLOCK_S = BLOCK / RATE
AVG_S = 0.2
DROP_DB = 10.0
DROP_WITHIN_S = 0.12
REFRACTORY_S = 0.08
FLOOR_DB = -60.0           # 이보다 작은 소리는 보지 않는다

CLAP_MIN_GAP, CLAP_MAX_GAP = 0.15, 0.6
CLAP3_SPAN = 1.2
KNOCK_END_S = 1.2
KNOCK_MIN, KNOCK_MAX = 4, 10
KNOCK_TOL = 0.25


def block_db(x: np.ndarray) -> np.ndarray:
    n = len(x) // BLOCK
    if n == 0:
        return np.zeros(0)
    b = np.asarray(x[:n * BLOCK], dtype=np.float64).reshape(n, BLOCK)
    e = np.mean(b * b, axis=1)
    return 10.0 * np.log10(np.maximum(e, 1e-12))


class OnsetDetector:
    def __init__(self, sens_db: float = 15.0):
        self.sens_db = sens_db
        self._hist: deque = deque(maxlen=max(1, int(AVG_S / BLOCK_S)))
        self._cand: tuple[float, float, float] | None = None   # (시각, 최고 dB, 시작 시각)
        self._last_onset = -1e9

    def reset(self) -> None:
        self._hist.clear()
        self._cand = None

    def feed(self, samples: np.ndarray, t_end: float) -> list[float]:
        """새 샘플(끝 시각 t_end)을 넣고, 확정된 순간 소리의 시각들을 돌려준다."""
        dbs = block_db(samples)
        out = []
        n = len(dbs)
        for i, d in enumerate(dbs):
            t = t_end - (n - 1 - i) * BLOCK_S
            if self._cand is not None:
                ct, peak, _ = self._cand
                if d > peak:
                    self._cand = (ct, d, t)
                    continue
                if d < peak - DROP_DB:
                    out.append(ct)
                    self._last_onset = ct
                    self._cand = None
                elif t - ct > DROP_WITHIN_S:          # 오래 이어지는 소리: 박수가 아니다
                    self._cand = None
                else:
                    continue
            elif self._hist and d > FLOOR_DB and t - self._last_onset > REFRACTORY_S \
                    and d - float(np.mean(self._hist)) > self.sens_db:
                self._cand = (t, d, t)
                continue
            self._hist.append(d)
        return out


class ClapCounter:
    def __init__(self, wait_s: float = 0.6):
        self.wait_s = wait_s
        self.times: list[float] = []

    def add(self, t: float) -> None:
        if self.times and t - self.times[-1] > CLAP_MAX_GAP:
            self.times = []
        if self.times and t - self.times[-1] < CLAP_MIN_GAP:
            return                                       # 너무 붙은 소리는 하나로
        self.times.append(t)

    def poll(self, now: float) -> int | None:
        """줄이 끝났으면 박수 수(2·3)를, 아니면 None."""
        if not self.times or now - self.times[-1] < self.wait_s:
            return None
        ts, self.times = self.times, []
        n = len(ts)
        if n == 2:
            return 2
        if n == 3 and ts[-1] - ts[0] <= CLAP3_SPAN:
            return 3
        return None


class KnockLine:
    def __init__(self, end_s: float = KNOCK_END_S):
        self.end_s = end_s
        self.times: list[float] = []

    def add(self, t: float) -> None:
        if self.times and t - self.times[-1] < CLAP_MIN_GAP * 0.6:
            return
        self.times.append(t)

    def poll(self, now: float) -> list[float] | None:
        """끝난 줄(두드림 시각들)을 돌려준다. 너무 짧거나 길면 버린다."""
        if not self.times or now - self.times[-1] < self.end_s:
            return None
        ts, self.times = self.times, []
        return ts if KNOCK_MIN <= len(ts) <= KNOCK_MAX else None


def knock_ratios(times: list[float]) -> list[float]:
    span = times[-1] - times[0]
    if span <= 0:
        return []
    return [round((b - a) / span, 4) for a, b in zip(times, times[1:])]


def knock_match(ratios: list[float], saved: list[float], tol: float = KNOCK_TOL) -> bool:
    if not saved or len(ratios) != len(saved):
        return False
    return all(abs(r - s) <= tol * s + 0.03 for r, s in zip(ratios, saved))


def average_ratios(a: list[float], b: list[float]) -> list[float]:
    return [round((x + y) / 2, 4) for x, y in zip(a, b)]
