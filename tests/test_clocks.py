"""2단계 C: 알람(벽시계 튐, 한 번 알람, 다시 울림, 저절로 멈춤, 휘파람 끄기, 해 뜨기), 타이머, 스톱워치,
뽀모도로, 정각 알림, 울림 창, 시계 앱 (LCD 키만으로)."""
from datetime import datetime, timedelta

import pytest

from soundclock.clocks import ClockEngine, alarm_days_text, next_alarm_dt
from soundclock.config import Config, HOME_FACES, State, load_state
from soundclock.render.faces import words_lines

from test_lcd_edit import Rig

MON = datetime(2026, 12, 14, 7, 29, 30)      # 월요일


class Box:
    def __init__(self, state=None):
        self.state = state or State()
        self.saved, self.notes, self.sounds, self.fired, self.pins, self.rings = [], [], [], [], [], []
        self.pin_now = {}

        def save(k, v):
            setattr(self.state, k, v)
            self.saved.append((k, v))

        def set_pin(name, value):
            self.pins.append((name, value))
            self.pin_now[name] = value
            return None

        self.eng = ClockEngine(self.state, save=save, notify=lambda t, b, c: self.notes.append((t, b, c)),
                               play=self.sounds.append, fire=lambda trig: self.fired.append(trig) or 1,
                               set_pin=set_pin, pin_value=lambda n: self.pin_now.get(n),
                               on_ring=self.rings.append)
        self.now = 100.0
        self.wall = MON

    def step(self, secs=1.0, n=1):
        for _ in range(n):
            self.now += secs
            self.wall += timedelta(seconds=secs)
            self.eng.tick(self.now, self.wall)

    def jump(self, delta_s):
        self.wall += timedelta(seconds=delta_s)
        self.eng.tick(self.now, self.wall)


def alarm(hh=7, mm=30, days=None, on=True, sunrise=False):
    return {"hh": hh, "mm": mm, "days": days if days is not None else [True] * 5 + [False] * 2, "on": on,
            "sunrise": sunrise}


def test_alarm_rings_once_and_survives_backward_jump():
    b = Box()
    b.state.alarms = [alarm()]
    b.step(1, 10)
    assert b.eng.ring is None
    b.step(1, 25)                                        # 07:30:05
    assert b.eng.ring is not None and b.eng.ring.kind == "alarm" and b.eng.ring.big == "07:30"
    assert b.fired == ["alarm"] and b.notes[-1][2] is True    # 데스크톱 카드도
    assert b.sounds and b.sounds[0] == "alarm"
    b.eng.stop_ring(b.now)
    b.jump(-40)                                          # 벽시계가 07:29로 뒤로 튐
    b.step(1, 60)
    assert b.eng.ring is None and b.fired == ["alarm", "end:alarm"]   # 한 번만 울리고, 끌 때 끝을 알림


def test_forward_jump_skips_old_alarms_but_catches_recent():
    b = Box()
    b.state.alarms = [alarm(7, 30), alarm(7, 40)]
    b.step()
    b.jump(11 * 60)                                      # 07:29 → 07:40: 07:30은 2분 넘게 지남
    assert b.eng.ring is not None and b.eng.ring.big == "07:40"
    b2 = Box()
    b2.state.alarms = [alarm(7, 30)]
    b2.step()
    b2.jump(90)                                          # 07:31:00 → 07:30은 1분 전이라 울림
    assert b2.eng.ring is not None


def test_days_filter_and_one_shot_turns_off():
    b = Box()
    b.state.alarms = [alarm(days=[False] * 5 + [True] * 2)]     # 주말만
    b.step(1, 60)
    assert b.eng.ring is None
    b = Box()
    b.state.alarms = [alarm(days=[False] * 7)]                 # 한 번
    b.step(1, 60)
    assert b.eng.ring is not None and b.state.alarms[0]["on"] is False and b.saved[0][0] == "alarms"


def test_snooze_and_auto_stop():
    b = Box()
    b.state.alarms = [alarm()]
    b.state.snooze_min = 5
    b.step(1, 40)
    assert b.eng.snooze(b.now) and b.eng.ring is None
    b.step(10, 29)                                       # 290초
    assert b.eng.ring is None
    b.step(10, 2)
    assert b.eng.ring is not None and b.eng.ring.big == "07:30"
    b.step(10, 31)                                       # 5분 넘게 안 끔 → 저절로 멈춤
    assert b.eng.ring is None and "5분" in b.notes[-1][1]


def test_whistle_in_quiet_gaps_stops_alarm():
    b = Box()
    b.state.alarms = [alarm()]
    b.step(1, 40)
    eng = b.eng
    dt = 1024 / 48000
    t = b.now
    stopped = False
    for k in range(60):                                  # 소리가 나는 동안(quiet=False)은 세지 않음
        t += dt
        stopped |= eng.whistle(True, dt, t, quiet=False)
    assert not stopped
    for k in range(int(0.85 / dt)):
        t += dt
        stopped |= eng.whistle(True, dt, t, quiet=True)
    assert stopped


def test_alarm_pin_blinks_and_turns_off():
    b = Box()
    b.state.alarms = [alarm()]
    b.state.alarm_pin = "buzz"
    b.step(1, 40)
    b.step(0.1, 10)
    values = [v for n, v in b.pins if n == "buzz"]
    assert "on" in values and "off" in values
    b.eng.stop_ring(b.now)
    assert b.pins[-1] == ("buzz", "off")


def test_sunrise_ramps_pin_and_stops_when_person_changes_it():
    b = Box()
    b.wall = datetime(2026, 12, 14, 7, 10, 0)
    b.state.alarms = [alarm(sunrise=True)]
    b.state.sunrise_pin, b.state.sunrise_min = "bed", 15
    b.step(1, 1)
    assert b.eng.sunrise is None and not b.pins          # 아직 20분 전
    b.step(60, 6)                                        # 07:16 → 14분 전
    assert b.eng.sunrise is not None and b.pins
    first = int(b.pins[-1][1].rstrip("%"))
    b.step(60, 6)
    later = int(b.pins[-1][1].rstrip("%"))
    assert later > first
    b.pin_now["bed"] = "off"                              # 사람이 껐다
    n = len(b.pins)
    b.step(60, 2)
    assert len(b.pins) == n
    b2 = Box()
    b2.wall = datetime(2026, 12, 14, 7, 29, 0)
    b2.state.alarms = [alarm(sunrise=True)]
    b2.state.sunrise_pin = "bed"
    b2.step(1, 70)
    assert b2.eng.ring is not None and b2.pins[-1] == ("bed", "100%")


def test_timer_pause_resume_and_ring():
    b = Box()
    eng = b.eng
    eng.timer_set(10)
    assert eng.timer_toggle(b.now)
    b.step(1, 4)
    assert not eng.timer_toggle(b.now)                   # 멈춤: 6초 남음
    b.step(1, 20)
    assert eng.timer.remaining(b.now) == pytest.approx(6.0) and eng.ring is None
    eng.timer_toggle(b.now)
    b.step(1, 7)
    assert eng.ring is not None and eng.ring.kind == "timer" and "10초" in eng.ring.body
    assert b.fired == ["timer"] and not eng.timer.running()
    eng.stop_ring(b.now)
    eng.timer_start(b.now, 300)
    b.step(60, 5)
    assert eng.ring.body == "5분이 지났어요"


def test_stopwatch_laps_and_reset():
    b = Box()
    eng = b.eng
    eng.sw_toggle(b.now)
    b.step(1.5)
    eng.sw_lap(b.now)
    b.step(2.0)
    eng.sw_lap(b.now)
    assert [round(l[1], 2) for l in eng.sw.laps] == [1.5, 2.0] and round(eng.sw.laps[-1][2], 2) == 3.5
    eng.sw_toggle(b.now)
    b.step(10)
    assert eng.sw.elapsed(b.now) == pytest.approx(3.5)
    eng.sw_action("reset", b.now)
    assert eng.sw.elapsed(b.now) == 0 and eng.sw.laps == []


def test_pomodoro_cycle_with_long_break():
    b = Box()
    b.state.pomo = [25, 5, 15, 2]
    eng = b.eng
    eng.pomo_toggle(b.now)
    phases = []
    for _ in range(4):
        b.step(eng.pomo_left(b.now) + 0.1)
        phases.append(eng.pomo.phase)
    assert phases == ["short", "focus", "long", "focus"] and eng.pomo.done == 2
    assert b.sounds.count("chime") == 4 and eng.pomo.running()
    eng.pomo_next(b.now)
    assert eng.pomo.phase == "short"
    eng.pomo_reset()
    assert eng.pomo.phase == "focus" and eng.pomo.done == 2 and not eng.pomo.running()


def test_hourly_chime_only_when_on():
    b = Box()
    b.wall = datetime(2026, 12, 14, 14, 59, 30)
    b.step(1, 40)
    assert not b.notes
    b = Box()
    b.state.chime = True
    b.wall = datetime(2026, 12, 14, 14, 59, 30)
    b.step(1, 40)
    assert b.notes[-1][0] == "3시예요" and b.sounds == ["chime"]
    b.state.alarm_sound = "screen"
    b.step(3600, 1)
    assert b.notes[-1][0] == "4시예요" and b.sounds == ["chime"]


def test_text_helpers():
    assert alarm_days_text([True] * 5 + [False] * 2, "ko") == "평일"
    assert alarm_days_text([True, False, True, False, True, False, False], "ko") == "월수금"
    assert alarm_days_text([False] * 7, "zh") == "一次"
    a = alarm(days=[False] * 5 + [True] * 2)
    assert next_alarm_dt(a, MON) == datetime(2026, 12, 19, 7, 30)
    assert words_lines(datetime(2026, 1, 1, 15, 5), "ko") == ["오후", "세 시", "오 분"]
    assert words_lines(datetime(2026, 1, 1, 14, 0), "zh") == ["下午", "两点", "整"]
    assert words_lines(datetime(2026, 1, 1, 9, 42), "zh")[2] == "四十二分"


# ── App과 화면 ──

def test_ring_window_takes_keys_and_scroll_lock_stops(tmp_path):
    r = Rig(tmp_path)
    played = []
    r.app.speaker.play = played.append
    r.app.clocks.timer_start(r.t, 2)
    r.t += 3
    r.render()
    assert r.app.screen.ring is not None and r.app.sound_blocked(r.t)
    r.press("up")                                        # 아무 키나 → 끄기
    r.render()
    assert r.app.screen.ring is None
    r.state.alarms = [alarm(r.app.wall().hour, r.app.wall().minute, days=[True] * 7)]
    r.app.clocks._last_min = None
    r.render()
    assert r.app.screen.ring.kind == "alarm"
    r.press("down")                                      # ▼ 다시 울림
    r.render()
    assert r.app.screen.ring is None and r.app.clocks.snooze_at is not None
    r.app.clocks.snooze_at = (r.t, r.app.clocks.snooze_at[1])
    r.render()
    assert r.app.screen.ring is not None
    r.app.handle_lcd_command("toggle", r.t)              # Scroll Lock: 조작 모드 대신 끄기
    r.render()
    assert r.app.screen.ring is None and not r.app.lcd_mode


def test_actions_start_timer_and_stop_alarm(tmp_path):
    r = Rig(tmp_path)
    assert r.hub.actions.run("timer:5", "bind", r.t) is None
    r.render()
    assert r.app.clocks.timer.running() and r.app.clocks.timer.total == 300
    r.app._ui_cmd("stopwatch:toggle", r.t)
    assert r.app.clocks.sw.start is not None


def test_alarm_made_and_deleted_with_keys_only(tmp_path):
    r = Rig(tmp_path)
    r.press("open:alarm")
    r.render()
    r.press("enter")                                     # + 새 알람
    r.render()
    r.press("right")                                     # 시 7 → 8
    r.press("down", "left", "left")                      # 분 0 → 58
    r.press("down", "left")                              # 반복: 평일 → 요일 고르기
    r.render()
    r.press("down", "down", "right")                     # 화요일 끄기
    r.press("enter")
    assert r.top == "alarm"
    a = r.state.alarms[0]
    assert (a["hh"], a["mm"]) == (8, 58) and a["days"] == [True, False, True, True, True, False, False]
    assert load_state(r.path, Config()).alarms[0]["mm"] == 58
    r.press("right")                                     # 목록에서 → 끄기
    assert r.state.alarms[0]["on"] is False
    r.press("enter")
    r.render()
    r.press("zero", "zero")
    assert r.state.alarms == []


def test_timer_app_presets_and_start(tmp_path):
    r = Rig(tmp_path)
    r.press("open:timer")
    r.render()
    r.press("page3")                                     # 숫자 4 = 10분
    assert r.app.clocks.timer.total == 600
    r.press("right", "up", "up")                         # 초 +2
    assert r.app.clocks.timer.total == 602
    r.press("enter")
    assert r.app.clocks.timer.running() and r.state.timer_s == 602
    r.render()
    r.press("zero")
    assert not r.app.clocks.timer.running()


def test_faces_world_settings(tmp_path):
    r = Rig(tmp_path)
    r.press("open:faces")
    r.render()
    r.press("right", "enter")
    assert r.state.home_face == "analog"
    r.press("open:worldclock")
    r.render()
    r.press("down", "right")                             # 상하이 → 다음 도시
    assert r.state.world[1] != "Asia/Shanghai" and len(r.state.world) == 5
    r.render()
    r.press("open:clockset")
    r.render()
    r.press("right")                                     # 정각 알림 꺼짐 → 켜짐
    r.press("down", "down", "down", "right", "enter")    # 다시 울림 5 → 10분
    assert r.state.chime is True and r.state.snooze_min == 10


def test_every_face_and_clock_app_renders(tmp_path):
    r = Rig(tmp_path)
    for face in HOME_FACES:
        r.state.home_face = face
        r.press("lcd:home")
        r.render()
    r.app.clocks.sunrise = 0.6
    r.render()
    for app in ("faces", "alarm", "timer", "stopwatch", "pomodoro", "worldclock", "calendar", "clockset"):
        r.press("open:" + app)
        r.render()
        assert r.top == app
        r.press("enter")
        r.render()
        r.press("lcd:home")
    r.render()


def test_bind_editor_clock_kinds(tmp_path):
    r = Rig(tmp_path)
    r.press("open:binds")
    r.render()
    r.press("enter")
    ed = r.screen()
    ed.values.update(wk="alarm", dk="timer", tmin=10)
    r.render()
    r.press("enter")
    assert r.state.binds[-1]["when"] == "alarm" and r.state.binds[-1]["do"] == "timer:10"
    r.app.clocks._start_ring(__import__("soundclock.clocks", fromlist=["Ring"]).Ring(
        "alarm", "알람 · 07:30", "", "07:30", r.t), r.t)
    r.hub.binds.fire("alarm", r.t + 5)
    r.render()
    assert r.app.clocks.timer.running() and r.app.clocks.timer.total == 600
