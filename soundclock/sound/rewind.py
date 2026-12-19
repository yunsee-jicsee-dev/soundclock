"""되감기 녹음 버퍼: 마이크 소리를 늘 최근 30초만 (16kHz) 담아 두었다가, 누르면 WAV로 저장한다.

분석 스레드가 feed()로 48kHz 조각을 넣고, 화면은 envelope()·last()로 읽는다.
"""
from __future__ import annotations

import threading
import wave
from pathlib import Path

import numpy as np

IN_RATE = 48000
RATE = 16000
DOWN = IN_RATE // RATE
SECONDS = 30


class Rewind:
    def __init__(self, seconds: int = SECONDS):
        self.cap = RATE * seconds
        self._buf = np.zeros(self.cap, np.float32)
        self._pos = 0
        self._total = 0
        self._rest = np.zeros(0, np.float64)
        self._lock = threading.Lock()

    @property
    def filled_s(self) -> float:
        with self._lock:
            return min(self._total, self.cap) / RATE

    def feed(self, samples48: np.ndarray | None) -> None:
        if samples48 is None or len(samples48) == 0:
            return
        x = np.concatenate((self._rest, np.asarray(samples48, np.float64).ravel()))
        n = (len(x) // DOWN) * DOWN
        self._rest = x[n:]
        if n == 0:
            return
        y = x[:n].reshape(-1, DOWN).mean(axis=1).astype(np.float32)   # 평균 = 간단한 저역 통과
        with self._lock:
            if len(y) >= self.cap:
                self._buf[:] = y[-self.cap:]
                self._pos = 0
            else:
                end = self._pos + len(y)
                if end <= self.cap:
                    self._buf[self._pos:end] = y
                else:
                    first = self.cap - self._pos
                    self._buf[self._pos:] = y[:first]
                    self._buf[:len(y) - first] = y[first:]
                self._pos = end % self.cap
            self._total += len(y)

    def last(self, seconds: float) -> np.ndarray:
        """최근 seconds초 (오래된 것부터, 16kHz float32)."""
        with self._lock:
            have = min(self._total, self.cap, int(seconds * RATE))
            if have <= 0:
                return np.zeros(0, np.float32)
            start = (self._pos - have) % self.cap
            if start + have <= self.cap:
                return self._buf[start:start + have].copy()
            return np.concatenate((self._buf[start:], self._buf[:have - (self.cap - start)]))

    def envelope(self, seconds: float, n: int) -> np.ndarray:
        """최근 seconds초를 n칸으로 나눈 칸별 최대 크기 (0~1)."""
        x = self.last(seconds)
        out = np.zeros(n, np.float32)
        if x.size == 0:
            return out
        want = int(seconds * RATE)
        pad = want - x.size
        if pad > 0:
            x = np.concatenate((np.zeros(pad, np.float32), x))
        step = max(1, x.size // n)
        x = np.abs(x[:step * n]).reshape(n, step)
        return np.minimum(1.0, x.max(axis=1))

    def save_wav(self, path: Path, seconds: float) -> float:
        """최근 seconds초를 16bit 모노 WAV로. 저장한 길이(초)를 돌려준다."""
        x = self.last(seconds)
        peak = float(np.max(np.abs(x))) if x.size else 0.0
        gain = 0.9 / peak if peak > 1e-4 else 1.0
        pcm = np.clip(x * min(gain, 20.0), -1.0, 1.0)
        data = (pcm * 32767).astype("<i2").tobytes()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(data)
        return x.size / RATE


def to_48k(x16: np.ndarray) -> np.ndarray:
    """16kHz → 48kHz (스피커로 다시 듣기). 선형 보간."""
    if x16.size == 0:
        return np.zeros(0)
    t = np.arange(x16.size * DOWN) / DOWN
    return np.interp(t, np.arange(x16.size), x16.astype(np.float64))
