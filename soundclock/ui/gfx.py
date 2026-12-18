"""앱 화면이 같이 쓰는 그리기 도우미: RGB565 색 섞기·그러데이션 표, 큰 글자, 픽셀 그림 바로 쓰기,
반 칸 단위로 부드럽게 그리는 둥근 상자·원 (움직이는 막대·스위치가 계단 없이 미끄러지게)."""
from __future__ import annotations

import numpy as np

from ..render.aa import (SWITCH_H, SWITCH_W, blit_cover, meter, mix, pack, q8, round_rect, rr_mask, slide_bar,
                         switch, text_cover, tri_mask, unpack)
from ..render.pages import _faces, _text

__all__ = ["SWITCH_H", "SWITCH_W", "big", "blit_cover", "frame_box", "lut", "meter", "mix", "pack", "paint", "q8",
           "round_rect", "rr_mask", "slide_bar", "switch", "text_cover", "tri_mask", "unpack"]


_LUTS: dict = {}


def lut(theme, n: int = 64) -> np.ndarray:
    """0 = 바탕 → 중간 = 글자색 → 끝 = 강조색. uint16 n칸."""
    key = (theme.bg, theme.fg, theme.accent, n)
    out = _LUTS.get(key)
    if out is None:
        out = np.zeros(n, np.uint16)
        for i in range(n):
            p = i / (n - 1)
            out[i] = mix(theme.bg, theme.fg, p * 2) if p < 0.5 else mix(theme.fg, theme.accent, (p - 0.5) * 2)
        _LUTS[key] = out
    return out


def paint(fb: np.ndarray, x: int, y: int, img: np.ndarray, theme, n: int = 64) -> None:
    """0~1 그림(h×w)을 테마 그러데이션으로 fb에 바로 쓴다 (화면 밖은 자른다)."""
    h, w = img.shape
    H, W = fb.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x0 >= x1 or y0 >= y1:
        return
    idx = np.clip((img[y0 - y:y1 - y, x0 - x:x1 - x] * (n - 1)).astype(np.int32), 0, n - 1)
    fb[y0:y1, x0:x1] = lut(theme, n)[idx]


def big(scr, fb, v, s: str, x: int, y: int, color: int, align: str = "left", size: int = 22) -> None:
    """픽셀 글꼴 두 배 크기 (음이름·숫자 등)."""
    ui, _ = _faces(v.lang)
    _text(scr.core, scr.fonts, fb, s, x, y, (ui[0], size), color, align)


def frame_box(core, fb, x, y, w, h, color) -> None:
    core.fill_rect(fb, x, y, w, 1, color)
    core.fill_rect(fb, x, y + h - 1, w, 1, color)
    core.fill_rect(fb, x, y, 1, h, color)
    core.fill_rect(fb, x + w - 1, y, 1, h, color)
