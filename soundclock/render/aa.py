"""부드러운 그리기 (안티에일리어싱): 1/8칸 위치의 둥근 상자·막대·원, 막대 밑만 뒤집히는 글자, 스위치·값 막대.

160×128 화면에서 움직이는 것이 정수 칸으로만 서면 멈출 때 한 칸씩 "뚝뚝" 끊겨 보인다.
위치를 1/8칸까지 살리고 가장자리를 덮인 만큼만 섞으면 끝까지 매끄럽게 선다.
칸에 딱 맞으면(멈췄을 때) 보통 정수 그림과 똑같다. lcdcore(C)와 numpy 코어 둘 다 쓴다.
"""
from __future__ import annotations

import math

import numpy as np


def unpack(c: int) -> tuple[int, int, int]:
    return ((c >> 11) & 0x1F) << 3, ((c >> 5) & 0x3F) << 2, (c & 0x1F) << 3


def pack(r: int, g: int, b: int) -> int:
    return ((int(r) & 0xF8) << 8) | ((int(g) & 0xFC) << 3) | (int(b) >> 3)


def mix(a: int, b: int, t: float) -> int:
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    ra, ga, ba = unpack(a)
    rb, gb, bb = unpack(b)
    return pack(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


# ── 둥근 상자 · 원 ──────────────────────────────────────────────────

_RR: dict = {}
_RR_MAX = 768


def q8(f: float) -> tuple[int, int]:
    """실수 좌표 → (정수 칸, 1/8 칸 0~7)."""
    i = math.floor(f)
    q = int(round((f - i) * 8))
    if q == 8:
        i, q = i + 1, 0
    return i, q


def rr_mask(w: int, h: int, r: float, qx: int = 0, qy: int = 0) -> np.ndarray:
    """둥근 상자의 덮임 마스크 (uint8). 상자는 마스크 안 (qx/8, qy/8)에서 시작한다.

    부호 있는 거리로 픽셀 가운데에서 가장자리까지 재서, 안쪽 반 칸 ~ 바깥 반 칸을 0~255로 섞는다.
    칸에 딱 맞으면(qx=qy=0, r=0) 보통 사각형과 똑같다."""
    key = (w, h, r, qx, qy)
    m = _RR.get(key)
    if m is not None:
        return m
    w, h = max(0, int(w)), max(0, int(h))
    mw, mh = w + (1 if qx else 0), h + (1 if qy else 0)
    if w == 0 or h == 0:
        m = np.zeros((max(1, mh), max(1, mw)), np.uint8)
    else:
        r = max(0.0, min(float(r), w / 2.0, h / 2.0))
        xs = np.arange(mw) + 0.5 - qx / 8.0 - w / 2.0
        ys = np.arange(mh) + 0.5 - qy / 8.0 - h / 2.0
        dx = np.abs(xs)[None, :] - (w / 2.0 - r)
        dy = np.abs(ys)[:, None] - (h / 2.0 - r)
        d = (np.hypot(np.maximum(dx, 0.0), np.maximum(dy, 0.0))
             + np.minimum(np.maximum(dx, dy), 0.0) - r)
        m = np.ascontiguousarray((np.clip(0.5 - d, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8))
    if len(_RR) >= _RR_MAX:
        _RR.clear()
    _RR[key] = m
    return m


def round_rect(core, fb, x: float, y: float, w: int, h: int, r: float, color: int) -> None:
    """(x, y)에서 w×h 둥근 상자 (반지름 r). x·y는 실수여도 된다 (1/8칸까지)."""
    ix, qx = q8(x)
    iy, qy = q8(y)
    core.blit_mask(fb, ix, iy, rr_mask(int(w), int(h), float(r), qx, qy), color)


def disc(core, fb, cx: float, cy: float, r: float, color: int) -> None:
    """가운데 (cx, cy), 반지름 r인 꽉 찬 원 (가장자리 부드럽게, 1/16칸 위치)."""
    if r <= 0:
        return
    core.sector(fb, int(round(cx * 16)), int(round(cy * 16)), 0, int(round(r * 16)), 0, 360000, color)


# ── 움직이는 설정 부품: 켜고 끄기 스위치 · 값 막대 ──────────────────────
SWITCH_W, SWITCH_H = 22, 12


def switch(core, fb, x: float, y: float, amount: float, t, on_bar: bool = False) -> None:
    """알약 모양 스위치. amount 0(꺼짐)~1(켜짐) — 스프링 값이라 1을 살짝 넘었다 돌아와도 된다.

    손잡이는 반 칸 단위로 미끄러지고, 길 색은 켜진 만큼 섞인다. on_bar면 선택 막대 위에서도 보이는 색."""
    a = 0.0 if amount < 0 else (1.0 if amount > 1 else amount)
    on_col = t.accent if on_bar else t.fg
    track = mix(t.dim, on_col, a)
    round_rect(core, fb, x, y, SWITCH_W, SWITCH_H, SWITCH_H / 2.0, track)
    knob = mix(mix(t.fg, t.bg, 0.45), t.bg, a)
    r = SWITCH_H / 2.0 - 1.5
    disc(core, fb, x + SWITCH_H / 2.0 + (SWITCH_W - SWITCH_H) * amount, y + SWITCH_H / 2.0, r, knob)


def meter(core, fb, x: float, y: float, w: int, frac: float, t, on_bar: bool = False) -> None:
    """값 막대: 가는 길 + 채운 만큼 + 둥근 손잡이 (frac 0~1, 스프링 값)."""
    f = 0.0 if frac < 0 else (1.0 if frac > 1 else frac)
    line_col = t.bg if on_bar else t.dim
    fill_col = t.accent if on_bar else t.fg
    round_rect(core, fb, x, y + 3, w, 3, 1.5, line_col)
    kx = x + 3.5 + (w - 7) * f
    if kx - x > 0.5:
        round_rect(core, fb, x, y + 3, max(1, int(round(kx - x))), 3, 1.5, fill_col)
    disc(core, fb, kx, y + 4.5, 3.5, fill_col)
    disc(core, fb, kx, y + 4.5, 1.5, t.fg if on_bar else t.bg)


# ── 미끄러지는 선택 막대 ─────────────────────────────────────────────
# 막대는 1/8칸 단위로 위아래로 미끄러지고, 막대 밑 글자·아이콘은 막대가 덮은 비율만큼만 뒤집힌다.
# 막대가 칸에 딱 맞으면(멈췄을 때) 예전 정수 그림과 한 점도 다르지 않다.

_BAR: dict = {}


def bar_mask(w: int, h: int, qy: int = 0, cut: bool = True) -> np.ndarray:
    """w×h 막대 (cut이면 네 귀퉁이 한 점을 비운다), 세로로 qy/8칸 내려간 모양 (높이 h+1)."""
    key = (w, h, qy, cut)
    m = _BAR.get(key)
    if m is None:
        base = np.full((h, w), 255.0)
        if cut and w > 1 and h > 1:
            base[0, 0] = base[0, -1] = base[-1, 0] = base[-1, -1] = 0.0
        if qy:
            f = qy / 8.0
            pad = np.zeros((h + 1, w))
            pad[:h] += base * (1.0 - f)
            pad[1:] += base * f
            base = pad
        m = np.ascontiguousarray((base + 0.5).astype(np.uint8))
        if len(_BAR) >= 256:
            _BAR.clear()
        _BAR[key] = m
    return m


def slide_bar(core, fb, x: int, y: float, w: int, h: int, color: int, cut: bool = True,
              clip: tuple[int, int] | None = None, alpha: int = 255) -> None:
    """세로 위치가 실수인 막대. clip=(y0, y1)이면 그 줄 범위 안만, alpha로 전체를 옅게."""
    iy, qy = q8(y)
    m = bar_mask(int(w), int(h), qy, cut)
    if alpha < 255:
        m = (m.astype(np.uint16) * max(0, int(alpha)) // 255).astype(np.uint8)
    if clip is not None:
        top, bot = max(0, clip[0] - iy), min(m.shape[0], clip[1] - iy)
        if top >= bot:
            return
        core.blit_mask(fb, x, iy + top, np.ascontiguousarray(m[top:bot]), color)
    else:
        core.blit_mask(fb, x, iy, m, color)


def cover(y0: int, n: int, by: float, bh: float) -> np.ndarray:
    """줄 y0 … y0+n-1 하나하나가 막대 [by, by+bh)에 덮인 비율 (0~1)."""
    rows = np.arange(y0, y0 + n, dtype=np.float64)
    return np.clip(np.minimum(rows + 1.0, by + bh) - np.maximum(rows, by), 0.0, 1.0)


def blit_cover(core, fb, mask: np.ndarray, x: int, y: int, color: int, by: float, bh: float,
               clip: tuple[int, int] | None = None) -> None:
    """마스크를 막대가 덮은 만큼만 color로 그린다 (막대 밑 글자를 뒤집힌 색으로)."""
    mh = mask.shape[0]
    lo, hi = 0, mh
    if clip is not None:
        lo, hi = max(lo, clip[0] - y), min(hi, clip[1] - y)
    lo, hi = max(lo, math.floor(by) - y), min(hi, math.ceil(by + bh) - y)
    if lo >= hi:
        return
    c = cover(y + lo, hi - lo, by, bh)
    a = (mask[lo:hi].astype(np.float32) * c[:, None].astype(np.float32) + 0.5).astype(np.uint8)
    if a.any():
        core.blit_mask(fb, x, y + lo, np.ascontiguousarray(a), color)


def text_mask(fonts, s: str, x: int, font, align: str = "left") -> tuple[np.ndarray, int]:
    """_text와 같은 자리 계산: (마스크, 왼쪽 x)."""
    face, size = font
    m = fonts.mask(s, face, size, 0)
    if align == "center":
        x -= m.shape[1] // 2
    elif align == "right":
        x -= m.shape[1]
    return m, x


def text_cover(core, fonts, fb, s: str, x: int, y: int, font, color: int, by: float, bh: float,
               align: str = "left", clip: tuple[int, int] | None = None) -> None:
    """글자 한 줄 중 막대가 덮은 부분만 color로."""
    if not s:
        return
    m, x = text_mask(fonts, s, x, font, align)
    blit_cover(core, fb, m, x, y, color, by, bh, clip)


def tri_mask(direction: str = "right") -> np.ndarray:
    """base._triangle과 같은 5px 삼각형 마스크 (3×5 또는 5×3)."""
    if direction in ("left", "right"):
        m = np.zeros((5, 3), np.uint8)
        for i in range(3):
            m[2 - i:3 + i, 2 - i if direction == "right" else i] = 255
        return m
    m = np.zeros((3, 5), np.uint8)
    for i in range(3):
        m[i if direction == "up" else 2 - i, 2 - i:3 + i] = 255
    return m
