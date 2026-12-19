"""소리 입력: PipeWire의 parec을 자식 프로세스로 띄워 float32 샘플을 RingBuffer에 넣는다.

마이크가 빠지거나 parec이 죽으면 1 → 2 → 5초 간격으로 다시 연결하고,
3초 넘게 소리가 안 들어오면 status가 "missing"이 된다(앱이 LCD에 "마이크 없음" 표시).
"""
from __future__ import annotations

import json
import logging
import select
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

log = logging.getLogger(__name__)

BACKOFF = (1.0, 2.0, 5.0)
MISSING_AFTER_S = 3.0
CHUNK_BYTES = 4096
READ_WAIT_S = 0.5
_CAMERA_WORDS = ("camera", "webcam", "web cam")


@dataclass(frozen=True)
class SourceInfo:
    name: str
    description: str
    is_monitor: bool


def parse_pactl_json(text: str) -> list[SourceInfo]:
    """`pactl --format=json list sources` 출력 → SourceInfo 목록 (읽을 수 없으면 빈 목록)."""
    try:
        items = json.loads(text)
    except (ValueError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str):
            continue
        name = it["name"]
        mon = it.get("monitor_of_sink")
        is_monitor = bool(mon) if mon is not None else name.endswith(".monitor")
        out.append(SourceInfo(name, str(it.get("description") or name), is_monitor))
    return out


def list_sources() -> list[SourceInfo]:
    try:
        r = subprocess.run(["pactl", "--format=json", "list", "sources"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_pactl_json(r.stdout) if r.returncode == 0 else []


def pick_device(sources: list[SourceInfo], mode: str, mic_match: str) -> str:
    if mode == "desktop":
        return "@DEFAULT_MONITOR@"
    mics = [s for s in sources if not s.is_monitor]
    if mic_match:
        m = mic_match.lower()
        for s in mics:
            if m in s.name.lower() or m in s.description.lower():
                return s.name
    for s in mics:
        if any(w in s.description.lower() for w in _CAMERA_WORDS):
            return s.name
    return "@DEFAULT_SOURCE@"


def parec_argv(device: str) -> list[str]:
    return ["parec", f"--device={device}", "--format=float32le", "--rate=48000",
            "--channels=1", "--raw", "--latency-msec=20"]


def bytes_to_samples(chunk: bytes, carry: bytes) -> tuple[np.ndarray, bytes]:
    """4바이트(float32) 단위로 자르고 남은 조각은 다음 번으로 넘긴다."""
    data = carry + chunk
    n = len(data) // 4 * 4
    return np.frombuffer(data[:n], dtype="<f4").astype(np.float32), data[n:]


def list_inputs_text() -> str:
    sources = list_sources()
    if not sources:
        return "소리 입력 장치를 찾지 못했어요. pactl이 있는지, PipeWire가 돌고 있는지 확인해 주세요."
    lines = ["소리 입력 장치 (pactl):"]
    picked = pick_device(sources, "mic", "")
    for s in sources:
        kind = "모니터" if s.is_monitor else "마이크"
        mark = "  ← 마이크 모드 기본값" if s.name == picked else ""
        lines.append(f"  [{kind}] {s.description}\n           {s.name}{mark}")
    lines.append("다른 장치를 쓰려면 config.toml의 [audio] mic_match에 이름이나 설명의 일부를 적어 주세요.")
    return "\n".join(lines)


def _close_proc(proc) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=1.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        if proc.stdout is not None:
            proc.stdout.close()
    except Exception:
        pass


class AudioSource(threading.Thread):
    def __init__(self, buf, get_mode: Callable[[], tuple[str, str]], spawn=subprocess.Popen,
                 list_sources: Callable[[], list[SourceInfo]] = list_sources,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] | None = None):
        super().__init__(name="soundclock-audio", daemon=True)
        self.buf, self.get_mode, self.spawn, self.list_sources, self.clock = buf, get_mode, spawn, list_sources, clock
        self._stop_evt = threading.Event()
        self.sleep = sleep if sleep is not None else self._stop_evt.wait   # 기본은 stop()으로 깰 수 있는 대기
        self.last_audio_at = clock()
        self.status = "connecting"
        self.backoff_index = 0
        self._proc = None
        self._proc_started = 0.0
        self._carry = b""
        self._restart_req = False
        self._lock = threading.Lock()

    # ── 다른 스레드에서 부르는 것 ────────────────────────────────────────
    def stop(self) -> None:
        self._stop_evt.set()
        with self._lock:
            proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    def restart(self) -> None:
        """다음 step에서 지금 모드로 바로(백오프 없이) 다시 연다."""
        with self._lock:
            self._restart_req = True
            proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    # ── 소리 스레드 ───────────────────────────────────────────────────
    def run(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.step()
            except Exception:                       # 예상 못 한 오류에도 스레드는 살아 있어야 함
                log.exception("소리 입력 오류")
                self._drop_proc()
                self.sleep(1.0)
        self._drop_proc()

    def step(self) -> None:
        with self._lock:
            restart, self._restart_req = self._restart_req, False
        if restart:
            self._drop_proc()
            self.backoff_index = 0
        if self._proc is None:
            if self.backoff_index > 0:
                self.sleep(BACKOFF[min(self.backoff_index - 1, len(BACKOFF) - 1)])
            if not self._stop_evt.is_set():
                self._open()
        if self._proc is not None:
            self._read_once()
        if self.clock() - self.last_audio_at >= MISSING_AFTER_S:
            self.status = "missing"

    def _open(self) -> None:
        mode, match = self.get_mode()
        try:
            sources = self.list_sources()
        except Exception:
            sources = []
        device = pick_device(sources, mode, match)
        try:
            proc = self.spawn(parec_argv(device), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as e:
            log.warning("parec을 실행하지 못했어요: %s", e)
            self.backoff_index += 1
            return
        with self._lock:
            self._proc = proc
        self._proc_started = self.clock()
        self._carry = b""

    def _read_once(self) -> None:
        proc = self._proc
        if not self._readable(proc):
            # 살아 있는데 소리가 안 나오면(스트림이 멈춤) 끊고 다시 연결
            if self.clock() - max(self.last_audio_at, self._proc_started) >= MISSING_AFTER_S:
                self._drop_proc()
                self.backoff_index += 1
            return
        try:
            chunk = proc.stdout.read1(CHUNK_BYTES)
        except (OSError, ValueError):
            chunk = b""
        if chunk:
            samples, self._carry = bytes_to_samples(chunk, self._carry)
            if samples.size:
                self.buf.write(samples)
                self.last_audio_at = self.clock()
                self.status = "ok"
                self.backoff_index = 0
            return
        self._drop_proc()                            # EOF: parec이 끝남
        with self._lock:
            restart, self._restart_req = self._restart_req, False
        if restart:
            self.backoff_index = 0
        else:
            self.backoff_index += 1

    @staticmethod
    def _readable(proc) -> bool:
        try:
            fd = proc.stdout.fileno()
        except Exception:                            # 테스트용 가짜 파이프
            return True
        try:
            ready, _, _ = select.select([fd], [], [], READ_WAIT_S)
        except (OSError, ValueError):
            return True
        return bool(ready)

    def _drop_proc(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None:
            _close_proc(proc)
