import time
from pathlib import Path

from soundclock.analysis import RingBuffer
from soundclock.app import App
from soundclock.config import Config, NotesConfig, State, load_state
from soundclock.desktop.copy import LCD_MODE_OFF, LCD_MODE_ON, MIC_MISSING, NOTES_OFF
from soundclock.notecmd import Trigger
from soundclock.render.core import load_core
from soundclock.render.screen import SettingsChange
from soundclock.render.text import FontBank

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"


class FakeVK:
    def __init__(self):
        self.taps, self.released = [], []

    def tap(self, key, hold_s=0.03):
        self.taps.append(key)

    def emit(self, code, value):
        pass

    def release(self, codes):
        self.released.extend(codes)

    def close(self):
        pass


class FakeNotifier:
    def __init__(self):
        self.shown = []

    def show(self, title, body):
        self.shown.append((title, body))


class FakeAudio:
    def __init__(self):
        self.buf = RingBuffer(8192)
        self.last_audio_at = 0.0
        self.status = "ok"
        self.restarts = 0
        self.started = self.stopped = False

    def restart(self):
        self.restarts += 1

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class FakeDisplay:
    def __init__(self):
        self.frames, self.backlight_calls = [], []

    def show(self, data):
        self.frames.append(bytes(data))

    def backlight(self, on):
        self.backlight_calls.append(on)


class FakeKeyboard:
    def __init__(self):
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class Fakes:
    def __init__(self, app, **parts):
        self.app = app
        self.__dict__.update(parts)

    @property
    def screen_toasts(self):
        return [(t.title, t.body) for t in self.app.screen.toasts]


def make_app(tmp_path, run=None):
    cfg = Config(notes=NotesConfig(run=run or {}))
    parts = dict(display=FakeDisplay(), audio=FakeAudio(), keyboard=FakeKeyboard(), vk=FakeVK(), notifier=FakeNotifier())
    app = App(cfg, State.from_config(cfg), tmp_path / "state.json", core=load_core("numpy"), fonts=FontBank(FONTS),
              **parts)
    return app, Fakes(app, **parts)


def test_trigger_flow_with_run_and_failure(tmp_path):
    app, f = make_app(tmp_path, run={"C": ["true"], "D": ["/nonexistent/x"]})
    app.handle_trigger(Trigger("C", "F13", "C6", 1046.5, "도"))
    assert f.vk.taps == ["F13"] and f.notifier.shown[-1] == ("도 감지 · F13", "true 실행했어요")
    assert f.screen_toasts[-1] == ("C6 감지", "F13 실행")
    app.handle_trigger(Trigger("D", "F14", "D5", 587.3, "레"))
    assert f.notifier.shown[-1] == ("명령을 실행하지 못했어요", "레(F14)에 연결한 명령을 확인해 주세요")
    app.handle_trigger(Trigger("E", "F15", "E5", 659.3, "미"))
    assert f.notifier.shown[-1] == ("미 감지 · F15", "E5 · 659Hz를 0.5초 유지했어요")


def test_trigger_without_virtual_keyboard_still_notifies(tmp_path):
    app, f = make_app(tmp_path)
    app.vk = None
    app.handle_trigger(Trigger("C", "F13", "C6", 1046.5, "도"))
    assert f.notifier.shown[-1][0] == "도 감지 · F13"


def test_settings_apply_persist_and_side_effects(tmp_path):
    app, f = make_app(tmp_path)
    app.apply_setting(SettingsChange("source", "desktop"))
    assert f.audio.restarts == 1 and app.notes_enabled is False and load_state(app.state_path, app.cfg).source == "desktop"
    app.apply_setting(SettingsChange("backlight", False))
    assert f.display.backlight_calls[-1] is False
    app.apply_setting(SettingsChange("notes_enabled", False))
    assert f.notifier.shown[-1] == NOTES_OFF


def test_lcd_mode_and_mic_notifications(tmp_path):
    app, f = make_app(tmp_path)
    app.handle_lcd_command("toggle", 0.0)
    assert f.notifier.shown[-1] == LCD_MODE_ON and app.lcd_mode and app.screen.lcd_mode
    app.handle_lcd_command("exit", 1.0)
    assert f.notifier.shown[-1] == LCD_MODE_OFF and not app.screen.lcd_mode
    app.on_mic_status("missing")
    app.on_mic_status("missing")
    app.on_mic_status("ok")
    app.on_mic_status("missing")
    assert f.notifier.shown.count(MIC_MISSING) == 2              # 끊길 때마다 한 번씩


def test_lcd_navigation_and_enter_toast(tmp_path):
    app, f = make_app(tmp_path)
    app.handle_lcd_command("left", 0.0)
    assert app.state.page == 8                                    # 시계에서 왼쪽 → 마지막 칸 (9칸)
    app.screen.frame(0.0, app.wall(), None, 0, False)
    for k in range(10):
        app.screen.frame(0.05 * (k + 1), app.wall(), None, 0, False)
    app.handle_lcd_command("page4", 0.6)
    assert app.state.page == 4                                    # 숫자 5 → 설정
    for k in range(8):
        app.screen.frame(0.6 + 0.05 * (k + 1), app.wall(), None, 0, False)
    app.handle_lcd_command("down", 1.0)                           # 소리 명령 줄
    app.handle_lcd_command("enter", 1.0)
    assert app.state.notes_enabled is False and f.screen_toasts[-1] == ("소리 명령", "꺼짐")
    assert load_state(app.state_path, app.cfg).notes_enabled is False
    app.state.page = 0
    app.handle_lcd_command("up", 2.0)
    assert app.state.theme == 6 and load_state(app.state_path, app.cfg).theme == 6   # 7개 테마에서 0 → 위 → 6


def test_start_stop_runs_threads_and_blanks_lcd(tmp_path):
    app, f = make_app(tmp_path)
    app.start()
    app.on_key_command("toggle")                                  # 키보드 스레드에서 온 것처럼
    time.sleep(0.4)
    app.stop()
    assert f.audio.started and f.audio.stopped and f.keyboard.started and f.keyboard.stopped
    assert len(f.display.frames) >= 3 and all(len(x) == 40960 for x in f.display.frames)
    assert f.display.frames[-1] == bytes(40960) and f.display.backlight_calls[-1] is False
    assert app.screen.lcd_mode is True                            # 대기열을 거쳐 LCD 스레드에서 적용됨


def test_number_key_command_and_language_switch(tmp_path):
    from soundclock.desktop.copy import for_lang
    app, f = make_app(tmp_path)
    app.handle_lcd_command("page2", 0.0)
    assert app.state.page == 2
    app.apply_setting(SettingsChange("language", "zh"))
    assert load_state(app.state_path, app.cfg).language == "zh"
    app.handle_lcd_command("toggle", 1.0)
    assert f.notifier.shown[-1] == for_lang("zh").LCD_MODE_ON
    app.handle_trigger(Trigger("C", "F13", "C6", 1046.5, "도"))
    assert f.notifier.shown[-1] == ("检测到 Do · F13", "C6 · 1046Hz 保持了 0.5 秒")
    assert f.screen_toasts[-1] == ("检测到 C6", "执行 F13")


# ── 2차: 화면 스택 · GPIO ─────────────────────────────────────────────

class ModeKeyboard(FakeKeyboard):
    def __init__(self):
        super().__init__()
        self.modes = []

    def on_mode(self, on):
        self.modes.append(on)


def make_gpio_app(tmp_path):
    from soundclock.gpio.backend import FakeBackend
    from soundclock.gpio.hub import GpioHub
    from soundclock.gpio.spec import FanConfig, GpioConfig, PinSpec
    cfg = Config(gpio=GpioConfig(pins=(PinSpec("lamp", 17), PinSpec("fan", 13)), fan=FanConfig(pin="fan")))
    state = State.from_config(cfg)
    hub = GpioHub(cfg, state, backend=FakeBackend(), stats_path=tmp_path / "ps.json", log_dir=tmp_path / "log",
                  pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0)
    parts = dict(display=FakeDisplay(), audio=FakeAudio(), keyboard=ModeKeyboard(), vk=FakeVK(),
                 notifier=FakeNotifier())
    t = [0.0]
    app = App(cfg, state, tmp_path / "state.json", core=load_core("numpy"), fonts=FontBank(FONTS), hub=hub,
              clock=lambda: t[0], **parts)
    real = app.handle_lcd_command

    def at(cmd, now):                   # 시작 전에는 화면 작업이 app.clock()으로 바로 돈다
        t[0] = now
        real(cmd, now)
    app.handle_lcd_command = at
    return app, Fakes(app, **parts)


def test_esc_goes_back_and_exits_mode_only_at_home(tmp_path):
    app, f = make_gpio_app(tmp_path)
    app.handle_lcd_command("toggle", 0.0)
    app.handle_lcd_command("enter", 0.1)
    assert app.screen.top_id == "menu"
    app.handle_lcd_command("back", 1.0)
    assert app.screen.top_id == "home" and app.lcd_mode and f.keyboard.modes == []
    app.handle_lcd_command("back", 2.0)
    assert not app.lcd_mode and f.keyboard.modes == [False] and f.notifier.shown[-1] == LCD_MODE_OFF


def test_gpio_buttons_open_actions_and_gpio_settings(tmp_path):
    app, f = make_gpio_app(tmp_path)
    app.handle_lcd_command("button:enter", 0.0)                 # 조작 모드가 아니어도 버튼은 된다
    assert app.screen.top_id == "menu"
    app.handle_lcd_command("button:home", 1.0)
    assert app.screen.top_id == "home"
    app.handle_lcd_command("open:fan", 2.0)
    assert app.screen.top_id == "fan"
    app.handle_lcd_command("enter", 3.0)                         # 팬 모드 자동 → 켜짐
    assert app.state.fan_mode == "on" and app.hub.gpio.is_on("fan")
    assert load_state(app.state_path, app.cfg).fan_mode == "on"
    app.handle_lcd_command("theme:3", 4.0)
    assert app.state.theme == 3
    app.handle_lcd_command("theme:next", 5.0)
    assert app.state.theme == 4
    app.apply_setting(SettingsChange("pinlog_on", False))
    assert app.hub.log.enabled is False
    app.on_gpio_notice("전등 꺼짐", "30분 넘게 켜져 있어서 껐어요")
    assert f.notifier.shown[-1] == ("전등 꺼짐", "30분 넘게 켜져 있어서 껐어요")
    assert f.screen_toasts[-1] == ("전등 꺼짐", "30분 넘게 켜져 있어서 껐어요")


def test_stop_closes_gpio_and_turns_outputs_off(tmp_path):
    app, f = make_gpio_app(tmp_path)
    app.hub.gpio.set("lamp", "on", "lcd")
    app.stop()
    assert not app.hub.gpio.pins["lamp"].dev and (tmp_path / "ps.json").exists()
