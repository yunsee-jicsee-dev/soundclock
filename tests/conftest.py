import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pytest


@pytest.fixture(autouse=True)
def _zero_login_memory(tmp_path, monkeypatch):
    """제로 입력 칸 기억(zero_login.json)은 시험마다 따로 (집 폴더에 쓰지 않게)."""
    from soundclock.zero import logins
    monkeypatch.setattr(logins, "default_login_path", lambda: tmp_path / "zero_login.json")
    monkeypatch.setattr(logins, "_shared", {})


def sine(f, n, rate=48000, amp=0.5, phase_i=0):
    """C# 하네스와 같은 식: amp * sin(2π·f·i / rate)."""
    i = np.arange(n, dtype=np.float64) + phase_i
    return amp * np.sin(2.0 * np.pi * f * i / rate)


def lcg_noise(n, seed=12345, amp=0.25):
    """C# 하네스와 같은 LCG 잡음 (x = 1664525·x + 1013904223 mod 2^32)."""
    out = np.empty(n, dtype=np.float64)
    x = seed
    for i in range(n):
        x = (1664525 * x + 1013904223) % 4294967296
        out[i] = (x / 4294967296.0 - 0.5) * (2 * amp)
    return out


def make_frame(hz, t, voiced=True):
    """음 명령·화면 테스트용 분석 결과 한 장."""
    from soundclock.analysis import AnalysisFrame
    from soundclock.pitch import note_of
    return AnalysisFrame(t=t, level_db=-20.0 if voiced else -80.0, gate_db=-45.0, voiced=voiced,
                         f0=hz, aperiodicity=0.05 if voiced else 1.0,
                         hz_display=hz if voiced else None,
                         note=note_of(hz) if (voiced and hz) else None,
                         bands=(0.5,) * 32 if voiced else (0.0,) * 32,
                         overall=0.5 if voiced else 0.0, gain_db=6.0, stale=False)
