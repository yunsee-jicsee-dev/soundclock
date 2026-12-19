"""Del 키: 목록에서 고른 것, 편집 화면에서 고치던 것을 한 번에 지운다 (0 두 번과 같은 일)."""
from soundclock.config import Config, State, load_state
from soundclock.keyroute import Act, KeyEvent, KeyRouter, Route

from test_lcd_edit import Rig

LAMP = {"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out", "label": "전등"}
FAN = {"name": "fan", "kind": "fan", "pin": 13, "mode": "out", "label": "팬"}
ALARM = {"hh": 7, "mm": 30, "days": [True] * 5 + [False] * 2, "on": True, "sunrise": False}
SCHED = {"hh": 7, "mm": 30, "days": [True] * 7, "target": "lamp", "action": "on", "enabled": True}


def rig(tmp_path, **fields):
    st = State.from_config(Config())
    for k, v in fields.items():
        setattr(st, k, v)
    return Rig(tmp_path, st)


def test_delete_keys_route_only_in_lcd_mode():
    r = KeyRouter(("KEY_SCROLLLOCK",))
    assert r.handle(KeyEvent("KEY_DELETE", 1, 0)) == Route(Act.PASS)        # 평소엔 그대로 OS로
    r.handle(KeyEvent("KEY_DELETE", 0, 0))
    r.set_mode(True, 0)
    assert r.handle(KeyEvent("KEY_DELETE", 1, 1)) == Route(Act.CONSUME, "del")
    assert r.handle(KeyEvent("KEY_DELETE", 0, 1)) == Route(Act.CONSUME)
    assert r.handle(KeyEvent("KEY_KPDOT", 1, 1)) == Route(Act.CONSUME, "del")  # 숫자패드 Del
    assert r.handle(KeyEvent("KEY_DELETE", 2, 1)) == Route(Act.CONSUME)       # 꾹 눌러도 한 번만


def test_del_in_pin_list_and_detail(tmp_path):
    r = rig(tmp_path, gpio_pins=[dict(LAMP), dict(FAN)])
    r.press("open:pins")
    r.render()
    r.press("del")                                          # 첫 줄(전등) 바로 지움, 목록에 그대로
    assert r.hub.gpio.names == ["fan"] and r.top == "pins"
    assert [p["name"] for p in load_state(r.path, Config()).gpio_pins] == ["fan"]
    r.press("right", "right")                               # 팬 상세 2쪽에서도
    assert r.top == "pindetail"
    r.press("del")
    assert r.hub.gpio.names == [] and r.top == "pins"
    r.render()
    r.press("del")                                          # "+ 새 핀" 줄: 아무 일 없음
    assert r.top == "pins"


def test_del_in_editor_deletes_at_once(tmp_path):
    r = rig(tmp_path, alarms=[dict(ALARM), dict(ALARM, hh=9)])
    r.press("open:alarm")
    r.render()
    r.press("enter")
    assert type(r.screen()).__name__ == "AlarmEdit"
    r.press("del")                                          # 0 0 대신 Del 한 번
    assert [a["hh"] for a in r.state.alarms] == [9] and type(r.screen()).__name__ == "AlarmApp"
    r.press("del")                                          # 목록에서도
    assert r.state.alarms == []


def test_del_new_item_editor_does_nothing(tmp_path):
    r = rig(tmp_path)
    r.press("open:alarm")
    r.render()
    r.press("enter", "del")                                 # 새 알람 화면: 지울 게 없다
    assert type(r.screen()).__name__ == "AlarmEdit" and r.state.alarms == []


def test_del_in_scene_schedule_bind_lists(tmp_path):
    r = rig(tmp_path, gpio_pins=[dict(LAMP)],
            gpio_scenes=[{"name": "movie", "kind": "movie", "label": "영화", "fade_s": 0.0, "pins": {"lamp": "on"}}],
            schedules=[dict(SCHED), dict(SCHED, hh=8)],
            binds=[{"when": "note:C", "do": "gpio:lamp:on", "cooldown": 1.0, "enabled": True},
                   {"when": "melody:C E G", "do": "gpio:lamp:off", "cooldown": 1.0, "enabled": True}])
    r.press("open:scenes")
    r.render()
    r.press("del")
    assert r.state.gpio_scenes == [] and r.hub.scenes.names() == []
    r.press("back", "open:schedules")
    r.render()
    r.press("down", "del")                                  # 두 번째 예약
    assert [s["hh"] for s in r.state.schedules] == [7] and r.top == "schedules"
    r.press("back", "open:melody")
    r.render()
    r.press("del")                                          # 멜로디 = 멜로디 연결
    assert [b["when"] for b in r.state.binds] == ["note:C"]
    r.press("back", "open:binds")
    r.render()
    r.press("del")
    assert r.state.binds == [] and r.hub.binds.binds == []


def test_del_in_knock_slots(tmp_path):
    r = rig(tmp_path)
    r.press("open:knock", "down")
    r.state.knocks = [None, {"n": 4, "ratios": [0.25, 0.25, 0.5]}, None]
    r.press("del")                                          # 0은 두 번, Del은 한 번
    assert not r.state.knocks[1]


def test_del_where_nothing_to_delete_is_ignored(tmp_path):
    r = rig(tmp_path)
    r.render()
    r.press("del")                                          # 홈
    r.press("open:timer", "del")
    r.render()
    assert r.top == "timer"
