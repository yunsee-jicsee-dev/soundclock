"""lcdcore.c와 같은 규칙을 numpy로 구현한 것 (C 모듈이 없을 때 대체용, 테스트 기준)."""
from __future__ import annotations

import math

import numpy as np


def _clip(v: int, lo: int, hi: int) -> int:
    return lo if v < lo else (hi if v > hi else v)


def _blend(dst: np.ndarray, src, a) -> np.ndarray:
    """채널마다 (src*a + dst*(255-a) + 127) // 255."""
    d = dst.astype(np.int32)
    s = np.asarray(src, dtype=np.int32)
    a = np.asarray(a, dtype=np.int32)
    out = np.zeros(d.shape, dtype=np.int32)
    for shift, mask in ((11, 31), (5, 63), (0, 31)):
        sc = (s >> shift) & mask
        dc = (d >> shift) & mask
        out |= ((sc * a + dc * (255 - a) + 127) // 255) << shift
    return out.astype(np.uint16)


def _round_away(v: float) -> int:
    return math.floor(v + 0.5) if v >= 0 else -math.floor(-v + 0.5)


def _floordiv16(v: int) -> int:
    return v // 16


class NumpyCore:
    name = "numpy"

    def fill(self, fb, c):
        fb[:, :] = c

    @staticmethod
    def _rect(fb, x, y, w, h):
        fh, fw = fb.shape
        x0, x1 = _clip(x, 0, fw), _clip(x + w, 0, fw)
        y0, y1 = _clip(y, 0, fh), _clip(y + h, 0, fh)
        if x0 >= x1 or y0 >= y1:
            return None
        return slice(y0, y1), slice(x0, x1)

    def fill_rect(self, fb, x, y, w, h, c):
        r = self._rect(fb, x, y, w, h)
        if r:
            fb[r] = c

    def blend_rect(self, fb, x, y, w, h, c, alpha):
        r = self._rect(fb, x, y, w, h)
        if r:
            fb[r] = _blend(fb[r], c, _clip(alpha, 0, 255))

    def blit_mask(self, fb, x, y, mask, c):
        m = np.asarray(mask, dtype=np.uint8)
        mh, mw = m.shape
        r = self._rect(fb, x, y, mw, mh)
        if not r:
            return
        ys, xs = r
        sub = m[ys.start - y:ys.stop - y, xs.start - x:xs.stop - x]
        fb[r] = _blend(fb[r], c, sub)

    def bars(self, fb, x, y, bw, gap, maxh, levels_u8, peaks_u8, c_bar, c_peak, c_dim):
        for i in range(len(levels_u8)):
            bx = x + i * (bw + gap)
            self.fill_rect(fb, bx, y, bw, maxh, c_dim)
            hb = int(levels_u8[i]) * maxh // 255
            self.fill_rect(fb, bx, y + maxh - hb, bw, hb, c_bar)
            if peaks_u8[i] > 0:
                ph = int(peaks_u8[i]) * maxh // 255
                row = max(y, y + maxh - ph - 2)
                self.fill_rect(fb, bx, row, bw, 2, c_peak)

    def sector(self, fb, cx16, cy16, rin16, rout16, a0_mdeg, a1_mdeg, c):
        if rout16 <= 0 or rout16 < rin16:
            return
        sweep = a1_mdeg - a0_mdeg
        if sweep <= 0:
            return
        full, small = sweep >= 360000, sweep <= 180000
        t0 = (a0_mdeg % 360000) * (math.pi / 180000.0)
        t1 = (a1_mdeg % 360000) * (math.pi / 180000.0)
        v0x, v0y = _round_away(math.sin(t0) * 16384.0), _round_away(-math.cos(t0) * 16384.0)
        v1x, v1y = _round_away(math.sin(t1) * 16384.0), _round_away(-math.cos(t1) * 16384.0)
        fh, fw = fb.shape
        px0 = _clip(_floordiv16(cx16 - rout16) - 1, 0, fw)
        px1 = _clip(_floordiv16(cx16 + rout16) + 2, 0, fw)
        py0 = _clip(_floordiv16(cy16 - rout16) - 1, 0, fh)
        py1 = _clip(_floordiv16(cy16 + rout16) + 2, 0, fh)
        if px0 >= px1 or py0 >= py1:
            return
        px = np.arange(px0, px1, dtype=np.int64)
        py = np.arange(py0, py1, dtype=np.int64)
        sub = 2 + 4 * np.arange(4, dtype=np.int64)
        dx = (px[None, :, None, None] * 16 + sub[None, None, None, :]) - cx16       # (1, W, 1, 4)
        dy = (py[:, None, None, None] * 16 + sub[None, None, :, None]) - cy16       # (H, 1, 4, 1)
        d2 = dx * dx + dy * dy
        inside = (d2 >= rin16 * rin16) & (d2 <= rout16 * rout16)
        if not full:
            if small:
                ang = ((v0x * dy - v0y * dx) >= 0) & ((dx * v1y - dy * v1x) >= 0)
            else:
                ang = ~(((v1x * dy - v1y * dx) > 0) & ((dx * v0y - dy * v0x) > 0))
            inside &= ang
        count = inside.sum(axis=(2, 3))
        alpha = count * 255 // 16
        region = fb[py0:py1, px0:px1]
        blended = _blend(region, c, alpha)
        fb[py0:py1, px0:px1] = np.where(count > 0, blended, region)

    def line(self, fb, x0, y0, x1, y1, c):
        fh, fw = fb.shape
        dx, sx = abs(x1 - x0), (1 if x0 < x1 else -1)
        dy, sy = -abs(y1 - y0), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            if 0 <= x0 < fw and 0 <= y0 < fh:
                fb[y0, x0] = c
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def compose_h(self, dst, a, b, offset):
        w = dst.shape[1]
        off = _clip(offset, 0, w)
        dst[:, :w - off] = a[:, off:]
        dst[:, w - off:] = b[:, :off]

    def crossfade(self, dst, a, b, alpha):
        dst[...] = _blend(a, b, _clip(alpha, 0, 255))

    def pack_be(self, fb) -> bytes:
        return np.asarray(fb, dtype=np.uint16).astype(">u2").tobytes()
