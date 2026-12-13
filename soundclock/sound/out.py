"""스피커로 소리 내기: pacat을 필요할 때만 켜고, 섞는 스레드가 10ms씩 써 넣는다.

- 낼 소리가 5초 동안 없으면 pacat을 끈다.
- busy(): 소리를 내는 중이거나 끝난 뒤 0.3초 안 → 소리 명령(박수·멜로디 등)을 멈춘다 (자기 소리 무시).
- pacat이 없거나 실패하면 조용히 넘어간다 (error에 까닭). 그때는 busy가 아니다.
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from typing import Callable

import numpy as np

from .tones import RATE

log = logging.getLogger(__name__)

BLOCK = RATE // 100            # 10ms
IDLE_CLOSE_S = 5.0
TAIL_S = 0.3
PACAT = ["pacat", "--playback", "--format=float32le", "--rate=48000", "--channels=1", "--latency-msec=30",
         "--client-name=soundclock", "--stream-name=soundclock"]


def _spawn():
    return subprocess.Popen(PACAT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class SoundOut:
    def __init__(self, volume: float = 0.6, spawn: Callable | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.volume = volume
        self.spawn = spawn or _spawn
        self.clock = clock
        self.error = ""
        self._proc = None
        self._voices: list[list] = []          # [샘플, 위치]
        self._lock = threading.Lock()
        self._quiet_until = 0.0
        self._last_sound = 0.0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.played = 0                        # 시험용: 써 넣은 블록 수

    # ── 바깥에서 ──
    def play(self, samples: np.ndarray) -> None:
        x = np.asarray(samples, dtype=np.float64)
        if x.size == 0:
            return
        now = self.clock()
        with self._lock:
            self._voices.append([x, 0])
            self._quiet_until = max(self._quiet_until, now + x.size / RATE + TAIL_S)
        self._wake.set()

    def stop_all(self) -> None:
        with self._lock:
            self._voices.clear()

    @property
    def playing(self) -> bool:
        with self._lock:
            return bool(self._voices)

    def busy(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        with self._lock:
            return bool(self._voices) or now < self._quiet_until

    # ── 섞기 ──
    def mix_block(self) -> np.ndarray | None:
        """다음 10ms. 낼 것이 없으면 None."""
        with self._lock:
            if not self._voices:
                return None
            out = np.zeros(BLOCK)
            keep = []
            for v in self._voices:
                x, pos = v
                chunk = x[pos:pos + BLOCK]
                out[:chunk.size] += chunk
                v[1] = pos + BLOCK
                if v[1] < x.size:
                    keep.append(v)
            self._voices = keep
        return np.clip(out * self.volume, -1.0, 1.0)

    def step(self) -> bool:
        """블록 하나를 써 넣는다. 썼으면 True."""
        block = self.mix_block()
        now = self.clock()
        if block is None:
            if self._proc is not None and now - self._last_sound > IDLE_CLOSE_S:
                self._close()
            return False
        self._last_sound = now
        if self._proc is None:
            try:
                self._proc = self.spawn()
                self.error = ""
            except (OSError, ValueError) as e:
                self.error = f"pacat: {e}"[:60]
                self._fail()
                return False
        try:
            self._proc.stdin.write(block.astype(np.float32).tobytes())
            self._proc.stdin.flush()
            self.played += 1
        except (OSError, ValueError, AttributeError) as e:
            self.error = f"pacat: {e}"[:60]
            self._close()
            self._fail()
            return False
        return True

    def _fail(self) -> None:
        """스피커가 없으면 소리는 버리고 자기 소리 무시도 하지 않는다."""
        with self._lock:
            self._voices.clear()
            self._quiet_until = 0.0

    def _close(self) -> None:
        p, self._proc = self._proc, None
        if p is None:
            return
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.terminate()
        except Exception:
            pass

    # ── 스레드 ──
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="soundclock-sound", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.step():
                self._wake.wait(0.2)
                self._wake.clear()

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._close()
