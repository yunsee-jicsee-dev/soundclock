"""홈 시계 모양 (2단계 C): 닉시(1차, pages._clock), 바늘, 7세그, 이진, 글자 시계, 진공관 친구.

모두 y 16~114 안에 그린다 (위 제목 줄, 아래 점·키 안내 줄과 겹치지 않게). 홈과 "시계 모양" 앱이 같이 쓴다.
"""
from __future__ import annotations

import math
from datetime import datetime

import numpy as np

from .core import rgb565
from .pages import W, _dot, _faces, _text, date_text

FACE_NAMES = {
    "nixie": ("닉시", "辉光管"), "analog": ("바늘", "指针"), "segment": ("7세그", "七段"),
    "binary": ("이진", "二进制"), "words": ("글자", "文字"), "buddy": ("진공관 친구", "真空管伙伴"),
}
SUNRISE = rgb565(255, 120, 30)

_KO_HOURS = ("열두", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한")
_KO_DIG = ("", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구")
_ZH_DIG = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九")


def face_name(face: str, lang: str) -> str:
    ko, zh = FACE_NAMES.get(face, (face, face))
    return zh if lang == "zh" else ko


def _ko_minutes(m: int) -> str:
    if m == 0:
        return "정각"
    tens, ones = divmod(m, 10)
    t = "" if tens == 0 else ("십" if tens == 1 else _KO_DIG[tens] + "십")
    return f"{t}{_KO_DIG[ones]} 분"


def _zh_num(n: int) -> str:
    if n < 10:
        return _ZH_DIG[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else _ZH_DIG[tens]) + "十" + (_ZH_DIG[ones] if ones else "")


def words_lines(wall: datetime, lang: str) -> list[str]:
    """글자 시계 세 줄: 오후 / 세 시 / 오 분  ·  下午 / 三点 / 零五分."""
    h, m = wall.hour, wall.minute
    if lang == "zh":
        part = "凌晨" if h < 5 else "上午" if h < 12 else "中午" if h < 13 else "下午" if h < 18 else "晚上"
        h12 = h % 12 or 12
        hour = "两点" if h12 == 2 else _zh_num(h12) + "点"
        mins = "整" if m == 0 else (f"零{_ZH_DIG[m]}分" if m < 10 else _zh_num(m) + "分")
        return [part, hour, mins]
    part = "새벽" if h < 5 else "오전" if h < 12 else "오후"
    return [part, f"{_KO_HOURS[h % 12]} 시", _ko_minutes(m)]


def _big_text(core, fonts, fb, s, x, y, font, color, scale=2, align="left"):
    face, size = font
    m = np.ascontiguousarray(np.repeat(np.repeat(fonts.mask(s, face, size), scale, 0), scale, 1))
    if align == "center":
        x -= m.shape[1] // 2
    core.blit_mask(fb, x, y, m, color)
    return m.shape[1]


# ── 7세그 ──
_SEGS = {  # a b c d e f g
    "0": "1111110", "1": "0110000", "2": "1101101", "3": "1111001", "4": "0110011",
    "5": "1011011", "6": "1011111", "7": "1110000", "8": "1111111", "9": "1111011",
}


def seg_digit(core, fb, x, y, w, h, ch, on, off, t=4):
    bits = _SEGS.get(ch, "0000000")
    half = h // 2
    rects = (
        (x + t, y, w - 2 * t, t),                    # a
        (x + w - t, y + t, t, half - t - 1),         # b
        (x + w - t, y + half + 1, t, half - t - 1),  # c
        (x + t, y + h - t, w - 2 * t, t),            # d
        (x, y + half + 1, t, half - t - 1),          # e
        (x, y + t, t, half - t - 1),                 # f
        (x + t, y + half - t // 2, w - 2 * t, t),    # g
    )
    for b, r in zip(bits, rects):
        core.fill_rect(fb, *r, on if b == "1" else off)


def _segment(core, fonts, fb, v):
    t = v.theme
    ui, small = _faces(v.lang)
    wall = v.wall
    hh = wall.hour if v.clock_24h else (wall.hour % 12 or 12)
    digits = f"{hh:02d}{wall.minute:02d}"
    x, y, dw, dh, gap = 10, 26, 28, 50, 6
    for i, ch in enumerate(digits):
        if i == 2:
            blink = wall.microsecond < 500000
            for cy in (y + 14, y + dh - 18):
                core.fill_rect(fb, x + 2, cy, 5, 5, t.fg if blink else t.dim)
            x += 12
        seg_digit(core, fb, x, y, dw, dh, ch, t.fg, t.dim)
        x += dw + gap
    sec = f"{wall.second:02d}"
    for i, ch in enumerate(sec):
        seg_digit(core, fb, 118 + i * 16, 86, 12, 20, ch, t.accent, t.dim, t=2)
    if not v.clock_24h:
        _text(core, fonts, fb, ("上午" if wall.hour < 12 else "下午") if v.lang == "zh" else
              ("오전" if wall.hour < 12 else "오후"), 10, 84, small, t.accent)
    _text(core, fonts, fb, date_text(wall, v.lang), 10, 98, small, t.fg)


# ── 이진 ──
def _binary(core, fonts, fb, v):
    t = v.theme
    _, small = _faces(v.lang)
    wall = v.wall
    cols = [(wall.hour // 10, 2), (wall.hour % 10, 4), (wall.minute // 10, 3), (wall.minute % 10, 4),
            (wall.second // 10, 3), (wall.second % 10, 4)]
    x0, y0, dx, dy, r = 22, 24, 22, 16, 5
    for c, (val, bits) in enumerate(cols):
        x = x0 + c * dx + (c // 2) * 8
        for b in range(4):
            y = y0 + (3 - b) * dy
            if b >= bits:
                continue
            on = (val >> b) & 1
            _dot(core, fb, x, y, r, t.accent if on and c >= 4 else (t.fg if on else t.dim))
        _text(core, fonts, fb, str(val), x, y0 + 4 * dy - 4, small, t.dim, "center")
    labels = ("시", "분", "초") if v.lang != "zh" else ("时", "分", "秒")
    for g, lab in enumerate(labels):
        x = x0 + (2 * g) * dx + g * 8 + dx // 2
        _text(core, fonts, fb, lab, x, y0 + 4 * dy + 10, small, t.fg, "center")
    for b, n in enumerate((1, 2, 4, 8)):
        _text(core, fonts, fb, str(n), 6, y0 + (3 - b) * dy - 5, small, t.dim)


# ── 글자 ──
def _words(core, fonts, fb, v):
    t = v.theme
    ui, small = _faces(v.lang)
    lines = words_lines(v.wall, v.lang)
    _text(core, fonts, fb, lines[0], W // 2, 20, ui, t.accent, "center")
    _big_text(core, fonts, fb, lines[1], W // 2, 38, ui, t.fg, 2, "center")
    _big_text(core, fonts, fb, lines[2], W // 2, 68, ui, t.fg, 2, "center")
    _text(core, fonts, fb, date_text(v.wall, v.lang), W // 2, 100, small, t.dim, "center")


# ── 바늘 ──
def _hand(core, fb, cx, cy, angle, length, color, width=1, back=0):
    sx, sy = math.sin(angle), -math.cos(angle)
    x1, y1 = cx + sx * length, cy + sy * length
    x0, y0 = cx - sx * back, cy - sy * back
    for o in range(-(width // 2), width - width // 2):
        ox, oy = (-sy * o, sx * o)
        core.line(fb, int(round(x0 + ox)), int(round(y0 + oy)), int(round(x1 + ox)), int(round(y1 + oy)), color)


def _analog(core, fonts, fb, v):
    t = v.theme
    ui, small = _faces(v.lang)
    wall = v.wall
    cx, cy, r = 52, 64, 46
    core.sector(fb, cx * 16 + 8, cy * 16 + 8, (r - 1) * 16, r * 16, 0, 360000, t.dim)
    for k in range(60):
        a = k * math.pi / 30
        inner = r - (7 if k % 15 == 0 else 5 if k % 5 == 0 else 2)
        col = t.fg if k % 5 == 0 else t.dim
        core.line(fb, int(round(cx + math.sin(a) * inner)), int(round(cy - math.cos(a) * inner)),
                  int(round(cx + math.sin(a) * (r - 2))), int(round(cy - math.cos(a) * (r - 2))), col)
    s = wall.second + wall.microsecond / 1e6
    m = wall.minute + s / 60
    h = (wall.hour % 12) + m / 60
    _hand(core, fb, cx, cy, h * math.pi / 6, r * 0.5, t.fg, 3)
    _hand(core, fb, cx, cy, m * math.pi / 30, r * 0.78, t.fg, 2)
    _hand(core, fb, cx, cy, s * math.pi / 30, r * 0.88, t.accent, 1, back=8)
    _dot(core, fb, cx, cy, 3, t.accent)
    hh = wall.hour if v.clock_24h else (wall.hour % 12 or 12)
    _text(core, fonts, fb, f"{hh}:{wall.minute:02d}", 128, 40, ui, t.fg, "center")
    wd = ("월화수목금토일" if v.lang != "zh" else "一二三四五六日")[wall.weekday()]
    _text(core, fonts, fb, f"{wall.month}/{wall.day}", 128, 60, small, t.dim, "center")
    _text(core, fonts, fb, f"{wd}요일" if v.lang != "zh" else f"星期{wd}", 128, 74, small, t.accent, "center")


# ── 진공관 친구 ──
def _buddy_state(v) -> tuple[float, bool, bool]:
    """(음량 0~1, 휘파람 중, 박수에 놀람)."""
    f = v.frame
    level = float(getattr(f, "overall", 0.0) or 0.0) if f is not None and not getattr(f, "stale", False) else 0.0
    voiced = bool(f is not None and getattr(f, "voiced", False) and not getattr(f, "stale", False))
    lst = getattr(v.svc, "listen", None) if v.svc is not None else None
    startled = bool(lst is not None and lst.last_clap is not None and v.now - lst.last_clap[1] < 1.5)
    return level, voiced, startled


def draw_buddy(core, fonts, fb, v, x=14, y=22):
    """진공관 캐릭터 약 32×64: 유리관, 필라멘트, 얼굴, 다리."""
    t = v.theme
    _, small = _faces(v.lang)
    level, voiced, startled = _buddy_state(v)
    sleepy = level < 0.05 and not voiced and not startled
    bob = 0 if sleepy else int(round(math.sin(v.now * 3.0) * 1.5))
    gy = y + bob - (3 if startled else 0)
    # 유리관: 둥근 머리 + 몸통
    core.sector(fb, (x + 16) * 16, (gy + 12) * 16, 0, 16 * 16, 270000, 450000, t.dim)
    core.fill_rect(fb, x, gy + 12, 32, 36, t.dim)
    core.sector(fb, (x + 16) * 16, (gy + 12) * 16, 0, 14 * 16, 270000, 450000, t.bg)
    core.fill_rect(fb, x + 2, gy + 12, 28, 34, t.bg)
    # 필라멘트: 음량에 따라 깜빡이며 밝아짐
    glow = 0.35 + 0.65 * min(1.0, level * 1.5 + (0.3 if voiced else 0.0))
    flick = 0.85 + 0.15 * math.sin(v.now * 37.0)
    a = int(255 * glow * flick)
    core.fill_rect(fb, x + 8, gy + 34, 16, 2, t.dim)
    core.blend_rect(fb, x + 8, gy + 34, 16, 2, t.accent, a)
    core.fill_rect(fb, x + 10, gy + 30, 2, 6, t.dim)
    core.fill_rect(fb, x + 20, gy + 30, 2, 6, t.dim)
    core.blend_rect(fb, x + 4, gy + 28, 24, 12, t.accent, a // 6)
    # 받침과 다리
    core.fill_rect(fb, x - 2, gy + 46, 36, 6, t.fg)
    for lx in (x + 6, x + 14, x + 22):
        core.fill_rect(fb, lx, gy + 52, 3, 8 - bob, t.dim)
    # 얼굴
    ey = gy + 14
    if sleepy:
        core.fill_rect(fb, x + 7, ey + 3, 6, 1, t.fg)
        core.fill_rect(fb, x + 19, ey + 3, 6, 1, t.fg)
        zt = (v.now % 2.0) / 2.0
        _text(core, fonts, fb, "z", x + 30 + int(zt * 6), gy - int(zt * 10), small, t.dim)
        _text(core, fonts, fb, "z", x + 36 + int(zt * 6), gy - 8 - int(zt * 10), small, t.dim)
    else:
        size = 5 if startled else 4
        for ex in (x + 8, x + 20):
            core.fill_rect(fb, ex, ey, size, size, t.fg)
            core.fill_rect(fb, ex + 1, ey + 1, 1, 1, t.bg)
    if voiced:
        core.fill_rect(fb, x + 13, ey + 9, 6, 5, t.fg)
        core.fill_rect(fb, x + 14, ey + 10, 4, 3, t.bg)
        nt = (v.now % 1.5) / 1.5
        _text(core, fonts, fb, "♪", x + 32 + int(nt * 8), gy + 4 - int(nt * 14), small, t.accent)
    elif startled:
        core.fill_rect(fb, x + 14, ey + 9, 4, 4, t.fg)
        _text(core, fonts, fb, "!", x + 34, gy - 2, small, t.accent)
    elif not sleepy:
        core.fill_rect(fb, x + 12, ey + 10, 8, 1, t.fg)


def _buddy(core, fonts, fb, v):
    t = v.theme
    ui, small = _faces(v.lang)
    draw_buddy(core, fonts, fb, v)
    wall = v.wall
    hh = wall.hour if v.clock_24h else (wall.hour % 12 or 12)
    _big_text(core, fonts, fb, f"{hh}:{wall.minute:02d}", 110, 36, ui, t.fg, 2, "center")
    _text(core, fonts, fb, f"{wall.second:02d}", 110, 66, small, t.accent, "center")
    _text(core, fonts, fb, date_text(wall, v.lang), 110, 86, small, t.dim, "center")


FACES = {"analog": _analog, "segment": _segment, "binary": _binary, "words": _words, "buddy": _buddy}


def draw_face(face: str, core, fonts, fb, v) -> bool:
    """닉시가 아닌 모양을 그린다. 그렸으면 True (닉시는 pages._clock이 그린다)."""
    fn = FACES.get(face)
    if fn is None:
        return False
    fn(core, fonts, fb, v)
    return True


def draw_sunrise(core, fb, p: float, y0: int = 16, y1: int = 116) -> None:
    """해 뜨는 알람: 아래에서 올라오는 노을. p 0~1."""
    if p <= 0:
        return
    h = y1 - y0
    top = y1 - int(h * min(1.0, 0.25 + p))
    for y in range(top, y1, 4):
        k = (y - top) / max(1, y1 - top)
        core.blend_rect(fb, 0, y, W, 4, SUNRISE, int(255 * p * 0.7 * k))
