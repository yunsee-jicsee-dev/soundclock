from datetime import datetime
from pathlib import Path

import numpy as np

from conftest import make_frame
from soundclock.config import State, UiConfig
from soundclock.render.core import load_core
from soundclock.render.screen import (FADE_S, SLIDE_S, TOAST_HOLD_S, TOAST_IN_S, TOAST_OUT_S, ScreenController,
                                      SettingsChange)
from soundclock.render.text import FontBank
from soundclock.render.themes import THEMES

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
WALL = datetime(2026, 12, 12, 15, 5, 8)
_FONTS = FontBank(FONTS)          # 마스크 캐시를 테스트끼리 같이 쓴다


def ctl(core="numpy"):
    return ScreenController(load_core(core), _FONTS, State(), UiConfig())


def vf(t):
    return make_frame(1046.5, t, voiced=True)


def qf(t):
    return make_frame(None, t, voiced=False)


def steps(s, t0, t1, dt=0.05, f=None):
    """t0 다음부터 t1까지 dt 간격으로 프레임을 그린다 (dt가 0.1초로 잘리므로 시간은 이걸로 진행)."""
    n = int(round((t1 - t0) / dt))
    for k in range(1, n + 1):
        s.frame(t0 + k * dt, WALL, f, 0, False)


def test_slide_timing_and_nav_ignored_while_sliding():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    s.nav(+1, 0.0)
    s.nav(+1, 0.0)                                         # 두 번째는 무시
    assert s.state.page == 1 and s.sliding
    steps(s, 0.0, 0.19, dt=0.019)
    assert 130 <= s.slide_offset <= 150                    # e(0.5) = 0.875
    steps(s, 0.19, 0.45)
    assert not s.sliding and s.state.page == 1


def test_nav_wraps_and_backward_slide_composes_from_left():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    s.nav(-1, 0.0)
    assert s.state.page == 8                               # 기본 즐겨찾기 9칸
    fb_mid = s.frame(0.05, WALL, None, 0, False).copy()
    steps(s, 0.05, 1.0)
    end = s.frame(1.05, WALL, None, 0, False)
    assert not np.array_equal(fb_mid, end)


def test_auto_switch_and_manual_hold():
    s = ctl()
    t = 0.0
    while t < 1.2:
        s.frame(t, WALL, vf(t), 0, False)
        t += 0.05
    assert s.state.page == 1                               # 시계 → 주파수
    while t < 12.0:
        s.frame(t, WALL, qf(t), 0, False)
        t += 0.05
    assert s.state.page == 0                               # 10초 조용 → 시계
    s.nav(+1, t)
    s.nav(+1, t + 0.5)                                     # 수동으로 스펙트럼(2)
    for k in range(int(40 / 0.05)):
        s.frame(t + 1 + k * 0.05, WALL, vf(0), 0, False)
    assert s.state.page == 2                               # 수동 페이지에서는 자동 전환 없음


def test_auto_switch_respects_manual_hold_and_auto_page_off():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    s.nav(+1, 0.0)
    steps(s, 0.0, 1.0)
    s.nav(-1, 1.0)                                         # 손으로 시계로 돌아옴
    steps(s, 1.0, 20.0, f=vf(0))
    assert s.state.page == 0                               # 수동 넘김 후 30초 동안은 자동 전환 없음
    steps(s, 20.0, 33.0, f=vf(0))
    assert s.state.page == 1
    s2 = ctl()
    s2.state.auto_page = False
    steps(s2, 0.0, 3.0, f=vf(0))
    assert s2.state.page == 0


def test_toast_lifecycle_and_queue():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    for i in range(5):
        s.toast(f"t{i}", "b", 0.0)
    assert [x.title for x in s.toasts] == ["t2", "t3", "t4"]
    steps(s, 0.0, 0.1)
    assert -30 < s.toast_y < 4
    steps(s, 0.1, 1.0)
    assert s.toast_y == 4
    steps(s, 1.0, 2.3)
    assert s.toasts[0].title == "t3"                       # t2는 0.25+1.6+0.3초 뒤 끝남
    assert TOAST_IN_S + TOAST_HOLD_S + TOAST_OUT_S == 2.15


def test_theme_change_and_settings_enter():
    s = ctl()
    ch = s.up_down(+1, 0.0)
    assert ch == SettingsChange("theme", 1) and s.state.theme == 1 and s.toasts[-1].body == THEMES[1].name
    s.state.page = 4
    assert s.up_down(+1, 1.0) is None and s.settings_sel == 1
    assert s.enter(1.0) == SettingsChange("notes_enabled", False) and s.state.notes_enabled is True
    s.up_down(-1, 1.0)
    assert s.enter(1.0) == SettingsChange("source", "desktop")
    s.state.page = 0
    assert s.enter(1.0) is None


def test_theme_crossfade_blends_then_settles():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    old = s.frame(0.01, WALL, None, 0, False).copy()
    s.up_down(+1, 0.01)
    mid = s.frame(0.11, WALL, None, 0, False).copy()      # FADE_S의 절반
    steps(s, 0.11, 0.11 + FADE_S + 0.1)
    new = s.frame(0.5, WALL, None, 0, False)
    assert not np.array_equal(mid, old) and not np.array_equal(mid, new)


def test_wall_clock_jump_and_bad_dt():                     # Review Focus 4
    s = ctl()
    s.frame(100.0, datetime(2026, 1, 1, 9, 0), None, 0, False)
    s.nav(+1, 100.0)
    s.frame(99.0, datetime(2026, 12, 12, 21, 0), None, 0, False)     # monotonic이 뒤로 감
    s.frame(5000.0, datetime(2026, 12, 12, 21, 0), None, 0, False)   # 크게 앞으로
    assert s.last_dt <= 0.1 and s.state.page == 1


def test_smoothing_runs_per_frame_dt():
    a, b = ctl(), ctl()
    f = vf(0.0)
    for k in range(30):
        a.frame(k / 30, WALL, f, 0, False)
    for k in range(60):
        b.frame(k / 60, WALL, f, 0, False)
    np.testing.assert_allclose(a.bars_level, b.bars_level, atol=0.02)


def test_lcd_mode_badge_and_frame_shape():
    s = ctl()
    a = s.frame(0.0, WALL, None, 0, False).copy()
    s.set_lcd_mode(True)
    b = s.frame(0.01, WALL, None, 0, False)
    assert b.shape == (128, 160) and b.dtype == np.uint16 and not np.array_equal(a, b)
    assert SLIDE_S == 0.38


def test_number_key_goto_slides_in_the_right_direction():
    s = ctl()
    s.frame(0.0, WALL, None, 0, False)
    s.goto(3, 0.0)
    assert s.state.page == 3 and s.sliding and s._slide_dir == 1
    steps(s, 0.0, 0.5)
    s.goto(1, 0.5)
    assert s.state.page == 1 and s._slide_dir == -1
    steps(s, 0.5, 1.0)
    s.goto(1, 1.0)
    assert not s.sliding                                  # 같은 화면이면 그대로


def test_settings_selection_glides_and_value_change_rolls():
    s = ctl()
    s.state.page = 4
    s.frame(0.0, WALL, None, 0, False)
    s.up_down(+1, 0.0)
    s.frame(0.05, WALL, None, 0, False)
    assert 0.0 < s.sel_pos < 1.0                          # 미끄러지는 중
    steps(s, 0.05, 0.5)
    assert s.sel_pos == 1.0
    s.state.notes_enabled = False                         # 앱이 Enter 결과를 적용한 것처럼
    s.frame(0.55, WALL, None, 0, False)
    assert s.rolls["notes_enabled"][0] == "켜짐"
    steps(s, 0.55, 1.0)
    assert "notes_enabled" not in s.rolls


def test_enter_flashes_and_language_switch_crossfades():
    s = ctl()
    s.state.page = 4
    s.frame(0.0, WALL, None, 0, False)
    s.settings_sel = 4
    assert s.enter(0.0) == SettingsChange("language", "zh") and s.flash > 0
    before = s.frame(0.01, WALL, None, 0, False).copy()
    s.state.language = "zh"
    mid = s.frame(0.11, WALL, None, 0, False).copy()
    steps(s, 0.11, 0.6)
    after = s.frame(0.65, WALL, None, 0, False)
    assert not np.array_equal(mid, before) and not np.array_equal(mid, after) and "language" not in s.rolls


def test_intro_starts_dark_and_opens():
    s = ScreenController(load_core("numpy"), _FONTS, State(), UiConfig(), intro=True)
    first = s.frame(0.0, WALL, None, 0, False).copy()
    steps(s, 0.0, 1.2)
    later = s.frame(1.25, WALL, None, 0, False)
    assert (first != 0).sum() < 400 and (later != 0).sum() > 2000
