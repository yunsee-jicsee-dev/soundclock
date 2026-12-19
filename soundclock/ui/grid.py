"""아이콘 메뉴 (휴대폰 첫 화면처럼): 4칸 격자에 앱 아이콘, 아래 줄에 고른 앱 이름.

↑↓←→로 칸을 옮기고 Enter로 연다. 맨 왼쪽 칸에서 ←는 뒤로 (꾹 누르는 반복으로는 나가지 않는다).
고른 칸 막대와 줄 굴리기는 스프링(motion.Spring)이라 키를 빨리 연달아 눌러도 끊기지 않고,
가장자리를 1/8칸까지 섞어 그려서 멈출 때까지 계단 없이 미끄러진다. 막대 밑 아이콘은
막대가 덮은 만큼만 뒤집힌 색이 된다.
"""
from __future__ import annotations

import numpy as np

from ..render.pages import W, _faces, _text
from . import gfx
from .icons import icon_mask
from .motion import QUICK, Spring, ease_out

COLS = 4
CELL_W = 38            # 칸 너비 (4칸 = 152px)
GX0 = 3                # 첫 칸 왼쪽
TILE_W = 34
SHOWN = 3              # 한 번에 보이는 줄
RADIUS = 5             # 칸 모서리
CAP_S = 0.22           # 이름 줄이 굴러 바뀌는 시간
BAND_TOP = 14          # 머리줄 바로 아래
POP = 2.0              # 고를 때 막대가 살짝 움츠렸다 펴지는 크기 (px)


def grid_step(sel: int, n: int, key: str, cols: int = COLS) -> int | None:
    """칸 옮기기. 맨 왼쪽 칸에서 ←면 None (= 뒤로). ↑↓는 위아래 끝에서 반대쪽 같은 칸으로 돈다."""
    if n <= 0:
        return None if key == "left" else 0
    sel = max(0, min(sel, n - 1))
    row, col = divmod(sel, cols)
    rows = (n + cols - 1) // cols
    if key == "left":
        return None if col == 0 else sel - 1
    if key == "right":
        return min(sel + 1, n - 1)
    if key in ("up", "down"):
        if rows == 1:
            return sel
        row = (row + (1 if key == "down" else -1)) % rows
        return min(row * cols + col, n - 1)
    return sel


def layout(bar: bool) -> tuple[int, int, int, int, int]:
    """(첫 줄 y, 줄 간격, 칸 높이, 이름 줄 y, 이름 줄 높이). 아래 상태 줄이 있으면 조금 촘촘하게."""
    return (15, 26, 24, 92, 12) if bar else (15, 28, 26, 100, 14)


def tile_rect(i: int, y0: int, rh: int, th: int, scroll: float = 0.0) -> tuple[int, int, int, int]:
    """i번째 칸의 (x, y, 너비, 높이) — 화면 좌표, 스크롤 scroll줄."""
    row, col = divmod(i, COLS)
    return GX0 + col * CELL_W + 2, int(round(y0 + (row - scroll) * rh)), TILE_W, th


class IconGrid:
    """격자 하나의 움직임 상태 (고른 칸은 MenuScreen.list.sel을 같이 쓴다)."""

    def __init__(self):
        self.cx = Spring(0.0, QUICK)           # 막대 위치 (칸)
        self.cy = Spring(0.0, QUICK)           # 막대 위치 (줄)
        self.scroll = Spring(0.0, QUICK)       # 맨 위에 보이는 줄 (막대와 같은 빠르기라 넘길 때 막대가 제자리)
        self.pop = Spring(0.0, 30.0, 0.5)      # 고른 순간 움츠렸다 살짝 튕기며 펴진다
        self.top = 0
        self.cap_old: int | None = None       # 굴러 나가는 앞 이름 (칸 번호)
        self._cap_el = CAP_S
        self._cap_dir = 1
        self._aimed = False
        self._buf: np.ndarray | None = None

    # ── 움직임 ──
    @property
    def cap_p(self) -> float:
        return ease_out(self._cap_el / CAP_S)

    @property
    def moving(self) -> bool:
        return (self.cap_old is not None or not (self.cx.settled and self.cy.settled and self.scroll.settled
                                                 and self.pop.settled))

    def moved(self, old: int, new: int) -> None:
        """고른 칸이 바뀌었다 (이름 줄 굴리기 + 막대 톡)."""
        if old == new:
            return
        self.cap_old, self._cap_el, self._cap_dir = old, 0.0, (1 if new > old else -1)
        self.pop.x, self.pop.v = -1.0, 0.0

    def aim(self, sel: int, n: int) -> None:
        """목표를 고른 칸에 맞춘다 (처음이면 움직이지 않고 바로)."""
        rows = max(1, (n + COLS - 1) // COLS)
        row, col = divmod(max(0, min(sel, max(0, n - 1))), COLS)
        if row < self.top:
            self.top = row
        elif row >= self.top + SHOWN:
            self.top = row - SHOWN + 1
        self.top = max(0, min(self.top, max(0, rows - SHOWN)))
        if not self._aimed:
            self._aimed = True
            self.cx.jump(col)
            self.cy.jump(row)
            self.scroll.jump(self.top)
            return
        self.cx.set(col)
        self.cy.set(row)
        self.scroll.set(self.top)

    def tick(self, dt: float) -> None:
        self.cx.step(dt)
        self.cy.step(dt)
        self.scroll.step(dt)
        self.pop.step(dt)
        if self.cap_old is not None:
            self._cap_el += dt
            if self._cap_el >= CAP_S:
                self.cap_old = None

    # ── 그리기 ──
    def draw(self, core, fonts, fb, rows: list, sel: int, v, bar: bool, caption) -> None:
        """rows: base.Row 목록, caption(i) → (이름, 작은 글)."""
        t = v.theme
        ui, small = _faces(v.lang)
        n = len(rows)
        if n == 0:
            from .base import tr
            _text(core, fonts, fb, tr(v.lang, "none"), W // 2, 56, ui, t.dim, "center")
            return
        if not self._aimed:                                            # 처음 그릴 때는 제자리에서
            self.aim(sel, n)
        y0, rh, th, cap_y, cap_h = layout(bar)
        nrows = (n + COLS - 1) // COLS
        band_h = cap_y - BAND_TOP
        buf_h = 2 + max(nrows, SHOWN) * rh
        if self._buf is None or self._buf.shape != (buf_h, W):
            self._buf = np.zeros((buf_h, W), np.uint16)
        buf = self._buf
        core.fill(buf, t.bg)
        scroll = self.scroll.value
        first = max(0, int(scroll) - 1)
        last = min(nrows, int(scroll) + SHOWN + 2)
        oy = y0 - BAND_TOP                                             # 버퍼에서 0번 줄 y
        tile = gfx.mix(t.bg, t.dim, 0.7)
        for i in range(first * COLS, min(n, last * COLS)):           # 1) 칸 바탕
            row, col = divmod(i, COLS)
            gfx.round_rect(core, buf, GX0 + col * CELL_W + 2, oy + row * rh, TILE_W, th, RADIUS, tile)
        grow = int(round(POP * self.pop.value))                         # 2) 미끄러지는 막대 (+빛 한 겹)
        hw, hh = TILE_W + grow, th + grow
        hx = GX0 + self.cx.value * CELL_W + 2 - grow / 2.0
        hy = oy + self.cy.value * rh - grow / 2.0
        gfx.round_rect(core, buf, hx - 1, hy - 1, hw + 2, hh + 2, RADIUS + 1, gfx.mix(t.bg, t.accent, 0.5))
        gfx.round_rect(core, buf, hx, hy, hw, hh, RADIUS, t.fg)
        hl = gfx.rr_mask(hw, hh, float(RADIUS), *[gfx.q8(c)[1] for c in (hx, hy)])
        hix, hiy = gfx.q8(hx)[0], gfx.q8(hy)[0]
        for i in range(first * COLS, min(n, last * COLS)):           # 3) 아이콘 (막대 밑은 뒤집힌 색)
            row, col = divmod(i, COLS)
            r = rows[i]
            m = icon_mask(r.icon or "list", 2)
            ix = GX0 + col * CELL_W + 2 + (TILE_W - m.shape[1]) // 2
            iy = oy + row * rh + (th - m.shape[0]) // 2
            core.blit_mask(buf, ix, iy, m, t.dim if r.dim else t.fg)
            _blit_under(core, buf, m, ix, iy, hl, hix, hiy, t.bg)
        off = max(0, min(int(round(scroll * rh)), buf_h - band_h))     # 4) 보이는 띠만 화면으로
        fb[BAND_TOP:BAND_TOP + band_h, :] = buf[off:off + band_h, :]
        if scroll > 0.02:                                              # 5) 위아래로 더 있으면 끝을 흐리게
            for k, a in enumerate((190, 120, 55)):
                core.blend_rect(fb, 0, BAND_TOP + k, W, 1, t.bg, a)
        if scroll < max(0, nrows - SHOWN) - 0.02:
            for k, a in enumerate((190, 120, 55)):
                core.blend_rect(fb, 0, BAND_TOP + band_h - 1 - k, W, 1, t.bg, a)
        if nrows > SHOWN:                                              # 6) 오른쪽 위치 막대
            track_y, track_h = y0, SHOWN * rh - (rh - th)
            core.fill_rect(fb, 156, track_y, 2, track_h, t.dim)
            h = max(6, track_h * SHOWN // nrows)
            y = track_y + int(round((track_h - h) * scroll / max(1, nrows - SHOWN)))
            core.fill_rect(fb, 156, y, 2, h, t.fg)
        face = small if bar else ui                                    # 7) 이름 줄 (굴러 바뀜)
        band = (cap_y, cap_y + cap_h)
        core.fill_rect(fb, 0, cap_y, W, cap_h, t.bg)
        if self.cap_old is not None and 0 <= self.cap_old < n:
            p = self.cap_p
            shift = int(round(p * cap_h))
            self._caption(core, fonts, fb, caption(self.cap_old), cap_y - self._cap_dir * shift, face, small,
                          gfx.mix(t.fg, t.bg, p), gfx.mix(t.dim, t.bg, p), band)
            self._caption(core, fonts, fb, caption(sel), cap_y + self._cap_dir * (cap_h - shift), face, small,
                          t.fg, t.dim, band)
        else:
            self._caption(core, fonts, fb, caption(sel), cap_y, face, small, t.fg, t.dim, band)

    @staticmethod
    def _caption(core, fonts, fb, text, y, face, small, c_name, c_sub, band) -> None:
        name, sub = text
        sw = fonts.measure(sub, *small)[0] + 6 if sub else 0
        room = W - 8 - sw
        if hasattr(fonts, "fit"):
            name = fonts.fit(name, *face, room)
        nw = fonts.measure(name, *face)[0]
        x = (W - nw - sw) // 2
        _text(core, fonts, fb, name, x, y, face, c_name, clip=band)
        if sub:
            _text(core, fonts, fb, sub, x + nw + 6, y + (1 if face != small else 0), small, c_sub, clip=band)


def _blit_under(core, fb, icon: np.ndarray, ix: int, iy: int, hl: np.ndarray, hx: int, hy: int, color: int) -> None:
    """아이콘 중 막대가 덮은 부분만 color로 (막대 가장자리의 덮임 정도만큼 섞어서)."""
    ih, iw = icon.shape
    mh, mw = hl.shape
    x0, x1 = max(ix, hx), min(ix + iw, hx + mw)
    y0, y1 = max(iy, hy), min(iy + ih, hy + mh)
    if x0 >= x1 or y0 >= y1:
        return
    a = icon[y0 - iy:y1 - iy, x0 - ix:x1 - ix].astype(np.uint16) * hl[y0 - hy:y1 - hy, x0 - hx:x1 - hx] // 255
    if a.any():
        core.blit_mask(fb, x0, y0, a.astype(np.uint8), color)
