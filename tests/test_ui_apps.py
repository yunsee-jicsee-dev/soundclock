import io
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from soundclock import cli
from soundclock.config import Config, State, UiConfig
from soundclock.ctl import CtlServer, request
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.gpio.spec import FanConfig, GpioConfig, PinSpec, SceneSpec
from soundclock.render.core import load_core
from soundclock.render.screen import ScreenController, SettingsChange
from soundclock.render.text import FontBank
from soundclock.ui.base import ComingSoon, MenuScreen
from soundclock.ui.gpio_apps import PinDetail, ScheduleEdit
from soundclock.ui.registry import Services

FONTS = FontBank(Path(__file__).resolve().parent.parent / "assets" / "fonts")
WALL = datetime(2026, 12, 12, 15, 5, 8)
PINS = (PinSpec("lamp", 17), PinSpec("led", 18, mode="pwm"), PinSpec("door", 27, mode="in"),
        PinSpec("arm", 12, mode="servo"), PinSpec("fan", 13), PinSpec("flow", 22, mode="count"))


class Env:
    def __init__(self, tmp_path, favorites=("home", "freq", "spectrum", "eye", "settings")):
        self.t = [100.0]
        self.w = [WALL.timestamp()]
        self.state = State()
        cfg = Config(gpio=GpioConfig(pins=PINS, fan=FanConfig(pin="fan"),
                                     scenes=(SceneSpec("movie", "영화", (("lamp", "off"), ("led", "20%"))),)))
        self.be = FakeBackend()
        self.hub = GpioHub(cfg, self.state, backend=self.be, stats_path=tmp_path / "s.json",
                           log_dir=tmp_path / "log", clock=lambda: self.t[0], wall=lambda: self.w[0],
                           pinctrl_runner=lambda: ({}, "pinctrl 없음"), read_temp=lambda: 55.0)
        self.s = ScreenController(load_core("numpy"), FONTS, self.state, UiConfig(favorites=favorites),
                                  svc=Services(hub=self.hub))
        self.frame()

    def frame(self, secs=0.5):
        for _ in range(int(secs / 0.05)):
            self.t[0] += 0.05
            fb = self.s.frame(self.t[0], datetime.fromtimestamp(self.w[0]), None, 0.0, False)
        return fb

    def cmd(self, *cmds):
        res = None
        for c in cmds:
            res = self.s.command(c, self.t[0])
            self.frame(0.5)
        return res


def test_enter_opens_menu_and_categories_and_back_returns(tmp_path):
    e = Env(tmp_path)
    e.cmd("enter")
    assert e.s.top_id == "menu" and isinstance(e.s.registry.get("menu"), MenuScreen)
    e.cmd("right", "right", "right", "enter")                   # 아이콘 격자 첫 줄 4번째 = GPIO
    assert e.s.top_id == "cat:gpio"
    e.cmd("enter")                                              # 핀 목록
    assert e.s.top_id == "pins"
    e.cmd("back", "back", "back")
    assert e.s.navigator.at_root and e.s.top_id == "home"


def test_later_stage_app_opens_coming_soon_and_renders(tmp_path):
    e = Env(tmp_path)
    e.cmd("enter", "enter")                                     # 시계 묶음
    e.cmd("enter")                                              # 시계 모양 (2단계에서 생김)
    assert e.s.top_id == "faces" and not isinstance(e.s.navigator.top, ComingSoon)
    e.cmd("back", "back", "right", "enter", "right", "enter")   # 소리 → 튜너 (멀티툴에서 만듦)
    assert e.s.top_id == "tuner" and not isinstance(e.s.registry.get(e.s.navigator.top), ComingSoon)
    e.s.navigator.push(ComingSoon(e.s.core, FONTS, e.s.svc, "nothing"))
    fb = e.frame()
    assert fb.shape == (128, 160) and len(np.unique(fb)) > 2


def test_pins_app_toggles_output_and_opens_detail(tmp_path):
    e = Env(tmp_path)
    e.s.open("pins", e.t[0])
    e.frame()
    e.cmd("enter")
    assert e.hub.gpio.is_on("lamp") and e.hub.gpio.last_change("lamp")[0] == "lcd"
    e.cmd("down", "down", "enter")                              # 입력 핀은 Enter로 상세
    top = e.s.navigator.top
    assert isinstance(top, PinDetail) and top.name == "door"
    e.cmd("left")                                               # 1쪽에서 ← = 뒤로
    assert e.s.top_id == "pins"


def test_pin_detail_pages_and_value_keys(tmp_path):
    e = Env(tmp_path)
    det = PinDetail(e.s.core, FONTS, e.s.svc, "led")
    e.s.navigator.push(det)
    e.frame()
    e.cmd("up", "up")
    assert e.hub.gpio.value("led") == "10%"
    e.cmd("up:rep")
    assert e.hub.gpio.value("led") == "20%"
    e.cmd("zero")
    assert e.hub.gpio.value("led") == "0%"
    for page in range(1, 5):
        e.cmd("right")
        assert det.page == page
        e.frame()
    e.cmd("enter")
    assert det.src_days == 7
    arm = PinDetail(e.s.core, FONTS, e.s.svc, "arm")
    e.s.navigator.push(arm)
    e.cmd("enter", "down", "down")
    assert e.hub.gpio.value("arm") == "-10°"


def test_schedule_editor_creates_edits_and_deletes(tmp_path):
    e = Env(tmp_path)
    e.s.open("schedules", e.t[0])
    e.frame()
    e.cmd("enter")                                              # + 새 예약
    ed = e.s.navigator.top
    assert isinstance(ed, ScheduleEdit) and ed.item.target == "lamp"
    e.cmd("up")                                                 # 7시 → 8시
    res = e.cmd("enter")
    assert isinstance(res.setting, SettingsChange) and res.setting.key == "schedules"
    e.state.schedules = res.setting.value                       # App이 하는 일
    assert e.state.schedules[0]["hh"] == 8 and e.s.top_id == "schedules"
    res = e.cmd("zero")                                         # 켜짐 끄기
    assert res.setting.value[0]["enabled"] is False
    e.state.schedules = res.setting.value
    e.cmd("enter")
    for _ in range(9):
        e.cmd("right")                                          # 대상 칸
    e.cmd("down")
    assert e.s.navigator.top.item.target != "lamp"
    res = e.cmd("zero")                                         # 지우기
    assert res.setting.value == []


def test_scenes_fan_ranking_pinlog_keys(tmp_path):
    e = Env(tmp_path)
    e.hub.gpio.set("lamp", "on", "lcd")
    e.s.open("scenes", e.t[0])
    e.frame()
    e.cmd("enter")
    assert not e.hub.gpio.is_on("lamp") and e.hub.gpio.value("led") == "20%"
    assert e.s.toasts and "영화" in e.s.toasts[-1].title
    e.s.open("fan", e.t[0])
    res = e.cmd("enter")
    assert res.setting == SettingsChange("fan_mode", "on")
    e.s.open("pinlog", e.t[0])
    e.hub.tick()
    e.cmd("enter")
    assert e.s.registry.get("pinlog").filter == "lamp"
    res = e.cmd("zero")
    assert res.setting == SettingsChange("pinlog_on", False)
    for app in ("ranking", "week", "timeline", "dashboard", "pinmap", "pulse"):
        e.s.open(app, e.t[0])
        e.cmd("enter", "down", "right")
        assert len(np.unique(e.frame())) > 2


def test_favorite_app_at_root_shows_dots_and_digits_jump(tmp_path):
    e = Env(tmp_path, favorites=("home", "pins", "dashboard"))
    e.cmd("right")
    assert e.s.top_id == "pins" and e.s.navigator.at_root
    e.cmd("page2")
    assert e.s.top_id == "dashboard"
    e.cmd("enter")                                              # 대시보드는 Enter를 쓴다
    assert e.s.top_id in ("dashboard", "pindetail")
    e.cmd("page0")
    assert e.s.top_id == "home"


def test_menu_idle_returns_home(tmp_path):
    e = Env(tmp_path)
    e.cmd("enter")
    e.frame(31.0)
    assert e.s.navigator.at_root and e.s.top_id == "home"


def test_broken_app_shows_error_instead_of_crashing(tmp_path):
    e = Env(tmp_path)
    e.s.open("pins", e.t[0])
    scr = e.s.registry.get("pins")
    scr.render = lambda fb, v: 1 / 0
    scr.key = lambda c, v: 1 / 0
    e.frame()
    e.cmd("enter")
    assert len(np.unique(e.frame())) >= 2


def test_ctl_socket_and_cli_round_trip(tmp_path):
    e = Env(tmp_path)

    class FakeApp:
        hub = e.hub
        screen = e.s
        state = e.state
        lcd_mode = False
        cmds = []

        def clock(self):
            return e.t[0]

        def handle_lcd_command(self, c, now):
            self.cmds.append(c)

        def on_gpio_notice(self, t, b):
            self.cmds.append(("notice", t, b))

    app = FakeApp()
    path = tmp_path / "s.sock"
    srv = CtlServer(path, cli.ctl_handler(app))
    srv.start()
    try:
        assert request(path, {"cmd": "ping"}) == {"ok": True}
        out = io.StringIO()
        assert cli.main(["gpio", "lamp", "on"], out, path) == 0 and e.hub.gpio.is_on("lamp")
        assert e.hub.gpio.last_change("lamp")[0] == "terminal"
        out = io.StringIO()
        assert cli.main(["gpio"], out, path) == 0
        text = out.getvalue()
        assert "lamp" in text and "켜짐" in text and "터미널" in text
        assert cli.main(["gpio", "door", "on"], io.StringIO(), path) == 2
        assert cli.main(["do", "scene:movie"], io.StringIO(), path) == 0 and not e.hub.gpio.is_on("lamp")
        assert cli.main(["do", "open:pins"], io.StringIO(), path) == 0 and app.cmds[-1] == "open:pins"
        out = io.StringIO()
        assert cli.main(["do", "run:rm -rf /"], out, path) == 2 and "받지 않아요" in out.getvalue()
        e.hub.tick()
        out = io.StringIO()
        assert cli.main(["gpio", "stats", "--csv"], out, path) == 0
        assert out.getvalue().splitlines()[0].startswith("pin,today_changes")
        out = io.StringIO()
        assert cli.main(["gpio", "stats", "lamp", "--days", "3"], out, path) == 0
        assert len(out.getvalue().splitlines()) == 4
        out = io.StringIO()
        assert cli.main(["gpio", "log", "lamp", "-n", "5"], out, path) == 0 and "터미널" in out.getvalue()
        out = io.StringIO()
        assert cli.main(["status"], out, path) == 0 and "화면" in out.getvalue()
    finally:
        srv.stop()
    assert not path.exists()
    out = io.StringIO()
    assert cli.main(["status"], out, path) == 1 and "실행 중이 아니에요" in out.getvalue()


def test_socket_is_private_and_bad_json_gets_error(tmp_path):
    import socket
    path = tmp_path / "x.sock"
    srv = CtlServer(path, lambda m: {"ok": True, "echo": m})
    srv.start()
    try:
        assert (path.stat().st_mode & 0o777) == 0o600
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(str(path))
            s.sendall(b"not json\n")
            assert b"\"ok\": false" in s.recv(4096)
        with pytest.raises(OSError):
            CtlServer(path, lambda m: {}).start()                # 살아 있는 서버는 지우지 않는다
    finally:
        srv.stop()


@pytest.mark.parametrize("lang", ["ko", "zh"])
def test_gallery_renders_all_screens(tmp_path, caplog, lang):
    """모든 화면(4단계 제로·연결 묶음 포함)이 오류 없이 그려진다. 화면 오류는 기록만 되므로 기록을 본다."""
    import logging
    from soundclock.gallery import render_gallery
    caplog.set_level(logging.ERROR, logger="soundclock")
    paths = render_gallery(tmp_path / "g", load_core("numpy"), FONTS, lang)
    assert len(paths) > 100 and (tmp_path / "g" / "sheet.png").exists()
    names = {p.name.split("_", 1)[1] for p in paths if "_" in p.name}
    assert {"app_zconnect.png", "zpair_code.png", "app_wifi.png", "usbdev_storage.png"} <= names
    assert {"app_zpkg.png", "zjob_apt.png", "app_sysupdate.png", "bindedit_revert.png", "app_mqtt.png",
            "mqtt_state.png", "mqtt_help.png", "mqtt_find.png", "mqtt_zero_job.png"} <= names
    assert {"cat_zero_fleet.png", "zcount.png", "zdev_2.png", "zstatus_2.png", "zperf_cpu.png", "zperf_cores.png",
            "zperf_mem.png", "zperf_net.png", "zperf_zero2.png", "zpick_send.png"} <= names      # 제로 두 대 (3.3)
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, errors
