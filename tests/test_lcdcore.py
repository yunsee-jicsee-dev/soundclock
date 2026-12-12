import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from soundclock.render.core import load_core, rgb565

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def cores():
    subprocess.run(["make", "-s", "-C", str(ROOT / "lcdcore")], check=True)
    c = load_core("c")
    n = load_core("numpy")
    assert (c.name, n.name) == ("c", "numpy")
    return c, n


def test_rgb565():
    assert rgb565(255, 255, 255) == 0xFFFF and rgb565(255, 0, 0) == 0xF800 and rgb565(0, 0, 255) == 0x001F


def test_blend_formula_exact(cores):
    for core in cores:
        fb = np.zeros((4, 4), np.uint16)
        core.blend_rect(fb, 0, 0, 4, 4, 0xFFFF, 128)
        assert fb[0, 0] == (16 << 11) | (32 << 5) | 16


def random_args_for(case, rng):
    def color():
        return int(rng.integers(0, 65536))

    def pos():
        return int(rng.integers(-20, 181))

    op = case % 5
    if op == 0:
        return SimpleNamespace(op="fill_rect", v=(pos(), pos(), int(rng.integers(0, 61)), int(rng.integers(0, 61)), color()))
    if op == 1:
        alpha = int(rng.choice([0, 255, 300, -5, int(rng.integers(0, 256))]))
        return SimpleNamespace(op="blend_rect", v=(pos(), pos(), int(rng.integers(0, 61)), int(rng.integers(0, 61)), color(), alpha))
    if op == 2:
        mh, mw = int(rng.integers(1, 40)), int(rng.integers(1, 40))
        mask = rng.choice(np.array([0, 255, 7, 128, 200], np.uint8), size=(mh, mw)).astype(np.uint8)
        return SimpleNamespace(op="blit_mask", v=(pos(), pos(), mask, color()))
    if op == 3:
        n = int(rng.integers(1, 41))
        lv = rng.integers(0, 256, n).astype(np.uint8)
        pk = rng.integers(0, 256, n).astype(np.uint8)
        return SimpleNamespace(op="bars", v=(pos(), pos(), int(rng.integers(1, 7)), int(rng.integers(0, 4)),
                                             int(rng.integers(0, 101)), lv, pk, color(), color(), color()))
    rin = int(rng.integers(0, 30 * 16))
    a0 = int(rng.integers(0, 360001))
    return SimpleNamespace(op="sector", v=(int(rng.integers(-320, 2881)), int(rng.integers(-320, 2881)), rin,
                                           rin + int(rng.integers(0, 50 * 16)), a0, a0 + int(rng.integers(0, 400001)),
                                           color()))


def test_random_ops_identical(cores):          # 연산 종류마다 200개씩, 화면 밖 좌표 포함
    c, n = cores
    rng = np.random.default_rng(7)
    for case in range(1000):
        a = rng.integers(0, 65536, (128, 160), dtype=np.uint16)
        b = a.copy()
        args = random_args_for(case, rng)
        getattr(c, args.op)(a, *args.v)
        getattr(n, args.op)(b, *args.v)
        assert np.array_equal(a, b), (case, args.op)


def test_compose_crossfade_pack(cores):
    for core in cores:
        a = np.full((2, 4), 1, np.uint16)
        b = np.full((2, 4), 2, np.uint16)
        d = np.empty_like(a)
        core.compose_h(d, a, b, 0)
        assert (d == 1).all()
        core.compose_h(d, a, b, 4)
        assert (d == 2).all()
        core.compose_h(d, a, b, 1)
        assert d[0].tolist() == [1, 1, 1, 2]
        core.compose_h(d, a, b, 99)                  # 범위 밖이면 잘라서
        assert (d == 2).all()
        assert core.pack_be(np.array([[0x1234]], np.uint16)) == b"\x12\x34"
        assert len(core.pack_be(np.zeros((128, 160), np.uint16))) == 40960


def test_crossfade_identical(cores):
    c, n = cores
    rng = np.random.default_rng(3)
    a = rng.integers(0, 65536, (128, 160), dtype=np.uint16)
    b = rng.integers(0, 65536, (128, 160), dtype=np.uint16)
    for alpha in (0, 1, 77, 128, 254, 255):
        d1, d2 = np.empty_like(a), np.empty_like(a)
        c.crossfade(d1, a, b, alpha)
        n.crossfade(d2, a, b, alpha)
        assert np.array_equal(d1, d2)
    c.crossfade(d1, a, b, 0)
    assert np.array_equal(d1, a)
    c.crossfade(d1, a, b, 255)
    assert np.array_equal(d1, b)


def test_sector_full_ring_symmetric(cores):
    for core in cores:
        fb = np.zeros((128, 160), np.uint16)
        core.sector(fb, 80 * 16, 64 * 16, 10 * 16, 40 * 16, 0, 360000, 0xFFFF)
        assert fb[64, 105] == fb[64, 55] == 0xFFFF            # 링 안쪽 (좌우 모두)
        assert fb[64, 80] == fb[64, 85] == 0                  # 안쪽 구멍


def test_sector_quarter_is_top_right(cores):
    for core in cores:
        fb = np.zeros((128, 160), np.uint16)
        core.sector(fb, 80 * 16, 64 * 16, 0, 40 * 16, 0, 90000, 0xFFFF)   # 12시 → 3시 (시계방향)
        assert fb[44, 100] == 0xFFFF and fb[84, 100] == 0 and fb[44, 60] == 0


def test_fallback_when_lib_missing(tmp_path):
    with pytest.warns(UserWarning):
        assert load_core("c", lib_path=tmp_path / "none.so").name == "numpy"


def test_line_matches_and_includes_endpoints(cores):
    c, n = cores
    rng = np.random.default_rng(7)
    for _ in range(300):
        x0, y0, x1, y1 = (int(v) for v in rng.integers(-40, 200, 4))
        col = int(rng.integers(1, 65536))
        a, b = np.zeros((128, 160), np.uint16), np.zeros((128, 160), np.uint16)
        c.line(a, x0, y0, x1, y1, col)
        n.line(b, x0, y0, x1, y1, col)
        assert np.array_equal(a, b)
    for core in cores:
        fb = np.zeros((128, 160), np.uint16)
        core.line(fb, 3, 4, 20, 9, 7)
        assert fb[4, 3] == 7 and fb[9, 20] == 7
        fb[:] = 0
        core.line(fb, 10, 5, 10, 15, 1)
        assert int(fb[:, 10].sum()) == 11 and int(fb.sum()) == 11
