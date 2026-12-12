import json
from pathlib import Path

import numpy as np
import pytest

from conftest import lcg_noise, sine
from soundclock.dsp import (adjust_gain, band_center, band_edge, bands, freq_label, hann, hsv,
                            overall, smooth, spectrum)

G = json.loads((Path(__file__).parent / "golden" / "dsp_golden.json").read_text())
SIG = {
    "sine1k": sine(1000, 4096, amp=0.5),
    "chord": sine(220, 4096, amp=0.3) + sine(660, 4096, amp=0.2) + sine(5000, 4096, amp=0.1),
    "noise": lcg_noise(4096),
    "silence": np.zeros(4096),
}
TOL = dict(rtol=1e-9, atol=1e-12)


@pytest.mark.parametrize("name", list(SIG))
def test_spectrum_and_bands_match_csharp(name):
    mag = spectrum(SIG[name], hann(4096))
    np.testing.assert_allclose(mag, G[name]["mag"], **TOL)
    np.testing.assert_allclose(bands(mag, 48000, 6.0, 32), G[name]["bands32_g6"], **TOL)
    np.testing.assert_allclose(bands(mag, 48000, -10.0, 32), G[name]["bands32_gm10"], **TOL)
    np.testing.assert_allclose(bands(mag, 48000, 2.0, 5), G[name]["bands5_g2"], **TOL)


def test_window_and_band_edges_match_csharp():
    np.testing.assert_allclose(hann(8), G["hann8"], **TOL)
    np.testing.assert_allclose(hann(4096).sum(), G["hann4096_sum"], **TOL)
    np.testing.assert_allclose([band_edge(48000, i, 32) for i in range(33)], G["band_edges_48k_32"], **TOL)
    np.testing.assert_allclose([band_center(48000, i, 32) for i in range(32)], G["band_centers_48k_32"], **TOL)


def test_adjust_gain_sequence_matches_csharp():
    levels = [0.99] * 20 + [0.5] * 40 + [0.02] * 5 + [0.9] * 5 + [1.0] * 200
    g, out = 6.0, []
    for m in levels:
        g = adjust_gain(g, m, 0.03)
        out.append(g)
    np.testing.assert_allclose(out, G["adjust_gain"], **TOL)


def test_smooth_sequence_matches_csharp():
    level, target, out = np.zeros(4), np.array([0.0, 0.5, 1.0, 0.25]), []
    for _ in range(5):
        smooth(target, level, 0.03)
        out.append(level.copy())
    target = np.zeros(4)
    for _ in range(10):
        smooth(target, level, 0.05)
        out.append(level.copy())
    np.testing.assert_allclose(out, G["smooth"], **TOL)


def test_overall_hsv_freq_label_match_csharp():
    np.testing.assert_allclose([overall([]), overall([0.2, 0.4]), overall([1.5, -1, 0.5])], G["overall"], **TOL)
    hs = [(0, 1, 1), (120, 1, 1), (240, 0.5, 0.5), (-30, 1, 1), (725, 0.3, 0.9)]
    assert [list(hsv(*h)) for h in hs] == G["hsv"]
    assert [freq_label(f) for f in (40, 999.4, 999.6, 1000, 1550, 16000)] == G["freq_label"]


def test_bands_finite_on_extremes():
    sq = np.sign(sine(100, 4096, amp=1.0)) * 1.0          # 클리핑된 사각파
    for x in (sq, np.full(4096, 0.3), np.zeros(4096)):
        b = bands(spectrum(x, hann(4096)), 48000, 30.0, 32)
        assert np.all(np.isfinite(b)) and b.min() >= 0 and b.max() <= 1
