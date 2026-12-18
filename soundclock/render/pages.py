"""LCD 페이지 5개(시계·주파수·스펙트럼·매직아이·설정)와 토스트·배지·효과 그리기."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from .. import dsp
from ..analysis import AnalysisFrame
from ..config import State
from ..i18n import strings
from . import aa
from .themes import Theme

W, H = 160, 128
PAGE_NAMES = strings("ko")["pages"]
SETTINGS_ITEMS = ("source", "notes_enabled", "auto_page", "backlight", "language")
SETTINGS_LABELS = strings("ko")["settings"]
NIXIE = "nixie"
ROW_Y0, ROW_H = 21, 19            # 설정 화면 줄 위치
HL_PAD, HL_H = 3, 18              # 선택 막대: 글자 위로 3px, 높이 18px


@dataclass
class View:
    wall: datetime
    frame: AnalysisFrame | None
    bars: np.ndarray
    peaks: np.ndarray
    eye: float
    hold_progress: float
    lcd_mode: bool
    mic_missing: bool
    clock_24h: bool
    theme: Theme
    state: State
    settings_sel: int
    lang: str = "ko"
    sel_y: float | None = None                         # 선택 막대 위치(줄 번호, 미끄러지는 중이면 소수)
    rolls: dict = field(default_factory=dict)          # 값이 바뀌는 줄: key → (예전 글자, 진행 0~1)
    flash: float = 0.0                                 # Enter 번쩍임 0~1
    clock_prev: str | None = None                      # 바뀌기 전 시각 숫자 (닉시 크로스페이드)
    clock_fade: float = 1.0
    now: float = 0.0                                   # monotonic (앱 화면의 시간 계산용)
    svc: object = None                                 # GPIO 묶음 등 (ui.base.Services)
    favorites: tuple = ()                              # 지금 즐겨찾기 칸들
    knobs: dict = field(default_factory=dict)          # 설정 화면 스위치 손잡이: key → 0(꺼짐)~1(켜짐)


def _faces(lang: str) -> tuple[tuple[str, int], tuple[str, int]]:
    ui, small = strings(lang)["faces"]
    return (ui, 12), (small, 10)


def clock_text(wall: datetime, h24: bool, lang: str = "ko") -> tuple[str | None, str]:
    if h24:
        return None, f"{wall.hour:02d}:{wall.minute:02d}"
    s = strings(lang)
    h12 = wall.hour % 12 or 12
    return (s["am"] if wall.hour < 12 else s["pm"]), f"{h12}:{wall.minute:02d}"


def date_text(wall: datetime, lang: str = "ko") -> str:
    s = strings(lang)
    return s["date"].format(m=wall.month, d=wall.day, w=s["weekdays"][wall.weekday()])


def setting_value_text(key: str, state: State, lang: str | None = None) -> str:
    s = strings(lang or state.language)
    if key == "source":
        return s["mic"] if state.source == "mic" else s["desktop"]
    if key == "language":
        return strings(state.language)["lang_name"]
    return s["on"] if getattr(state, key) else s["off"]


def _u8(values) -> np.ndarray:
    return np.clip(np.rint(np.asarray(values, dtype=np.float64) * 255), 0, 255).astype(np.uint8)


def _ease_out(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1.0 - (1.0 - p) ** 3


def _text(core, fonts, fb, s, x, y, font, color, align="left", glow=0, clip=None):
    """글자 한 줄. clip=(y0, y1)이면 그 줄 범위 안만 그린다."""
    face, size = font
    m = fonts.mask(s, face, size, glow)
    if align == "center":
        x -= m.shape[1] // 2
    elif align == "right":
        x -= m.shape[1]
    if clip is not None:
        top, bottom = max(0, clip[0] - y), min(m.shape[0], clip[1] - y)
        if top >= bottom:
            return m.shape[1]
        core.blit_mask(fb, x, y + top, np.ascontiguousarray(m[top:bottom]), color)
    else:
        core.blit_mask(fb, x, y, m, color)
    return m.shape[1]


def _faded(mask: np.ndarray, a: float) -> np.ndarray:
    return np.ascontiguousarray((mask.astype(np.uint16) * int(round(a * 255)) // 255).astype(np.uint8))


def _dot(core, fb, cx, cy, r, color):
    core.sector(fb, cx * 16 + 8, cy * 16 + 8, 0, r * 16, 0, 360000, color)


def draw_mic(core, fonts, fb, v: View) -> None:
    """머리줄 오른쪽: 마이크 점 (소리가 들리면 밝게), 마이크가 없으면 글자."""
    t = v.theme
    _, small = _faces(v.lang)
    if v.mic_missing:
        _text(core, fonts, fb, strings(v.lang)["mic_missing"], 156, 3, small, t.accent, "right")
    else:
        voiced = v.frame is not None and v.frame.voiced
        _dot(core, fb, 147, 6, 3, t.fg if voiced else t.dim)


def draw_dots(core, fb, n: int, index: int, theme: Theme) -> None:
    """즐겨찾기 위치 점 (가운데 정렬, 5개면 1차와 같은 x=59부터)."""
    x0 = (W - (n * 9 - 4)) // 2
    for i in range(n):
        core.fill_rect(fb, x0 + i * 9, 123, 5, 2, theme.accent if i == index else theme.dim)


def _header(core, fonts, fb, title: str, v: View, dots: tuple[int, int] | None):
    ui, _ = _faces(v.lang)
    _text(core, fonts, fb, title, 6, 3, ui, v.theme.fg)
    draw_mic(core, fonts, fb, v)
    if dots is not None:
        draw_dots(core, fb, dots[0], dots[1], v.theme)


def _ghost_mask(fonts, size: int) -> np.ndarray:
    """0~9를 같은 칸 가운데에 겹친 유령 숫자 마스크."""
    masks = [fonts.mask(str(d), NIXIE, size) for d in range(10)]
    maxw = max(m.shape[1] for m in masks)
    out = np.zeros((masks[0].shape[0], maxw), np.uint8)
    for m in masks:
        x0 = (maxw - m.shape[1]) // 2
        np.maximum(out[:, x0:x0 + m.shape[1]], m, out=out[:, x0:x0 + m.shape[1]])
    return out


def _clock(core, fonts, fb, v: View):
    t = v.theme
    clocks = getattr(v.svc, "clocks", None) if v.svc is not None else None
    if clocks is not None and clocks.sunrise is not None:
        from .faces import draw_sunrise
        draw_sunrise(core, fb, clocks.sunrise)
    face = getattr(v.state, "home_face", "nixie")
    if face != "nixie":
        from .faces import draw_face
        if draw_face(face, core, fonts, fb, v):
            return
    ui, _ = _faces(v.lang)
    prefix, digits = clock_text(v.wall, v.clock_24h, v.lang)
    size, pad, ink_y = 46, 4, 26            # glow 2 → 마스크 여백 4, 숫자 잉크는 y=26부터
    ghost = fonts.memo(("ghost", size), lambda: _ghost_mask(fonts, size))
    maxw = ghost.shape[1]
    cell, colon_w = maxw - 2, 8
    n = sum(ch.isdigit() for ch in digits)
    x = (W - (n * cell + colon_w)) // 2
    ink_top, ink_bottom = fonts.ink_span("0", NIXIE, size)
    top = ink_y - ink_top
    ink_h = ink_bottom - ink_top
    prev = v.clock_prev if (v.clock_prev and len(v.clock_prev) == len(digits) and v.clock_fade < 1) else None
    # 콜론: 2초 주기로 숨 쉬듯 밝아졌다 어두워짐
    frac = ((v.wall.second % 2) + v.wall.microsecond / 1e6) / 2
    breath = int(round((0.5 + 0.5 * math.cos(2 * math.pi * frac)) * 255))
    for i, ch in enumerate(digits):
        if ch == ":":
            for cy in (ink_y + ink_h * 3 // 10 - 2, ink_y + ink_h * 7 // 10 - 2):
                core.fill_rect(fb, x + 2, cy, 4, 4, t.dim)
                core.blend_rect(fb, x + 2, cy, 4, 4, t.fg, breath)
            x += colon_w
            continue
        core.blit_mask(fb, x - 1, top, ghost, t.dim)
        glyphs = [(ch, v.clock_fade if prev and prev[i] != ch else 1.0)]
        if prev and prev[i] != ch:
            glyphs.append((prev[i], 1.0 - v.clock_fade))    # 닉시관처럼 예전 숫자가 스르르 꺼짐
        for g, a in glyphs:
            if a <= 0:
                continue
            gw = fonts.measure(g, NIXIE, size)[0]
            m = fonts.mask(g, NIXIE, size, glow=2)
            core.blit_mask(fb, x - 1 + (maxw - gw) // 2 - pad, top - pad, m if a >= 1 else _faded(m, a), t.fg)
        x += cell
    if prefix:      # 오전/오후: 초와 같은 줄 왼쪽 (숫자 위는 페이지 이름과 겹침)
        _text(core, fonts, fb, prefix, 6, 80, ui, t.accent)
    _text(core, fonts, fb, f"{v.wall.second:02d}", 154, 80, ui, t.accent, "right")
    _text(core, fonts, fb, date_text(v.wall, v.lang), W // 2, 103, ui, t.fg, "center")


def _freq(core, fonts, fb, v: View):
    t = v.theme
    s = strings(v.lang)
    ui, small = _faces(v.lang)
    f = v.frame
    if f is None or f.hz_display is None or f.note is None:
        _text(core, fonts, fb, "---", W // 2, 18, (NIXIE, 34), t.dim, "center")
        _text(core, fonts, fb, s["quiet"], W // 2, 70, ui, t.fg, "center")
        return
    _text(core, fonts, fb, str(int(round(f.hz_display))), 118, 16, (NIXIE, 34), t.fg, "right", glow=1)
    _text(core, fonts, fb, "Hz", 122, 36, ui, t.accent)
    note = f.note
    sol = s["solfege"].get(note.letter) if note.solfege else None
    label = f"{note.name} {sol}" if sol else note.name
    _text(core, fonts, fb, label, W // 2, 62, ui, t.accent, "center")
    core.fill_rect(fb, 20, 86, 120, 3, t.dim)
    core.fill_rect(fb, 79, 82, 2, 11, t.fg)
    cents = max(-50, min(50, note.cents))
    nx = int(round(80 + cents / 50 * 58))
    core.fill_rect(fb, nx - 2, 81, 5, 13, t.accent if abs(note.cents) < 8 else t.fg)
    _text(core, fonts, fb, f"{note.cents:+d}¢", W // 2, 97, small, t.fg, "center")
    if v.hold_progress > 0:
        core.fill_rect(fb, 20, 114, 120, 2, t.dim)
        core.fill_rect(fb, 20, 114, int(round(120 * v.hold_progress)), 2, t.accent)


def _band_x(freq: float, count: int = 32, rate: float = 48000.0) -> int:
    """freq가 들어가는 밴드(band_edge 기준)의 막대 가운데 x."""
    i = next((k for k in range(count) if dsp.band_edge(rate, k + 1, count) >= freq), count - 1)
    return i * 5 + 2


def _spectrum(core, fonts, fb, v: View):
    t = v.theme
    _, small = _faces(v.lang)
    core.bars(fb, 0, 20, 4, 1, 86, _u8(v.bars), _u8(v.peaks), t.fg, t.accent, t.dim)
    _text(core, fonts, fb, "100", _band_x(100), 109, small, t.fg, "center")
    _text(core, fonts, fb, "1k", _band_x(1000), 109, small, t.fg, "center")
    _text(core, fonts, fb, "10k", _band_x(10000), 109, small, t.fg, "center")


def _magic_eye(core, fonts, fb, v: View):
    t = v.theme
    _, small = _faces(v.lang)
    cx, cy, r = 80 * 16, 62 * 16, 44 * 16
    core.sector(fb, cx, cy, 0, r, 0, 360000, t.dim)
    gap = (1.0 - min(1.0, v.eye * 1.2)) * 92.0 + 5.0
    a0 = int(round(gap / 2 * 1000))
    core.sector(fb, cx, cy, 0, r, a0, 360000 - a0, t.fg)
    core.sector(fb, cx, cy, 0, 12 * 16, 0, 360000, t.bg)
    _text(core, fonts, fb, f"{int(round(v.eye * 100))}%", W // 2, 108, small, t.fg, "center")


def _settings_value(core, fonts, fb, v: View, key: str, y: int, color: int, clip: tuple[int, int],
                    under: tuple[float, float] | None = None):
    """값 글자. 바뀌는 중이면 예전 값은 위로 빠지고 새 값이 아래에서 올라온다.
    under=(막대 y, 높이)면 막대가 덮은 만큼만 그린다 (뒤집힌 색 칠하기)."""
    ui, _ = _faces(v.lang)

    def put(text, ty):
        if under is None:
            _text(core, fonts, fb, text, 152, ty, ui, color, "right", clip=clip)
        else:
            aa.text_cover(core, fonts, fb, text, 152, ty, ui, color, under[0], under[1], "right", clip)

    new = setting_value_text(key, v.state, v.lang)
    roll = v.rolls.get(key)
    if roll is None:
        put(new, y)
        return
    old, p = roll
    e = _ease_out(p)
    put(old, int(round(y - e * ROW_H)))
    put(new, int(round(y + (1 - e) * ROW_H)))


def _settings(core, fonts, fb, v: View):
    """설정 5줄. 선택 막대는 1/8칸까지 미끄러지고(스프링), 막대 밑 글자는 덮인 만큼만 뒤집힌다.
    켜고 끄는 줄(v.knobs)은 글자 대신 알약 스위치."""
    t = v.theme
    s = strings(v.lang)
    ui, _ = _faces(v.lang)
    sel = v.settings_sel if v.sel_y is None else v.sel_y
    hy = ROW_Y0 + sel * ROW_H - HL_PAD
    rows = [(i, key, ROW_Y0 + i * ROW_H) for i, key in enumerate(SETTINGS_ITEMS)]
    for i, key, y in rows:                               # 1) 평소 색
        band = (y - HL_PAD, y - HL_PAD + HL_H)
        _text(core, fonts, fb, s["settings"][i], 8, y, ui, t.fg, clip=band)
        if key not in v.knobs:
            _settings_value(core, fonts, fb, v, key, y, t.accent, band)
    aa.slide_bar(core, fb, 4, hy, 152, HL_H, t.fg, cut=False)          # 2) 미끄러지는 선택 막대
    if v.flash > 0:
        aa.slide_bar(core, fb, 4, hy, 152, HL_H, t.accent, cut=False, alpha=int(round(v.flash * 255)))
    for i, key, y in rows:                               # 3) 막대가 덮은 만큼만 뒤집힌 색으로
        band = (y - HL_PAD, y - HL_PAD + HL_H)
        if band[1] <= hy or band[0] >= hy + HL_H:
            continue
        aa.text_cover(core, fonts, fb, s["settings"][i], 8, y, ui, t.bg, hy, HL_H, clip=band)
        if key not in v.knobs:
            _settings_value(core, fonts, fb, v, key, y, t.bg, band, under=(hy, HL_H))
    for i, key, y in rows:                               # 4) 스위치 (손잡이는 스프링)
        if key in v.knobs:
            on_bar = abs((y - HL_PAD + HL_H / 2.0) - (hy + HL_H / 2.0)) < HL_H / 2.0
            aa.switch(core, fb, 152 - aa.SWITCH_W, y, v.knobs[key], t, on_bar)


_PAGES = (_clock, _freq, _spectrum, _magic_eye, _settings)


def render_page(core, fonts, fb: np.ndarray, page: int, view: View) -> None:
    """1차 페이지 (즐겨찾기 5개 기본 배치일 때와 같은 그림)."""
    render_classic(core, fonts, fb, page, view, strings(view.lang)["pages"][page], (len(PAGE_NAMES), page))


def render_classic(core, fonts, fb: np.ndarray, page: int, view: View, title: str,
                   dots: tuple[int, int] | None) -> None:
    """1차 페이지 본문 + 머리줄. dots=(개수, 위치)면 아래에 즐겨찾기 점."""
    core.fill(fb, view.theme.bg)
    _PAGES[page](core, fonts, fb, view)
    _header(core, fonts, fb, title, view, dots)


def render_toast(core, fonts, fb, title: str, body: str, y: int, theme: Theme, lang: str = "ko") -> None:
    ui, _ = _faces(lang)
    core.fill_rect(fb, 14, y, 132, 28, theme.bg)
    core.fill_rect(fb, 14, y, 132, 1, theme.fg)
    core.fill_rect(fb, 14, y + 27, 132, 1, theme.fg)
    core.fill_rect(fb, 14, y, 1, 28, theme.fg)
    core.fill_rect(fb, 145, y, 1, 28, theme.fg)
    _text(core, fonts, fb, title, 20, y + 1, ui, theme.accent)
    _text(core, fonts, fb, body, 20, y + 14, ui, theme.fg)


def render_badge(core, fonts, fb, theme: Theme, lang: str = "ko", slide: float = 0.0) -> None:
    """오른쪽 위 "조작" 배지. slide 0이면 제자리, 1이면 화면 밖(오른쪽)."""
    _, small = _faces(lang)
    label = strings(lang)["badge"]
    w = fonts.measure(label, *small)[0]
    x = W - w - 10 + int(round(slide * (w + 12)))
    core.fill_rect(fb, x, 1, w + 8, 14, theme.accent)
    _text(core, fonts, fb, label, x + 4, 2, small, theme.bg)


def render_frame_flash(core, fb, theme: Theme, alpha: float) -> None:
    """화면 테두리가 강조색으로 번쩍였다 사라지는 효과."""
    a = int(round(max(0.0, min(1.0, alpha)) * 230))
    if a <= 0:
        return
    for x, y, w, h in ((0, 0, W, 2), (0, H - 2, W, 2), (0, 2, 2, H - 4), (W - 2, 2, 2, H - 4)):
        core.blend_rect(fb, x, y, w, h, theme.accent, a)


def render_intro(core, fb, theme: Theme, p: float) -> None:
    """켜질 때 CRT처럼: 가운데 가로줄 → 위아래로 열림 → 살짝 번쩍."""
    if p >= 1.0:
        return
    mid = H // 2
    if p < 0.18:
        core.fill(fb, 0)
        half = int(round(_ease_out(p / 0.18) * W / 2))
        core.fill_rect(fb, W // 2 - half, mid - 1, 2 * half, 2, theme.accent)
        return
    if p < 0.75:
        h = max(1, int(round(_ease_out((p - 0.18) / 0.57) * mid)))
        core.fill_rect(fb, 0, 0, W, mid - h, 0)
        core.fill_rect(fb, 0, mid + h, W, H - (mid + h), 0)
        core.blend_rect(fb, 0, mid - h, W, 1, theme.accent, 200)
        core.blend_rect(fb, 0, mid + h - 1, W, 1, theme.accent, 200)
        return
    core.blend_rect(fb, 0, 0, W, H, 0xFFFF, int(round((1 - (p - 0.75) / 0.25) * 110)))
