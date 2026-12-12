from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from conftest import make_frame
from soundclock.config import State
from soundclock.render.core import load_core
from soundclock.render.pages import (H, PAGE_NAMES, SETTINGS_ITEMS, W, View, clock_text, date_text,
                                     render_badge, render_page, render_toast, setting_value_text)
from soundclock.render.text import FontBank
from soundclock.render.themes import THEMES

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
OUT = Path(__file__).resolve().parent / "out"
WALL = datetime(2026, 12, 12, 15, 5, 8)


def sample_view(theme=THEMES[0], hz=1046.5, **kw):
    v = dict(wall=WALL, frame=make_frame(hz, 1.0, voiced=hz is not None),
             bars=np.linspace(0.1, 0.9, 32), peaks=np.linspace(0.2, 1.0, 32), eye=0.6,
             hold_progress=0.4, lcd_mode=False, mic_missing=False, clock_24h=True, theme=theme,
             state=State(), settings_sel=1)
    v.update(kw)
    return View(**v)


def render(page, view):
    fb = np.zeros((H, W), np.uint16)
    render_page(load_core("numpy"), FontBank(FONTS), fb, page, view)
    return fb


def save_png(fb, path):
    v = fb.astype(np.uint32)
    rgb = np.stack([((v >> 11) & 31) * 255 // 31, ((v >> 5) & 63) * 255 // 63, (v & 31) * 255 // 31], axis=-1)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb.astype(np.uint8)).resize((W * 3, H * 3), Image.NEAREST).save(path)


def test_clock_and_date_text():
    d = datetime(2026, 12, 12, 15, 5)
    assert clock_text(d, True) == (None, "15:05") and clock_text(d, False) == ("오후", "3:05")
    assert clock_text(datetime(2026, 1, 1, 0, 0), False) == ("오전", "12:00")
    assert clock_text(datetime(2026, 1, 1, 12, 30), False) == ("오후", "12:30")
    assert date_text(d) == "12월 12일 토요일"


def test_setting_values():
    s = State()
    assert setting_value_text("source", s) == "마이크" and setting_value_text("notes_enabled", s) == "켜짐"
    s.source = "desktop"
    s.backlight = False
    assert setting_value_text("source", s) == "Pi 소리" and setting_value_text("backlight", s) == "꺼짐"
    assert SETTINGS_ITEMS == ("source", "notes_enabled", "auto_page", "backlight", "language") and len(PAGE_NAMES) == 5


@pytest.mark.parametrize("page", range(5))
@pytest.mark.parametrize("ti", range(3))
def test_every_page_renders(page, ti):
    fb = render(page, sample_view(theme=THEMES[ti]))
    assert (fb != THEMES[ti].bg).sum() > 300
    save_png(fb, OUT / f"p{page}_t{ti}.png")      # 눈으로 확인용, 커밋하지 않음


def test_freq_page_quiet_vs_voiced():
    a, b = render(1, sample_view(hz=None)), render(1, sample_view(hz=1046.5))
    assert not np.array_equal(a, b)
    save_png(a, OUT / "p1_quiet.png")


def test_clock_12h_and_mic_missing_differ_from_default():
    base = render(0, sample_view())
    assert not np.array_equal(base, render(0, sample_view(clock_24h=False)))
    assert not np.array_equal(base, render(0, sample_view(mic_missing=True)))


def test_toast_and_badge_draw_over_page():
    core, fonts = load_core("numpy"), FontBank(FONTS)
    fb = render(0, sample_view())
    before = fb.copy()
    render_toast(core, fonts, fb, "C6 감지", "F13 실행", 4, THEMES[0])
    render_badge(core, fonts, fb, THEMES[0])
    assert not np.array_equal(before, fb)
    save_png(fb, OUT / "toast_badge.png")


def test_font_masks_are_cached_and_non_empty():
    fonts = FontBank(FONTS)
    m1 = fonts.mask("도레미", "ui", 12)
    assert m1 is fonts.mask("도레미", "ui", 12) and m1.dtype == np.uint8 and m1.max() == 255
    assert set(np.unique(m1)) <= {0, 255}                     # 픽셀 글꼴은 안티에일리어싱 없음
    assert fonts.measure("88", "nixie", 46)[0] > fonts.measure("8", "nixie", 46)[0]


@pytest.mark.parametrize("page", range(5))
def test_every_page_renders_in_chinese(page):
    fb = render(page, sample_view(lang="zh"))
    assert (fb != THEMES[0].bg).sum() > 300
    save_png(fb, OUT / f"p{page}_zh.png")


def test_settings_highlight_glides_and_value_rolls():
    still = render(4, sample_view(settings_sel=1))
    gliding = render(4, sample_view(settings_sel=1, sel_y=0.5))
    rolling = render(4, sample_view(settings_sel=1, rolls={"notes_enabled": ("꺼짐", 0.5)}))
    flashing = render(4, sample_view(settings_sel=1, flash=0.8))
    assert not np.array_equal(still, gliding) and not np.array_equal(still, rolling)
    assert not np.array_equal(still, flashing)
    save_png(gliding, OUT / "p4_glide.png")
    save_png(rolling, OUT / "p4_roll.png")


def test_clock_digit_crossfade_differs_from_settled():
    settled = render(0, sample_view())
    fading = render(0, sample_view(clock_prev="15:04", clock_fade=0.5))
    assert not np.array_equal(settled, fading)
