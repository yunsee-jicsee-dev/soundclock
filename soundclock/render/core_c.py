"""liblcdcore.so를 ctypes로 감싼 것. ctypes 호출 동안에는 GIL이 풀린다."""
from __future__ import annotations

import ctypes
from pathlib import Path

import numpy as np

_U16 = np.ctypeslib.ndpointer(dtype=np.uint16, flags="C_CONTIGUOUS")
_U8 = np.ctypeslib.ndpointer(dtype=np.uint8, flags="C_CONTIGUOUS")
_I = ctypes.c_int
_C = ctypes.c_uint16


class CCore:
    name = "c"

    def __init__(self, lib_path: Path):
        lib = ctypes.CDLL(str(lib_path))
        sig = {
            "lc_fill": [_U16, _I, _I, _C],
            "lc_fill_rect": [_U16, _I, _I, _I, _I, _I, _I, _C],
            "lc_blend_rect": [_U16, _I, _I, _I, _I, _I, _I, _C, _I],
            "lc_blit_mask": [_U16, _I, _I, _I, _I, _U8, _I, _I, _C],
            "lc_bars": [_U16, _I, _I, _I, _I, _I, _I, _I, _I, _U8, _U8, _C, _C, _C],
            "lc_sector": [_U16, _I, _I, _I, _I, _I, _I, _I, _I, _C],
            "lc_line": [_U16, _I, _I, _I, _I, _I, _I, _C],
            "lc_compose_h": [_U16, _U16, _U16, _I, _I, _I],
            "lc_crossfade": [_U16, _U16, _U16, _I, _I],
            "lc_pack_be": [_U16, _U8, _I],
            "lc_spi_open": [ctypes.c_char_p, _I],
            "lc_spi_write": [_I, ctypes.c_char_p, _I, _I],
            "lc_spi_close": [_I],
        }
        for fname, args in sig.items():
            fn = getattr(lib, fname)
            fn.argtypes = args
            fn.restype = _I if fname in ("lc_spi_open", "lc_spi_write") else None
        self._lib = lib

    @staticmethod
    def _hw(fb: np.ndarray) -> tuple[int, int]:
        h, w = fb.shape
        return w, h

    def fill(self, fb, c):
        w, h = self._hw(fb)
        self._lib.lc_fill(fb, w, h, c)

    def fill_rect(self, fb, x, y, w, h, c):
        fw, fh = self._hw(fb)
        self._lib.lc_fill_rect(fb, fw, fh, x, y, w, h, c)

    def blend_rect(self, fb, x, y, w, h, c, alpha):
        fw, fh = self._hw(fb)
        self._lib.lc_blend_rect(fb, fw, fh, x, y, w, h, c, alpha)

    def blit_mask(self, fb, x, y, mask, c):
        fw, fh = self._hw(fb)
        m = np.ascontiguousarray(mask, dtype=np.uint8)
        mh, mw = m.shape
        self._lib.lc_blit_mask(fb, fw, fh, x, y, m, mw, mh, c)

    def bars(self, fb, x, y, bw, gap, maxh, levels_u8, peaks_u8, c_bar, c_peak, c_dim):
        fw, fh = self._hw(fb)
        lv = np.ascontiguousarray(levels_u8, dtype=np.uint8)
        pk = np.ascontiguousarray(peaks_u8, dtype=np.uint8)
        self._lib.lc_bars(fb, fw, fh, x, y, bw, gap, maxh, len(lv), lv, pk, c_bar, c_peak, c_dim)

    def sector(self, fb, cx16, cy16, rin16, rout16, a0_mdeg, a1_mdeg, c):
        fw, fh = self._hw(fb)
        self._lib.lc_sector(fb, fw, fh, cx16, cy16, rin16, rout16, a0_mdeg, a1_mdeg, c)

    def line(self, fb, x0, y0, x1, y1, c):
        fw, fh = self._hw(fb)
        self._lib.lc_line(fb, fw, fh, x0, y0, x1, y1, c)

    def compose_h(self, dst, a, b, offset):
        w, h = self._hw(dst)
        self._lib.lc_compose_h(dst, a, b, w, h, offset)

    def crossfade(self, dst, a, b, alpha):
        self._lib.lc_crossfade(dst, a, b, dst.size, alpha)

    def pack_be(self, fb) -> bytes:
        out = np.empty(fb.size * 2, dtype=np.uint8)
        self._lib.lc_pack_be(np.ascontiguousarray(fb), out, fb.size)
        return out.tobytes()

    # SPI (하드웨어 전송)
    def spi_open(self, path: str, speed_hz: int) -> int:
        fd = self._lib.lc_spi_open(path.encode(), speed_hz)
        if fd < 0:
            raise OSError(-fd, f"SPI 장치를 열 수 없어요: {path}")
        return fd

    def spi_write(self, fd: int, data: bytes, speed_hz: int) -> None:
        r = self._lib.lc_spi_write(fd, data, len(data), speed_hz)
        if r < 0:
            raise OSError(-r, "SPI 전송 실패")

    def spi_close(self, fd: int) -> None:
        self._lib.lc_spi_close(fd)
