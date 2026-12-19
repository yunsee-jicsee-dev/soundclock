from pathlib import Path

import numpy as np

from soundclock.analysis import RingBuffer
from soundclock.hw.audio import (BACKOFF, MISSING_AFTER_S, AudioSource, SourceInfo, bytes_to_samples, list_inputs_text,
                                 parec_argv, parse_pactl_json, pick_device)

FIX = Path(__file__).resolve().parent / "fixtures" / "pactl_sources.json"


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def advance(self, s):
        self.sleeps.append(s)
        self.now += s


class _Out:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read1(self, n):
        return self.chunks.pop(0) if self.chunks else b""

    def close(self):
        pass


class DeadProc:
    """stdout이 바로 EOF."""

    def __init__(self):
        self.stdout = _Out([])
        self.killed = False

    def poll(self):
        return 1

    def terminate(self):
        self.killed = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 1


class LiveProc(DeadProc):
    """float32 데이터를 내놓는다 (seconds초 분량, 1024샘플씩)."""

    def __init__(self, seconds=2):
        super().__init__()
        n = int(48000 * seconds) // 1024
        self.stdout = _Out([np.full(1024, 0.25, "<f4").tobytes()] * n)

    def poll(self):
        return None


class ScriptedSpawn:
    def __init__(self, procs):
        self.procs = list(procs)
        self.argvs = []

    def __call__(self, argv, **kw):
        self.argvs.append(argv)
        return self.procs.pop(0)


def test_parse_pactl_json_monitor_detection():
    src = parse_pactl_json(FIX.read_text())
    assert [s.is_monitor for s in src] == [True, False, False, True]
    assert src[2] == SourceInfo("alsa_input.usb-Sonix_Technology_Co.__Ltd._HD_Web_Camera_SN0001-02.mono-fallback",
                                "HD Web Camera Analog Stereo", False)
    assert parse_pactl_json("not json") == [] and parse_pactl_json("{}") == []


def test_pick_device():
    src = parse_pactl_json(FIX.read_text())
    webcam = next(s for s in src if "Camera" in s.description).name
    assert pick_device(src, "mic", "") == webcam
    assert pick_device(src, "mic", "usb video") == next(s for s in src if "USB Video" in s.description).name
    assert pick_device(src, "mic", "buds") == webcam             # 모니터는 마이크로 고르지 않음
    assert pick_device(src, "desktop", "") == "@DEFAULT_MONITOR@"
    assert pick_device([], "mic", "") == "@DEFAULT_SOURCE@"


def test_parec_argv_exact():
    assert parec_argv("x") == ["parec", "--device=x", "--format=float32le", "--rate=48000",
                               "--channels=1", "--raw", "--latency-msec=20"]


def test_bytes_to_samples_carries_partial():
    raw = np.arange(5, dtype="<f4").tobytes()
    a, carry = bytes_to_samples(raw[:7], b"")
    b, carry2 = bytes_to_samples(raw[7:], carry)
    assert a.tolist() == [0.0] and b.tolist() == [1, 2, 3, 4] and carry2 == b""


def test_source_lost_and_recovered():                   # Review Focus 1
    clock = FakeClock()
    procs = ScriptedSpawn([DeadProc(), DeadProc(), DeadProc(), LiveProc(seconds=2)])
    buf = RingBuffer(8192)
    src = AudioSource(buf, lambda: ("mic", ""), spawn=procs, list_sources=lambda: [],
                      clock=clock, sleep=clock.advance)
    for _ in range(3):
        src.step()                                      # 첫 연결은 바로, 실패 뒤에만 기다림
    assert clock.sleeps == [1.0, 2.0] and src.status == "missing"
    src.step()
    assert clock.sleeps == [1.0, 2.0, 5.0] and src.status == "ok"
    assert src.last_audio_at == clock.now and src.backoff_index == 0
    assert buf.total_written == 1024 and procs.argvs[-1][1] == "--device=@DEFAULT_SOURCE@"
    assert BACKOFF == (1.0, 2.0, 5.0) and MISSING_AFTER_S == 3.0


def test_backoff_stays_at_five_seconds_and_spawn_error_counts():
    clock = FakeClock()

    def broken(argv, **kw):
        raise FileNotFoundError("parec")

    src = AudioSource(RingBuffer(4096), lambda: ("mic", ""), spawn=broken, list_sources=lambda: [],
                      clock=clock, sleep=clock.advance)
    for _ in range(5):
        src.step()
    assert clock.sleeps == [1.0, 2.0, 5.0, 5.0] and src.status == "missing"


def test_restart_reopens_with_new_mode_without_backoff():
    clock = FakeClock()
    mode = ["mic"]
    procs = ScriptedSpawn([LiveProc(seconds=1), LiveProc(seconds=1)])
    src = AudioSource(RingBuffer(8192), lambda: (mode[0], ""), spawn=procs, list_sources=lambda: [],
                      clock=clock, sleep=clock.advance)
    src.step()
    mode[0] = "desktop"
    src.restart()
    src.step()
    src.step()
    assert procs.argvs[-1][1] == "--device=@DEFAULT_MONITOR@" and clock.sleeps == [] and src.backoff_index == 0


def test_list_inputs_text_marks_kinds(monkeypatch):
    import soundclock.hw.audio as audio
    monkeypatch.setattr(audio, "list_sources", lambda: parse_pactl_json(FIX.read_text()))
    text = list_inputs_text()
    assert "HD Web Camera Analog Stereo" in text and "모니터" in text and "mic_match" in text
