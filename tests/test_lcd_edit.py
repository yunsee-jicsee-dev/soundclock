"""2단계 A: config 없이 LCD 화면과 키로만 핀·장면·버튼·팬·연결을 만든다."""
from datetime import datetime

from soundclock.app import App
from soundclock.binds import BindEngine, parse_binds, parse_when
from soundclock.config import Config, State, load_state
from soundclock.gpio.actions import ActionRunner
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.gpio.manager import PinEvent
from soundclock.notecmd import Trigger
from soundclock.render.core import load_core
from soundclock.render.text import FontBank

from test_app import FONTS, FakeAudio, FakeDisplay, FakeKeyboard, FakeNotifier, FakeVK

import pytest


class Rig:
    """App + 가짜 GPIO. press()는 화면 이동이 끝나도록 시계를 1초씩 민다."""

    def __init__(self, tmp_path, state=None):
        cfg = Config()
        self.state = state or State.from_config(cfg)
        self.backend = FakeBackend()
        self.hub = GpioHub(cfg, self.state, backend=self.backend, stats_path=tmp_path / "ps.json",
                           log_dir=tmp_path / "log", pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0,
                           ui=lambda c: self.app.handle_lcd_command(c, self.t))
        self.vk = FakeVK()
        self.t = 0.0
        self.app = App(cfg, self.state, tmp_path / "state.json", display=FakeDisplay(), audio=FakeAudio(),
                       keyboard=FakeKeyboard(), vk=self.vk, notifier=FakeNotifier(), core=load_core("numpy"),
                       fonts=FontBank(FONTS), hub=self.hub, clock=lambda: self.t)
        self.path = tmp_path / "state.json"

    def press(self, *cmds):
        for c in cmds:
            self.t += 1.0
            self.app.handle_lcd_command(c, self.t)

    @property
    def top(self):
        return self.app.screen.top_id

    def screen(self):
        return self.app.screen.registry.get(self.app.screen.navigator.top)

    def render(self):
        self.app.render_step(self.t)


def test_add_pin_from_lcd_only(tmp_path):
    r = Rig(tmp_path)
    r.press("open:pins")
    r.render()                                             # 핀이 없어도 "+ 새 핀" 줄이 있다
    r.press("enter")                                       # + 새 핀
    assert r.top == "pinedit"
    r.press("right")                                       # 종류: 전등 → LED (pwm)
    r.render()
    r.press("enter")
    assert r.top == "pins"
    assert r.hub.gpio.names == ["led"] and r.hub.gpio.spec("led").mode == "pwm"
    assert r.hub.gpio.spec("led").label == "LED" and r.hub.gpio.spec("led").pin == 2
    saved = load_state(r.path, Config())
    assert saved.gpio_pins[0]["name"] == "led" and saved.gpio_pins[0]["mode"] == "pwm"
    r.press("enter")                                       # 목록에서 켜고 끄기
    assert r.hub.gpio.is_on("led")


def test_edit_and_delete_pin_from_detail_page(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out", "label": "전등"}]
    r = Rig(tmp_path, st)
    r.press("open:pins", "right")                          # 핀 상세
    assert r.top == "pindetail"
    r.press(*["right"] * 5)                                # 6쪽: 설정
    r.render()
    r.press("enter")
    assert r.top == "pinedit"
    r.press("down", "right")                               # 핀 번호를 다음 빈 번호로
    r.press("enter")
    assert r.hub.gpio.spec("lamp").pin != 17 and r.state.gpio_pins[0]["pin"] == r.hub.gpio.spec("lamp").pin
    r.press("enter", "zero")                               # 다시 고치기 → 0 한 번: 아직 안 지움
    assert r.hub.gpio.names == ["lamp"]
    r.press("zero")                                        # 3초 안에 한 번 더 (press가 1초씩)
    assert r.hub.gpio.names == [] and r.top == "pins"


def test_scene_from_lcd(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "lamp", "pin": 17, "mode": "out"}, {"name": "led", "pin": 18, "mode": "pwm"}]
    r = Rig(tmp_path, st)
    r.press("open:scenes", "enter")                        # + 새 장면
    assert r.top == "sceneedit"
    r.press("enter")                                       # 바꿀 핀이 없으면 저장 안 함
    assert r.top == "sceneedit"
    r.press("down", "down", "right")                       # lamp: 그대로 → 켜기
    r.press("down", "right", "right", "right", "right")    # led: 10%
    r.render()
    r.press("enter")
    assert r.state.gpio_scenes[0]["pins"] == {"lamp": "on", "led": "10%"}
    assert r.hub.scenes.names() == ["movie"]
    r.press("enter")                                       # 장면 실행
    assert r.hub.gpio.is_on("lamp") and r.hub.gpio.value("led") == "10%"


def test_gpio_settings_buttons_and_fan(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "fan", "kind": "fan", "pin": 13, "mode": "out"}]
    r = Rig(tmp_path, st)
    r.press("open:gpioset")
    r.render()
    r.press(*["down"] * 4, "right")                        # 버튼 확인 → 첫 빈 핀
    r.press(*["down"] * 4, "right")                        # 팬 핀 → fan
    r.press("enter")
    assert r.hub.cfg.buttons.ok == 2 and r.hub.cfg.fan.pin == "fan" and r.top == "home"
    assert r.state.gpio_buttons["ok"] == 2 and r.state.gpio_fan["pin"] == "fan"
    r.t += 1
    r.backend.drive(2, True)                               # 새 버튼 확인 = enter → 홈에서 메뉴
    r.hub.tick(r.t)
    assert r.top == "menu"


def test_bind_note_to_pin_from_lcd(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "lamp", "pin": 17, "mode": "out"}]
    r = Rig(tmp_path, st)
    r.press("open:binds", "enter")                         # + 새 연결
    assert r.top == "bindedit"
    r.render()
    r.press("enter")                                       # 기본: 음 도 → 전등 켜기
    assert r.state.binds == [{"when": "note:C", "do": "gpio:lamp:on", "cooldown": 1.0, "enabled": True}]
    r.app.handle_trigger(Trigger("C", "F13", "C5", 523.0, "도"))
    assert r.hub.gpio.is_on("lamp")
    r.render()
    r.press("enter")                                       # 고치기: 무엇을 값 → 끄기
    fields = [f.key for f in r.screen().current_fields("ko")]
    r.press(*["down"] * fields.index("dval"), "right")
    r.press("enter")
    assert r.state.binds[0]["do"] == "gpio:lamp:off"
    r.t += 5
    r.app.handle_trigger(Trigger("C", "F13", "C5", 523.0, "도"))
    assert not r.hub.gpio.is_on("lamp")


# ── 연결 엔진 ─────────────────────────────────────────────────────────

def test_parse_when_forms():
    assert parse_when("note:도").key == "note:C"
    assert parse_when("melody:도-미 솔").key == "melody:C E G"
    assert parse_when("melody:도미솔").arg == "C E G"
    assert parse_when("time:7:05:15").key == "time:07:05:15"
    assert parse_when("pin:door:on_for:60").secs == 60
    assert parse_when("temp:>75").op == ">" and parse_when("loud:-20").num == -20
    assert parse_when("HOUR").key == "hour"
    for bad in ("note:C#", "clap:4", "pin:door:hold", "time:25:00", "temp:>200", "loud:5", "zap:1", "melody:C"):
        with pytest.raises(ValueError):
            parse_when(bad)


def _engine(binds, gpio=None, blocked=False):
    ran = []
    runner = ActionRunner()
    runner.run = lambda a, src, now=0.0, allow_run=False: ran.append((str(a), src)) or None
    clock = [0.0]
    eng = BindEngine(runner, clock=lambda: clock[0], wall=lambda: 1000.0, gpio=gpio,
                     sound_blocked=lambda: blocked, read_temp=lambda: None)
    warns = eng.set_binds(binds, ())
    return eng, ran, clock, warns


def test_engine_fire_cooldown_and_sound_block():
    eng, ran, clock, warns = _engine([{"when": "clap:2", "do": ["gpio:lamp:toggle", "notify:박수"]},
                                      {"when": "note:C", "do": "run:ls"}])
    assert warns == []
    assert eng.fire("clap:2", 0.0) == 1 and ran == [("gpio:lamp:toggle", "clap"), ("notify:박수", "clap")]
    assert eng.fire("clap:2", 0.5) == 0                    # 쉬는 시간 1초
    assert eng.fire("clap:2", 1.6) == 1
    eng2, ran2, _, _ = _engine([{"when": "clap:2", "do": "theme:next"}], blocked=True)
    assert eng2.fire("clap:2", 0.0) == 0                   # 우리가 소리를 낼 때 / Pi 소리 입력
    warns = []
    assert parse_binds([{"when": "note:C", "do": "run:ls"}], "lcd", warns) == [] and "run" in warns[0]


def test_engine_pins_time_temp_loud(tmp_path):
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "door", "pin": 5, "mode": "in"}, {"name": "lamp", "pin": 17, "mode": "out"}]
    st.binds = [{"when": "pin:door:press", "do": "gpio:lamp:on"},
                {"when": "pin:door:long", "do": "gpio:lamp:off"},
                {"when": "pin:lamp:on_for:60", "do": "notify:오래 켜짐"},
                {"when": "time:07:30:12345", "do": "gpio:lamp:on"},
                {"when": "temp:>70", "do": "notify:뜨거워요"},
                {"when": "loud:-20", "do": "notify:시끄러워요"}]
    clock = [0.0]
    notes = []
    backend = FakeBackend()
    hub = GpioHub(Config(), st, backend=backend, stats_path=tmp_path / "s.json", log_dir=tmp_path / "l",
                  pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0, clock=lambda: clock[0],
                  notify=lambda t, b: notes.append(t))
    assert hub.warnings == []
    backend.drive(5, True)
    hub.tick(0.0)
    assert hub.gpio.is_on("lamp")                          # 누름 → 켜기
    clock[0] = 1.2
    hub.tick(1.2)
    assert not hub.gpio.is_on("lamp")                      # 길게 → 끄기
    backend.drive(5, False)
    hub.tick(1.3)
    hub.gpio.set("lamp", "on", "lcd", 2.0)
    clock[0] = 63.0
    hub.tick(63.0)
    hub.tick(64.0)
    assert notes.count("오래 켜짐") == 1                    # 켜짐 한 번에 한 번만
    hub.binds.on_minute(datetime(2026, 12, 14, 7, 30))      # 월요일 7:30
    hub.binds.update_temp(71.0, 70.0)
    hub.binds.update_temp(72.0, 80.0)                       # 아직 다시 무장 안 됨
    hub.binds.update_temp(67.0, 90.0)
    hub.binds.update_temp(71.0, 100.0)
    assert notes.count("뜨거워요") == 2
    hub.binds.update_loud(-10.0, 200.0)
    hub.binds.update_loud(-10.0, 205.0)                     # 10초 쉬기
    hub.binds.update_loud(-30.0, 220.0)
    assert notes.count("시끄러워요") == 1
    hub.close()


def test_rebind_keeps_last_fired():
    eng, ran, clock, _ = _engine([{"when": "hour", "do": "theme:next"}])
    eng.fire("hour", 5.0)
    eng.set_binds([{"when": "hour", "do": "theme:next"}], ())
    assert eng.binds[0].count == 1 and eng.binds[0].last_fired == 5.0


def test_nine_favorites_by_default_and_lcd_picker(tmp_path):
    from soundclock import appids
    from soundclock.config import load_config
    r = Rig(tmp_path)
    assert len(r.app.screen.favorites) == 9 and r.app.screen.favorites[:5] == appids.OLD_DEFAULT_FAVORITES
    r.press("page8")                                       # 숫자 9 = 연결 목록
    assert r.top == "binds"
    r.press("open:favset")
    r.render()
    r.press("down", "right")                               # 2칸: 주파수 → 다음 화면
    r.press(*["down"] * 7, "left")                         # 9칸: 연결 목록 → 앞 화면
    r.press("enter")
    favs = r.app.screen.favorites
    assert len(favs) == 9 and favs[1] != "freq" and favs[8] != "binds" and r.state.favorites == list(favs)
    assert load_state(r.path, Config()).favorites == list(favs)
    r.press("open:favset", "zero", "zero")                 # 0 두 번: 기본으로
    assert r.state.favorites == [] and r.app.screen.favorites == appids.DEFAULT_FAVORITES
    p = tmp_path / "c.toml"                                # 예전 기본 파일이 적은 5칸은 9칸으로
    p.write_text('[ui]\nfavorites = ["home", "freq", "spectrum", "eye", "settings"]\n', encoding="utf-8")
    assert load_config(p)[0].ui.favorites == appids.DEFAULT_FAVORITES
