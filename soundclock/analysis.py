"""소리 버퍼와 분석기: 1024샘플마다 스펙트럼·막대·음높이·음량을 한 묶음(AnalysisFrame)으로."""
from __future__ import annotations

import statistics
import threading
from collections import deque
from dataclasses import dataclass

import numpy as np

from . import dsp
from .config import AudioConfig
from .pitch import AdaptiveGate, NoteInfo, note_of, rms_dbfs, yin


class RingBuffer:
    """최근 샘플을 담는 고리 버퍼. 소리 스레드가 쓰고 분석 스레드가 읽는다."""

    def __init__(self, capacity: int):
        self._buf = np.zeros(capacity, dtype=np.float64)
        self._cap = capacity
        self._pos = 0
        self._total = 0
        self._lock = threading.Lock()

    @property
    def total_written(self) -> int:
        with self._lock:
            return self._total

    def write(self, samples: np.ndarray) -> None:
        x = np.asarray(samples, dtype=np.float64).ravel()
        if x.size == 0:
            return
        with self._lock:
            if x.size >= self._cap:
                self._buf[:] = x[-self._cap:]
                self._pos = 0
            else:
                end = self._pos + x.size
                if end <= self._cap:
                    self._buf[self._pos:end] = x
                else:
                    first = self._cap - self._pos
                    self._buf[self._pos:] = x[:first]
                    self._buf[:x.size - first] = x[first:]
                self._pos = end % self._cap
            self._total += x.size

    def latest(self, n: int) -> np.ndarray:
        if n > self._cap:
            raise ValueError("요청한 길이가 버퍼보다 커요")
        out = np.zeros(n, dtype=np.float64)
        with self._lock:
            have = min(n, self._total, self._cap)
            if have == 0:
                return out
            start = (self._pos - have) % self._cap
            if start + have <= self._cap:
                out[n - have:] = self._buf[start:start + have]
            else:
                first = self._cap - start
                out[n - have:n - have + first] = self._buf[start:]
                out[n - have + first:] = self._buf[:have - first]
        return out


@dataclass(frozen=True)
class AnalysisFrame:
    t: float
    level_db: float
    gate_db: float
    voiced: bool
    f0: float | None
    aperiodicity: float
    hz_display: float | None
    note: NoteInfo | None
    bands: tuple
    overall: float
    gain_db: float
    stale: bool


SILENT_FRAME = AnalysisFrame(t=0.0, level_db=-120.0, gate_db=-45.0, voiced=False, f0=None,
                             aperiodicity=1.0, hz_display=None, note=None, bands=(0.0,) * 32,
                             overall=0.0, gain_db=dsp.GAIN_DB_START, stale=True)

STALE_AFTER_S = 3.0
HISTORY_RESET_S = 0.3
APERIODIC_MAX = 0.2


class Analyzer:
    RATE = 48000
    HOP = 1024
    FFT_N = 4096
    YIN_N = 2048
    BANDS = 32

    def __init__(self, cfg: AudioConfig):
        self.cfg = cfg
        self.gain_db = dsp.GAIN_DB_START
        self.gate = AdaptiveGate(floor_db=cfg.gate_floor_db, margin_db=cfg.gate_margin_db)
        self._window = dsp.hann(self.FFT_N)
        self._history: deque[float] = deque(maxlen=5)
        self._last_voiced_t: float | None = None

    def process(self, buf: RingBuffer, now: float, dt: float, last_audio_at: float) -> AnalysisFrame:
        if now - last_audio_at > STALE_AFTER_S:
            self._history.clear()
            return AnalysisFrame(**{**SILENT_FRAME.__dict__, "t": now, "gain_db": self.gain_db})

        mag = dsp.spectrum(buf.latest(self.FFT_N), self._window)
        levels = dsp.bands(mag, self.RATE, self.gain_db, self.BANDS)
        self.gain_db = dsp.adjust_gain(self.gain_db, float(levels.max()), dt)

        x = buf.latest(self.YIN_N)
        level_db = rms_dbfs(x)
        p = yin(x, self.RATE)
        periodic = p.f0 is not None and p.aperiodicity < APERIODIC_MAX
        gate_db = self.gate.update(level_db, now, periodic=periodic)
        voiced = periodic and level_db > gate_db

        if voiced:
            self._history.append(p.f0)
            self._last_voiced_t = now
        elif self._last_voiced_t is None or now - self._last_voiced_t > HISTORY_RESET_S:
            self._history.clear()
        hz = statistics.median(self._history) if self._history else None
        note = note_of(hz, self.cfg.a4_hz) if hz is not None else None

        return AnalysisFrame(t=now, level_db=level_db, gate_db=gate_db, voiced=voiced, f0=p.f0,
                             aperiodicity=p.aperiodicity, hz_display=hz, note=note,
                             bands=tuple(float(v) for v in levels), overall=dsp.overall(levels),
                             gain_db=self.gain_db, stale=False)
