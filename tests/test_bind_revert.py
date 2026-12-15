"""조건이 끝나면 연결이 바꾼 핀을 원래대로 (사용자가 찾은 버그: 켜 놓고 끝나도 계속 울림)."""
from datetime import datetime

import pytest

from soundclock.binds import default_revert, has_end, parse_binds, parse_when
from soundclock.config import Config, State
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub

DOOR, WIN = 5, 6

PINS = [{"name": "door", "pin": DOOR, "mode": "in"}, {"name": "win", "pin": WIN, "mode": "in"},
        {"name": "buzz", "pin": 18, "mode": "buzzer"}, {"name": "fan", "pin": 17, "mode": "out"},
        {"name": "lamp", "pin": 12, "mode": "pwm"}]


class Hub:
    def __init__(self, tmp_path, binds, scenes=None):
        st = State.from_config(Config())
        st.gpio_pins = [dict(p) for p in PINS]
        st.binds = binds
        if scenes:
            st.gpio_scenes = scenes
        self.t = 0.0
        self.be = FakeBackend()
        self.hub = GpioHub(Config(), st, backend=self.be, stats_path=tmp_path / "s.json", log_dir=tmp_path / "l",
                           pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0, clock=lambda: self.t)
        assert self.hub.warnings == []

    def at(self, t):
        self.t = t
        self.hub.tick(t)

    def drive(self, pin, on, t):
        self.be.drive(pin, on)
        self.at(t)

    def on(self, name):
        return self.hub.gpio.is_on(name)

    def value(self, name):
        return self.hub.gpio.value(name)

    def event(self, key, t):
        self.hub.trigger(key)
        self.at(t)


def test_door_open_too_long_buzzer_stops_when_door_closes(tmp_path):
    h = Hub(tmp_path, [{"when": "pin:door:on_for:10", "do": "gpio:buzz:on"}])
    h.drive(DOOR, True, 0.0)
    h.at(11.0)
    assert h.on("buzz")                                   # 10초 넘게 열림 → 부저
    h.drive(DOOR, False, 12.0)
    assert not h.on("buzz")                               # 닫히면 부저도 꺼짐
    h.drive(DOOR, True, 20.0)
    h.at(31.0)
    assert h.on("buzz")                                   # 다음에 또 열려 있으면 다시 울림
    h.drive(DOOR, False, 32.0)
    assert not h.on("buzz")


def test_temperature_fan_turns_off_after_cooling(tmp_path):
    h = Hub(tmp_path, [{"when": "temp:>70", "do": "gpio:fan:on"}])
    h.hub.binds.update_temp(75.0, 1.0)
    assert h.on("fan")
    h.hub.binds.update_temp(69.0, 2.0)
    assert h.on("fan")                                    # 2도 아래로 내려가야 끝 (오락가락 막기)
    h.hub.binds.update_temp(67.0, 3.0)
    assert not h.on("fan")


def test_internet_back_stops_buzzer(tmp_path):
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:buzz:on"}])
    h.event("net:offline", 1.0)
    assert h.on("buzz")
    h.event("net:online", 2.0)
    assert not h.on("buzz")


def test_zero_and_lan_pairs_end_too(tmp_path):
    h = Hub(tmp_path, [{"when": "zero:offline", "do": "gpio:buzz:on"},
                       {"when": "lan:up", "do": "gpio:fan:on"}])
    h.event("zero:offline", 1.0)
    h.event("lan:up", 2.0)
    assert h.on("buzz") and h.on("fan")
    h.event("zero:online", 3.0)
    h.event("lan:down", 4.0)
    assert not h.on("buzz") and not h.on("fan")


def test_alarm_end_trigger_stops_buzzer(tmp_path):
    h = Hub(tmp_path, [{"when": "alarm", "do": "gpio:buzz:on"}, {"when": "timer", "do": "gpio:fan:on"}])
    h.hub.binds.fire("alarm", 1.0)
    h.hub.binds.fire("timer", 1.0)
    assert h.on("buzz") and h.on("fan")
    h.hub.binds.fire("end:alarm", 2.0)
    assert not h.on("buzz") and h.on("fan")
    h.hub.binds.fire("end:timer", 3.0)
    assert not h.on("fan")


def test_clock_ring_stop_sends_end_trigger():
    from soundclock.clocks import ClockEngine
    fired = []
    st = State.from_config(Config())
    eng = ClockEngine(st, fire=lambda k: fired.append(k) or 0)
    eng.timer_start(0.0, 1.0)
    eng.tick(2.0, datetime(2026, 12, 14, 7, 0, 0))
    assert "timer" in fired and eng.ring is not None
    eng.stop_ring(3.0)
    assert fired[-1] == "end:timer"


def test_loud_ends_after_quiet(tmp_path):
    h = Hub(tmp_path, [{"when": "loud:-20", "do": "gpio:lamp:100%"}])
    h.hub.binds.update_loud(-10.0, 0.0)
    assert h.value("lamp") == "100%"
    h.hub.binds.update_loud(-12.0, 3.0)                   # 아직 시끄러움
    h.at(6.0)
    assert h.value("lamp") == "100%"
    h.hub.binds.update_loud(-40.0, 7.0)
    h.at(8.5)
    assert h.value("lamp") == "0%"                         # 마지막 큰 소리 뒤 5초 조용 → 끝


def test_manual_change_during_condition_is_kept(tmp_path):
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:lamp:100%"}])
    h.hub.gpio.set("lamp", "30%", "lcd", 0.5)
    h.event("net:offline", 1.0)
    assert h.value("lamp") == "100%"
    h.hub.gpio.set("lamp", "60%", "lcd", 1.5)              # 사람이 바꿨으면
    h.event("net:online", 2.0)
    assert h.value("lamp") == "60%"                        # 건드리지 않는다


def test_restores_previous_level_not_just_off(tmp_path):
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:lamp:100%"}])
    h.hub.gpio.set("lamp", "30%", "lcd", 0.5)
    h.event("net:offline", 1.0)
    h.event("net:online", 2.0)
    assert h.value("lamp") == "30%"


def test_two_conditions_on_same_buzzer(tmp_path):
    h = Hub(tmp_path, [{"when": "pin:door:on_for:10", "do": "gpio:buzz:on"},
                       {"when": "net:offline", "do": "gpio:buzz:on"}])
    h.drive(DOOR, True, 0.0)
    h.at(11.0)
    h.event("net:offline", 12.0)
    h.drive(DOOR, False, 13.0)
    assert h.on("buzz")                                   # 인터넷이 아직 끊겨 있음
    h.event("net:online", 14.0)
    assert not h.on("buzz")


def test_press_keeps_by_default_and_revert_option(tmp_path):
    h = Hub(tmp_path, [{"when": "pin:door:press", "do": "gpio:lamp:on"},
                       {"when": "pin:win:press", "do": "gpio:buzz:on", "revert": True}])
    h.drive(DOOR, True, 0.0)
    h.drive(DOOR, False, 0.5)
    assert h.on("lamp")                                   # 누름은 원래처럼 켜 둔다
    h.drive(WIN, True, 1.0)
    assert h.on("buzz")
    h.drive(WIN, False, 1.5)
    assert not h.on("buzz")                               # 되돌리기를 고르면 뗄 때 꺼짐 (초인종)


def test_revert_false_keeps_old_behaviour(tmp_path):
    h = Hub(tmp_path, [{"when": "temp:>70", "do": "gpio:fan:on", "revert": False}])
    h.hub.binds.update_temp(75.0, 1.0)
    h.hub.binds.update_temp(60.0, 2.0)
    assert h.on("fan")


def test_deleting_or_disabling_active_bind_reverts(tmp_path):
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:buzz:on"},
                       {"when": "temp:>70", "do": "gpio:fan:on"}])
    h.event("net:offline", 1.0)
    h.hub.binds.update_temp(75.0, 1.0)
    assert h.on("buzz") and h.on("fan")
    h.hub.binds.set_binds((), [{"when": "temp:>70", "do": "gpio:fan:on", "enabled": False}])
    assert not h.on("buzz") and not h.on("fan")


def test_reload_keeps_active_condition(tmp_path):
    binds = [{"when": "net:offline", "do": "gpio:buzz:on"}]
    h = Hub(tmp_path, binds)
    h.event("net:offline", 1.0)
    h.hub.binds.set_binds((), [dict(b) for b in binds] + [{"when": "hour", "do": "theme:next"}])
    assert h.on("buzz")                                   # 다른 연결을 더해도 그대로
    h.event("net:online", 2.0)
    assert not h.on("buzz")                               # 끝은 여전히 되돌린다


def test_scene_is_reverted_pin_by_pin(tmp_path):
    scenes = [{"name": "alert", "pins": {"lamp": "80%", "buzz": "on"}}]
    h = Hub(tmp_path, [{"when": "net:offline", "do": "scene:alert"}], scenes=scenes)
    h.hub.gpio.set("lamp", "20%", "lcd", 0.5)
    h.event("net:offline", 1.0)
    assert h.value("lamp") == "80%" and h.on("buzz")
    h.event("net:online", 2.0)
    assert h.value("lamp") == "20%" and not h.on("buzz")


def test_test_run_from_list_is_not_held(tmp_path):
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:buzz:on"}])
    h.hub.binds.run_now(h.hub.binds.binds[0], 1.0)        # 목록의 → 시험 실행
    h.event("net:online", 2.0)
    assert h.on("buzz")                                   # 조건이 시작된 적이 없으니 그대로


@pytest.mark.parametrize("when,ends,default", [
    ("pin:door:on_for:10", True, True), ("pin:door:off_for:10", True, True), ("temp:>70", True, True),
    ("loud:-20", True, True), ("net:offline", True, True), ("usb:added", True, True), ("alarm", True, True),
    ("timer", True, True), ("pin:door:press", True, False), ("pin:door:long", True, False),
    ("pin:door:release", False, False), ("note:C", False, False), ("time:07:00", False, False),
    ("hour", False, False), ("start", False, False), ("clap:2", False, False)])
def test_which_conditions_end(when, ends, default):
    w = parse_when(when)
    assert has_end(w) == ends
    assert default_revert(w) == default


def test_config_revert_key():
    warns = []
    bs = parse_binds([{"when": "temp:>70", "do": "gpio:fan:on", "revert": False},
                      {"when": "temp:>70", "do": "gpio:fan:on", "revert": "yes"}], "config", warns)
    assert bs[0].revert is False and bs[0].reverts is False
    assert bs[1].revert is None and bs[1].reverts is True
    assert any("revert" in w for w in warns)


def test_lcd_editor_end_field(tmp_path):
    from test_lcd_edit import Rig
    st = State.from_config(Config())
    st.gpio_pins = [dict(p) for p in PINS]
    r = Rig(tmp_path, state=st)
    r.press("open:binds")
    r.render()
    r.press("enter")                                      # + 새 연결
    assert r.top == "bindedit"
    ed = r.screen()
    ed.values.update(wk="hold", hpin="door", hev="on_for", secs=10, dk="pin", dpin="buzz", dval="on")
    fs = {f.key: f for f in ed.current_fields("ko")}
    assert fs["revert"].label == "끝나면" and ed.values["revert"] is True
    ed.values["wk"] = "pin"
    ed.changed("wk", "ko")
    ed.values["pev"] = "press"
    fs = {f.key: f for f in ed.current_fields("ko")}
    assert fs["revert"].label == "뗄 때" and ed.values["revert"] is False
    ed.values.update(wk="note", note="C")
    ed.changed("wk", "ko")
    assert "revert" not in {f.key for f in ed.current_fields("ko")}     # 끝이 없는 조건
    ed.values.update(wk="net", nev="offline", dk="notify")
    ed.changed("wk", "ko")
    assert "revert" not in {f.key for f in ed.current_fields("ko")}     # 되돌릴 게 없는 동작
    ed.values.update(dk="pin", dpin="buzz", dval="on")
    ed.current_fields("ko")
    ed.values["revert"] = False
    r.render()
    r.press("enter")
    assert r.state.binds[-1] == {"when": "net:offline", "do": "gpio:buzz:on", "cooldown": 1.0,
                                 "enabled": True, "revert": False}


def test_bind_list_marks_active_condition(tmp_path):
    from soundclock.ui.edit_apps import bind_row
    h = Hub(tmp_path, [{"when": "net:offline", "do": "gpio:buzz:on"}])
    b = h.hub.binds.binds[0]
    assert not bind_row(h.hub, b, "ko").right.startswith("●")
    h.event("net:offline", 1.0)
    assert bind_row(h.hub, b, "ko").right.startswith("●")
    h.event("net:online", 2.0)
    assert not bind_row(h.hub, b, "ko").right.startswith("●")
