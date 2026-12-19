"""부드러운 움직임: 스프링 선택 막대(1/8칸)·목록 굴리기, 설정 스위치·값 막대, 1차 설정 화면 스위치,
움직이는 동안만 60fps, 상태 줄 온도 아껴 읽기, 키가 오면 LCD 루프 바로 깨우기."""
from datetime import datetime

import numpy as np

from soundclock.render.themes import THEMES
from soundclock.ui import base
from soundclock.ui.base import ListView
from soundclock.ui.form import Field, is_onoff

from test_app import make_app
from test_screen import WALL, ctl, steps
from test_ui_apps import Env


def settle(e, secs=1.0):
    return e.frame(secs)


# ── 목록 막대 ────────────────────────────────────────────────────────

def test_list_bar_glides_on_a_spring_and_lands_crisp(tmp_path):
    e = Env(tmp_path)
    e.s.navigator.push("soundset")
    fb = settle(e).copy()
    scr = e.s.registry.get("soundset")
    t = THEMES[e.state.theme]
    col = fb[15:116, 4]
    assert set(np.unique(col)) <= {t.fg, t.bg}                     # 멈춰 있으면 막대 가장자리가 또렷하다
    assert fb[15, 2] == t.bg and fb[15, 3] == t.fg                  # 귀퉁이 한 점은 예전처럼 비어 있다
    e.s.command("down", e.t[0])
    mid = e.frame(0.05).copy()
    assert 0.0 < scr.list.bar.value < 1.0 and scr.list.moving
    edge = set(np.unique(mid[15:116, 4])) - {t.fg, t.bg}
    assert edge                                                   # 미끄러지는 중: 가장자리를 1/8칸으로 섞는다
    fb = settle(e)
    assert scr.list.bar.value == 1.0 and not scr.list.moving
    assert set(np.unique(fb[15:116, 4])) <= {t.fg, t.bg}


def test_list_scrolls_under_a_still_bar_and_wraps_without_a_long_ride():
    lv = ListView()
    n = 20
    for _ in range(5):
        lv.move(1, n)
    for _ in range(40):
        lv.tick(0.02)
    assert (lv.sel, lv.top, lv.pos) == (5, 0, 5.0)
    lv.move(1, n)                                                 # 끝 줄에서 한 칸 더: 목록이 굴러간다
    lv.tick(0.03)
    assert 0.0 < lv.scroll.value < 1.0 and abs(lv.pos - 5.0) < 1e-9   # 막대는 그 자리, 목록만 움직인다
    for _ in range(40):
        lv.tick(0.02)
    lv.sel, lv.top = 19, 14
    lv.move(0, n)
    for _ in range(40):
        lv.tick(0.02)
    lv.move(1, n)                                                 # 맨 끝 → 맨 처음: 목록은 바로, 막대는 미끄러져
    assert lv.scroll.value == 0.0 and abs(lv.bar.value - 5.0) < 1e-9
    for _ in range(40):
        lv.tick(0.02)
    assert lv.bar.value == 0.0 and not lv.moving


# ── 설정 칸: 스위치 · 값 막대 ──────────────────────────────────────────

def test_onoff_fields_become_switches_but_other_words_stay_text():
    assert is_onoff(Field("a", "A", [(True, "켜짐"), (False, "꺼짐")]))
    assert is_onoff(Field("a", "A", [(False, "关"), (True, "开")]))
    assert not is_onoff(Field("a", "A", [(True, "예"), (False, "아니요")]))
    assert not is_onoff(Field("a", "A", [(1, "켜짐"), (0, "꺼짐")]))
    assert not is_onoff(Field("a", "A", [(True, "켜짐 (화면만)"), (False, "꺼짐")]))


def test_switch_knob_slides_with_a_little_bounce(tmp_path):
    e = Env(tmp_path)
    e.state.notes_enabled = True
    e.s.navigator.push("soundset")
    settle(e)
    scr = e.s.registry.get("soundset")
    assert scr.rows("ko")[1].switch == 1.0
    e.cmd("down")
    e.s.command("left", e.t[0])                                   # 음 명령 끄기
    e.frame(0.05)
    sw = scr._springs["sw:notes_enabled"]
    assert 0.0 < sw.value < 1.0 and scr.moving
    lowest = 1.0
    for _ in range(20):
        e.frame(0.05)
        lowest = min(lowest, sw.value)
    assert lowest < 0.0                                           # 살짝 지나쳤다가
    assert sw.value == 0.0 and sw.settled                         # 딱 선다
    assert scr.values["notes_enabled"] is False


def test_volume_slider_follows_the_value(tmp_path):
    e = Env(tmp_path)
    e.state.volume = 0.6
    e.s.navigator.push("soundset")
    settle(e)
    scr = e.s.registry.get("soundset")
    assert scr.rows("ko")[0].meter == 0.6 and scr.rows("ko")[0].right == "60%"
    e.s.command("right", e.t[0])
    e.frame(0.05)
    m = scr._springs["m:volume"]
    assert m.target == 0.7 and 0.6 < m.value < 0.7
    settle(e)
    assert m.value == 0.7


# ── 1차 설정 화면 ────────────────────────────────────────────────────

def test_classic_settings_switch_follows_the_state():
    s = ctl()
    s.state.page = 4
    s.frame(0.0, WALL, None, 0, False)
    steps(s, 0.0, 1.0)
    on = s.frame(1.0, WALL, None, 0, False).copy()
    assert s._knobs["notes_enabled"].value == 1.0
    s.state.notes_enabled = False                                 # 앱이 Enter 결과를 적용한 것처럼
    s.frame(1.05, WALL, None, 0, False)
    k = s._knobs["notes_enabled"].value
    assert 0.0 < k < 1.0 and s.animating
    steps(s, 1.05, 2.0)
    off = s.frame(2.0, WALL, None, 0, False)
    assert s._knobs["notes_enabled"].value == 0.0 and not np.array_equal(on, off)


def test_classic_settings_bar_keeps_its_speed_when_keys_come_fast():
    s = ctl()
    s.state.page = 4
    s.frame(0.0, WALL, None, 0, False)
    s.up_down(+1, 0.0)
    s.frame(0.05, WALL, None, 0, False)
    v1 = s._sel.v
    s.up_down(+1, 0.05)                                           # 미끄러지는 중에 또 누름
    s.frame(0.1, WALL, None, 0, False)
    assert s._sel.v > 0 and v1 > 0                                # 멈췄다 다시 출발하지 않는다
    steps(s, 0.1, 1.0)
    assert s.sel_pos == 2.0


# ── 움직일 때만 빠르게 ────────────────────────────────────────────────

def test_controller_reports_motion_only_while_something_moves():
    s = ctl()
    s.state.page = 4
    s.frame(0.0, WALL, None, 0, False)
    steps(s, 0.0, 1.0)
    assert not s.animating
    s.up_down(+1, 1.0)
    assert s.animating
    steps(s, 1.0, 2.0)
    assert not s.animating
    s.nav(+1, 2.0)                                                # 쪽 넘기기
    assert s.animating
    steps(s, 2.0, 3.0)
    assert not s.animating


def test_frame_period_is_60fps_only_while_moving_with_the_c_core(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path)
    app.render_step(0.0)
    for k in range(1, 40):
        app.render_step(k * 0.05)
    assert abs(app.frame_period() - 1 / 30) < 1e-9                # numpy 코어는 언제나 30fps까지
    monkeypatch.setattr(app.core, "name", "c", raising=False)
    assert abs(app.frame_period() - 1 / 30) < 1e-9                # 가만히 있으면 config 값
    app.screen.toast("a", "b", 2.0)
    assert abs(app.frame_period() - 1 / 60) < 1e-9                # 움직이는 동안 60fps
    app.state.smooth_motion = False
    assert abs(app.frame_period() - 1 / 30) < 1e-9


def test_key_wakes_the_lcd_loop_right_away(tmp_path):
    app, _ = make_app(tmp_path)
    app._started = True
    assert not app._wake.is_set()
    app.handle_lcd_command("down", 0.0)
    assert app._wake.is_set()


def test_status_line_reads_cpu_temperature_every_two_seconds(monkeypatch):
    import soundclock.gpio.fan as fan
    calls = []
    monkeypatch.setattr(fan, "read_cpu_temp", lambda: calls.append(1) or 48.0)
    monkeypatch.setitem(base._TEMP, "at", None)
    assert base._cpu_temp(100.0) == 48.0
    base._cpu_temp(100.5)
    base._cpu_temp(101.9)
    assert len(calls) == 1
    base._cpu_temp(102.1)
    assert len(calls) == 2


def test_icon_menu_and_lookset_report_motion(tmp_path):
    e = Env(tmp_path)
    e.state.menu_style = "icons"
    e.cmd("enter")
    menu = e.s.registry.get("menu")
    assert not menu.moving and not e.s.animating
    e.s.command("right", e.t[0])
    e.frame(0.05)
    assert menu.moving and e.s.animating
    settle(e)
    assert not menu.moving
    e.s.navigator.push("lookset")
    settle(e)
    look = e.s.registry.get("lookset")
    assert not look.moving
    e.s.command("right", e.t[0])
    e.frame(0.05)
    assert look.moving and look.prev == "icons" and 0.0 < look.slide.value < 1.0
    settle(e)
    assert not look.moving and look.prev is None


def test_wall_time_jumps_do_not_disturb_motion(tmp_path):
    e = Env(tmp_path)
    e.s.navigator.push("soundset")
    settle(e)
    scr = e.s.registry.get("soundset")
    e.s.command("down", e.t[0])
    e.w[0] += 3600 * 5                                            # NTP로 시계가 크게 뛰어도
    e.frame(0.05)
    assert 0.0 < scr.list.bar.value < 1.0                         # 움직임은 monotonic으로만
    assert isinstance(datetime.fromtimestamp(e.w[0]), datetime)


def test_sound_settings_labels_fit_beside_their_meters(tmp_path):
    """값 막대 줄의 이름이 …로 잘리지 않는다 (중국어 "摩尔斯速度 25WPM" 포함)."""
    from soundclock.render.pages import _faces
    from soundclock.ui.base import METER_W, fit_row
    for lang in ("ko", "zh"):
        e = Env(tmp_path / lang)
        e.state.language = lang
        e.state.morse_wpm = 25
        e.s.navigator.push("soundset")
        settle(e)
        scr = e.s.registry.get("soundset")
        ui, small = _faces(lang)
        rows = [r for r in scr.rows(lang) if r.meter is not None]
        assert len(rows) == 4 and rows[-1].right == ("25 WPM" if lang == "ko" else "25WPM")
        room = (152 - 2) - (METER_W + 4) - 6                    # 스크롤 막대 있는 목록: 오른쪽 끝 − 막대 − 왼쪽 여백
        for r in rows:
            assert fit_row(e.s.fonts, r.label, r.right, room, ui, small) == (r.label, r.right), r.label
