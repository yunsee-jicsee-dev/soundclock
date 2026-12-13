from datetime import datetime

import pytest

from soundclock.config import Config, State
from soundclock.gpio.actions import ActionRunner, SceneRunner, parse_action
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.gpio.manager import GpioManager
from soundclock.gpio.schedule import MinuteTicker, ScheduleItem, due, next_due
from soundclock.gpio.spec import FanConfig, GpioConfig, PinSpec, SceneSpec


def test_parse_action_kinds_and_refusals():
    assert str(parse_action("gpio:lamp:pulse:300")) == "gpio:lamp:pulse:300"
    assert parse_action("scene:movie").arg == "movie"
    assert parse_action("open:tuner").kind == "open" and parse_action("lcd:menu").arg == "menu"
    assert parse_action("theme:next").arg == "next" and parse_action("theme:6").arg == "6"
    assert parse_action("notify:안녕|본문").arg == "안녕|본문"
    for bad, word in [("run:rm -rf /", "받지 않아요"), ("timer:0", "1~1440"), ("key:F3", "key:"), ("sound:boom", "sound:"),
                      ("volume:+200", "volume:"), ("morse:한글", "morse:"), ("gpio:lamp", "모양"),
                      ("gpio:lamp:blue", "모르는 값"), ("open:nope", "모르는 앱"), ("lcd:up", "lcd:"),
                      ("theme:9", "theme:"), ("zap:1", "모르는 동작"), ("nocolon", "모양"),
                      ("gpio:lamp:blink", "다음 단계")]:
        with pytest.raises(ValueError, match=word):
            parse_action(bad)
    assert parse_action("run:ls", allow_run=True).kind == "run"
    assert parse_action("key:f14").arg == "F14" and parse_action("timer:5").arg == "5"
    assert parse_action("morse:sos").arg == "SOS" and parse_action("volume:-5").arg == "-5"


def test_runner_handlers_and_not_yet():
    r = ActionRunner()
    assert "아직 안 돼요" in r.run("timer:5", "lcd")
    got = []
    r.handlers["timer"] = lambda arg, src, now: got.append((arg, src)) or None
    assert r.run("timer:5", "note") is None and got == [("5", "note")]
    r.handlers["sound"] = lambda arg, src, now: 1 / 0
    assert "sound:beep" in r.run("sound:beep", "lcd")


def _gpio(*specs):
    events = []
    m = GpioManager(GpioConfig(pins=specs), FakeBackend(), clock=lambda: 0.0, on_event=events.append)
    events.clear()
    return m, events


def test_scene_runs_pins_and_fades_pwm_with_one_event():
    m, events = _gpio(PinSpec("lamp", 17), PinSpec("led", 18, mode="pwm"))
    sc = SceneRunner(m, (SceneSpec("movie", "영화", (("lamp", "on"), ("led", "60%")), fade_s=2.0),))
    assert sc.run("movie", "scene", now=0.0) is None
    assert m.is_on("lamp") and m.value("led") == "0%" and sc.fading
    sc.tick(1.0)
    assert m.value("led") == "30%"
    sc.tick(2.5)
    assert m.value("led") == "60%" and not sc.fading
    led = [e for e in events if e.name == "led"]
    assert [(e.old, e.new, e.source) for e in led] == [("0%", "60%", "scene")]
    assert "없어요" in sc.run("nope")


def test_action_runner_routes_to_gpio_scene_ui_and_notify():
    m, _ = _gpio(PinSpec("lamp", 17))
    ui, notes = [], []
    r = ActionRunner(m, SceneRunner(m, (SceneSpec("off", "", (("lamp", "off"),)),)), ui.append,
                     lambda t, b: notes.append((t, b)))
    assert r.run("gpio:lamp:on", "terminal") is None and m.is_on("lamp")
    assert r.run("scene:off", "terminal") is None and not m.is_on("lamp")
    assert r.run("open:pins", "terminal") is None and r.run("lcd:home", "x") is None
    assert r.run("notify:제목|본문", "x") is None
    assert ui == ["open:pins", "lcd:home"] and notes == [("제목", "본문")]
    assert "받지 않아요" in r.run("run:ls", "terminal")
    assert "없어요" in r.run("gpio:ghost:on", "terminal")


def test_minute_ticker_jump_rules():
    t = MinuteTicker()
    base = datetime(2026, 12, 12, 7, 0, 30).timestamp()
    assert t.step(base) == []
    assert [d.minute for d in t.step(base + 60)] == [1]
    assert t.step(base + 70) == []
    assert [d.minute for d in t.step(base + 60 * 10)] == [9, 10]      # 앞으로 튐: 마지막 2분만
    assert t.step(base + 60 * 5) == []                                # 뒤로 튐: 아무것도
    assert [d.minute for d in t.step(base + 60 * 6)] == [6]


def test_schedule_due_next_and_texts():
    a = ScheduleItem(7, 30, [True] * 5 + [False] * 2, "lamp", "on", True)
    b = ScheduleItem(22, 0, [True] * 7, "scene:night", "scene", True)
    off = ScheduleItem(8, 0, [True] * 7, "lamp", "off", False)
    sat = datetime(2026, 12, 12, 7, 30)                 # 토요일
    mon = datetime(2026, 12, 14, 7, 30)
    assert due([a, b, off], sat) == [] and due([a, b, off], mon) == [a]
    assert a.action_text() == "gpio:lamp:on" and b.action_text() == "scene:night"
    nxt = next_due([a, b, off], datetime(2026, 12, 12, 21, 0).timestamp())
    assert nxt[0] is b and nxt[1] == datetime(2026, 12, 12, 22, 0)
    nxt = next_due([a], datetime(2026, 12, 12, 21, 0).timestamp())
    assert nxt[1] == mon
    assert a.days_text() == "평일" and b.days_text("zh") == "每天"
    assert ScheduleItem(days=[True, False, True, False, False, False, False]).days_text() == "월수"
    assert ScheduleItem.from_dict(a.to_dict()) == a


def _hub(tmp_path, schedules=(), clock=None, wall=None):
    pins = (PinSpec("lamp", 17), PinSpec("fan", 13), PinSpec("door", 27, mode="in"))
    cfg = Config(gpio=GpioConfig(pins=pins, fan=FanConfig(pin="fan"),
                                 scenes=(SceneSpec("all", "", (("lamp", "on"),)),)))
    state = State(schedules=[s.to_dict() for s in schedules])
    t = clock or [0.0]
    w = wall or [datetime(2026, 12, 12, 7, 29, 30).timestamp()]
    be = FakeBackend()
    ui, notes = [], []
    hub = GpioHub(cfg, state, backend=be, stats_path=tmp_path / "s.json", log_dir=tmp_path / "log",
                  ui=ui.append, notify=lambda a, b: notes.append(a), clock=lambda: t[0],
                  wall=lambda: w[0], pinctrl_runner=lambda: ({}, "pinctrl 없음"), read_temp=lambda: 70.0)
    return hub, be, t, w, ui, notes


def test_hub_runs_schedule_fan_and_counts_stats(tmp_path):
    sch = ScheduleItem(7, 30, [True] * 7, "lamp", "on", True)
    hub, be, t, w, ui, notes = _hub(tmp_path, [sch])
    hub.tick()
    assert not hub.gpio.is_on("lamp") and hub.gpio.is_on("fan")          # 70°C → 팬 켜짐
    w[0] += 40
    t[0] += 40
    hub.tick()
    assert hub.gpio.is_on("lamp") and hub.gpio.last_change("lamp")[0] == "schedule"
    be.drive(27, True)
    hub.tick()
    snap = hub.snapshot()
    door = next(r for r in snap["pins"] if r["name"] == "door")
    assert door["today"]["presses"] == 1 and snap["backend"] == "fake"
    assert hub.stats.sources("lamp", w[0]) == {"schedule": 1}
    assert len(hub.log.recent) >= 3


def test_hub_close_turns_off_saves_stats_and_writes_log(tmp_path):
    hub, be, t, w, ui, notes = _hub(tmp_path)
    hub.actions.run("gpio:lamp:on", "terminal")
    t[0] += 120
    hub.close()
    assert not be.devices[17].level and (tmp_path / "s.json").exists()
    rows = list((tmp_path / "log").glob("*.csv"))[0].read_text().splitlines()
    assert any(r.endswith("lamp,17,1,0,end") for r in rows)
    hub2, *_ = _hub(tmp_path)
    assert hub2.stats.sum_days("lamp", w[0], 1)["on_s"] >= 119


def test_hub_buttons_go_to_ui_and_auto_off_notifies(tmp_path):
    from soundclock.gpio.spec import ButtonsConfig
    pins = (PinSpec("heater", 17, auto_off_min=1),)
    cfg = Config(gpio=GpioConfig(pins=pins, buttons=ButtonsConfig(ok=5)))
    t = [0.0]
    be = FakeBackend()
    ui, notes = [], []
    hub = GpioHub(cfg, State(), backend=be, stats_path=tmp_path / "s.json", log_dir=tmp_path / "l",
                  ui=ui.append, notify=lambda a, b: notes.append((a, b)), clock=lambda: t[0],
                  pinctrl_runner=lambda: ({}, ""))
    be.drive(5, True)
    hub.tick()
    assert ui == ["button:enter"]
    hub.actions.run("gpio:heater:on", "lcd")
    t[0] += 61
    hub.tick()
    assert not hub.gpio.is_on("heater") and notes[0][0] == "heater 꺼짐"
    hub.set_pinlog(False)
    assert hub.log.enabled is False
