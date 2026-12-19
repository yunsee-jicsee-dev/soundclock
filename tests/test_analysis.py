import numpy as np

from conftest import sine
from soundclock import dsp
from soundclock.analysis import Analyzer, RingBuffer
from soundclock.config import AudioConfig


def feed(an, buf, x, t0=0.0):
    frames, t = [], t0
    for i in range(0, len(x) - 1023, 1024):
        buf.write(x[i:i + 1024])
        t += 1024 / 48000
        frames.append(an.process(buf, t, 1024 / 48000, last_audio_at=t))
    return frames


def test_ring_buffer_pads_and_wraps():
    rb = RingBuffer(8)
    rb.write(np.array([1.0, 2.0, 3.0]))
    assert rb.latest(5).tolist() == [0, 0, 1, 2, 3] and rb.total_written == 3
    rb.write(np.arange(4.0, 12.0))                      # 8개 더 → 앞부분은 밀려남
    assert rb.latest(8).tolist() == [4, 5, 6, 7, 8, 9, 10, 11] and rb.total_written == 11


def test_a4_tone_is_voiced_and_named():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    f = feed(an, buf, sine(440, 48000 // 2))[-1]
    assert f.voiced and f.note.name == "A4" and abs(f.note.cents) <= 2
    k = int(np.argmax(f.bands))
    assert dsp.band_edge(48000, k, 32) <= 440 < dsp.band_edge(48000, k + 1, 32)
    assert len(f.bands) == 32 and 0 < f.overall <= 1 and not f.stale


def test_silence_unvoiced():
    f = feed(Analyzer(AudioConfig()), RingBuffer(8192), np.zeros(24000))[-1]
    assert not f.voiced and f.hz_display is None and f.note is None


def test_stale_after_3s_without_audio():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    f = an.process(buf, now=10.0, dt=0.02, last_audio_at=6.5)
    assert f.stale and max(f.bands) == 0.0 and f.t == 10.0


def test_gain_turns_down_for_loud_input():
    fr = feed(Analyzer(AudioConfig()), RingBuffer(8192), 0.9 * np.sign(sine(300, 48000 * 2)))
    assert fr[-1].gain_db < fr[0].gain_db


def test_display_hz_is_median_and_resets_after_unvoiced():
    an, buf = Analyzer(AudioConfig()), RingBuffer(8192)
    feed(an, buf, sine(440, 24000))
    quiet = feed(an, buf, np.zeros(24000), t0=0.5)[-1]
    assert quiet.hz_display is None
    f = feed(an, buf, sine(880, 4096 * 2), t0=1.0)[-1]
    assert f.note.name == "A5"


def test_quiet_tone_below_gate_is_unvoiced():
    f = feed(Analyzer(AudioConfig()), RingBuffer(8192), sine(440, 24000, amp=0.003))[-1]
    assert f.level_db < f.gate_db and not f.voiced


def test_long_steady_whistle_stays_voiced():
    fr = feed(Analyzer(AudioConfig()), RingBuffer(8192), sine(1046.5, 48000 * 12))
    assert all(f.voiced for f in fr[5:]) and fr[-1].note.name == "C6"
