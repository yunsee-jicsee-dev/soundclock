import math

import numpy as np
import pytest

from conftest import lcg_noise, sine
from soundclock.pitch import AdaptiveGate, note_of, rms_dbfs, yin


@pytest.mark.parametrize("f", [82.41, 110.0, 261.63, 440.0, 1046.5, 2093.0, 3000.0])
def test_yin_sine_within_1_cent(f):
    r = yin(sine(f, 2048), 48000)
    assert r.aperiodicity < 0.2 and abs(1200 * math.log2(r.f0 / f)) <= 1.0


def test_yin_sawtooth_no_octave_error():
    t = np.arange(2048) / 48000
    saw = 0.4 * (2 * ((220 * t) % 1.0) - 1)
    assert abs(1200 * math.log2(yin(saw, 48000).f0 / 220)) <= 10


def test_yin_noise_and_dc_are_aperiodic():
    assert yin(lcg_noise(2048), 48000).aperiodicity >= 0.2
    r = yin(np.full(2048, 0.3), 48000)
    assert r.f0 is None or r.aperiodicity >= 0.2


def test_yin_silence():
    assert yin(np.zeros(2048), 48000).f0 is None


def test_note_of():
    a = note_of(440.0)
    assert (a.name, a.cents, a.solfege) == ("A4", 0, "라")
    c = note_of(523.25)
    assert (c.name, c.cents, c.solfege) == ("C5", 0, "도")
    s = note_of(466.16)
    assert (s.letter, s.solfege) == ("A#", None)
    assert note_of(445.0).cents == 20 and note_of(1046.5).name == "C6"


def test_note_of_respects_a4_reference():
    assert note_of(442.0, a4_hz=442.0).cents == 0 and note_of(440.0, a4_hz=442.0).cents == -8


def test_rms_dbfs():
    assert abs(rms_dbfs(sine(1000, 4800, amp=1.0)) + 3.01) < 0.05 and rms_dbfs(np.zeros(10)) == -120.0


def test_adaptive_gate():
    g = AdaptiveGate()
    for i in range(500):
        v = g.update(-70.0, i * 0.0213)
    assert v == -45.0
    g2 = AdaptiveGate()
    for i in range(500):
        v = g2.update(-40.0, i * 0.0213)
    assert abs(v - (-28.0)) < 1e-9


def test_adaptive_gate_forgets_old_noise():
    g = AdaptiveGate()
    for i in range(500):
        g.update(-30.0, i * 0.02)                # 10초 동안 시끄러움
    for i in range(600):
        v = g.update(-70.0, 10.0 + i * 0.02)     # 그 뒤 12초 조용함
    assert v == -45.0


def test_adaptive_gate_ignores_periodic_frames():
    g = AdaptiveGate()
    for i in range(500):
        v = g.update(-9.0, i * 0.0213, periodic=True)     # 10초 넘게 이어지는 휘파람
    assert v == -45.0                                     # 소리 자체가 바닥이 되면 안 됨
    for i in range(100):
        v = g.update(-50.0, 11.0 + i * 0.0213, periodic=False)
    assert abs(v - (-38.0)) < 1e-9


def test_gate_ignores_a_lone_onset_frame():
    g = AdaptiveGate()
    g.update(-12.0, 0.0, periodic=False)                  # 소리가 시작되는 순간의 프레임 하나
    for i in range(1, 100):
        v = g.update(-9.0, i * 0.0213, periodic=True)
    assert v == -45.0                                     # 잡음 표본이 1초 분량(47개)은 돼야 믿음
