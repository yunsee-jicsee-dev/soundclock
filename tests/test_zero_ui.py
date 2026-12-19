"""4단계 화면: LCD 키만으로 제로 짝 맺기·제로 핀·Wi-Fi·USB·확인 창 (가짜 제로·네트워크)."""
import logging

import pytest

from soundclock.app import App
from soundclock.config import Config, State, load_state
from soundclock.demo import ZERO_ID, DemoZero, demo_net
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.render.core import load_core
from soundclock.render.text import FontBank
from soundclock.ui.base import Outcome, Screen
from soundclock.ui.gpio_apps import _setting
from soundclock.ui.widgets import CodeEntry, JobHolder, TextEntry, wrap
from soundclock.zero.store import PairStore

from test_app import FONTS, FakeAudio, FakeDisplay, FakeKeyboard, FakeNotifier, FakeVK


@pytest.fixture(autouse=True)
def no_screen_errors(caplog):
    """화면 키·tick·그리기 오류는 앱이 삼키고 기록만 한다 → 시험에서는 기록이 없어야 한다."""
    caplog.set_level(logging.ERROR, logger="soundclock")
    yield
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert not errors, errors


class ZRig:
    """App + 가짜 GPIO + 가짜 제로 + 가짜 네트워크."""

    def __init__(self, tmp_path, *, paired=True, online=True, state=None, cfg=None, mqtt=None, zeros=None):
        cfg = cfg or Config()
        self.t = 0.0
        self.state = state or State.from_config(cfg)
        if zeros is not None:                                       # 제로 여러 대 (ZeroFleet, 3.3)
            self.zeros = zeros(self) if callable(zeros) else zeros
            self.state.zero_count = self.zeros.count
            self.zero = self.zeros.link(1)
        else:
            self.zero = DemoZero(PairStore(tmp_path / "zero.json"), online=online, paired=paired,
                                 clock=lambda: self.t)
            self.zeros = None
        link = self.zeros if self.zeros is not None else self.zero
        self.net = demo_net(clock=lambda: self.t)
        self.backend = FakeBackend()
        self.hub = GpioHub(cfg, self.state, backend=self.backend, stats_path=tmp_path / "ps.json",
                           log_dir=tmp_path / "log", pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0,
                           zero=link)
        self.mqtt = mqtt(self) if mqtt is not None else None       # (rig) → HassBridge
        self.app = App(cfg, self.state, tmp_path / "state.json", display=FakeDisplay(), audio=FakeAudio(),
                       keyboard=FakeKeyboard(), vk=FakeVK(), notifier=FakeNotifier(), core=load_core("numpy"),
                       fonts=FontBank(FONTS), hub=self.hub, clock=lambda: self.t, zero=link, net=self.net,
                       mqtt=self.mqtt)
        self.path = tmp_path / "state.json"
        self.toasts: list = []
        orig = self.app.screen.toast

        def rec(title, body, now):
            self.toasts.append((title, body))
            orig(title, body, now)
        self.app.screen.toast = rec

    def press(self, *cmds):
        for c in cmds:
            self.t += 1.0
            self.app.handle_lcd_command(c, self.t)

    def type(self, text: str):
        self.press(*(f"char:{ch}" for ch in text))

    @property
    def top(self):
        return self.app.screen.top_id

    def screen(self):
        return self.app.screen.registry.get(self.app.screen.navigator.top)

    def render(self):
        self.t += 0.05
        self.app.render_step(self.t)

    def settle(self, rounds: int = 6):
        """맨 위 화면의 백그라운드 일이 끝나고 결과(알림·이동)가 들어올 때까지."""
        for _ in range(rounds):
            self.render()
            holders = [h for h in vars(self.screen()).values() if isinstance(h, JobHolder) and h.job is not None]
            if not holders:
                break
            for h in holders:
                assert h.job.wait(5.0)
        self.render()

    def bodies(self) -> str:
        return " | ".join(b for _, b in self.toasts)

    def go_row(self, key: str):
        """목록 화면에서 키가 key인 줄로 옮긴다 (ListScreen.items)."""
        scr = self.screen()
        keys = [k for k, _ in scr.items(self.app.screen._ctx_view(self.t))]
        assert key in keys, keys
        while scr.list.sel > keys.index(key):
            self.press("up")
        while scr.list.sel < keys.index(key):
            self.press("down")


# ── 제로 짝 맺기 ──────────────────────────────────────────────────────

def test_pair_zero_with_six_digits_from_lcd(tmp_path):
    r = ZRig(tmp_path, paired=False, online=False)
    r.press("open:zconnect")
    r.render()
    assert r.top == "zconnect"
    r.go_row("find")
    r.press("enter")
    assert r.top == "zfind"
    r.settle()                                              # 찾기는 화면이 열리면 바로 시작한다
    assert [f.id for f in r.screen().found] == [ZERO_ID]
    r.press("enter")                                        # 찾은 제로 → 코드 칸
    assert r.top == "codeentry"
    r.type("111111")
    r.press("enter")
    r.settle()
    assert "코드가 달라요" in r.bodies()
    assert r.top == "codeentry" and r.screen().code == ""    # 틀리면 칸을 비운다
    assert not r.zero.paired
    r.type("123")
    r.press("page3", "page4")                               # 숫자 키 4·5 (조작 모드의 숫자 키)
    r.type("6")
    assert r.screen().code == "123456"
    r.press("enter")
    r.settle()
    assert r.zero.paired and r.zero.store.id == ZERO_ID
    assert r.top == "zconnect"                               # 코드 칸과 찾기 화면이 닫힌다
    assert "짝을 맺었어요" in r.bodies()


def test_code_entry_keys_without_keyboard(tmp_path):
    """GPIO 버튼만 있어도: ↑↓로 숫자, ←→로 칸, 0 키, Del."""
    r = ZRig(tmp_path)
    got = []
    scr = CodeEntry(r.app.core, r.app.fonts, r.app.svc, "코드", lambda code, v: got.append(code), n=3)
    r.app.screen.navigator.push(scr)
    r.press("up", "up", "right")                            # 1
    r.press("zero")                                         # 0
    r.press("down")                                         # 9
    assert scr.code == "109"
    r.press("del")
    assert scr.code == "10"
    r.press("enter")
    assert "다 넣어" in r.bodies() and not got
    r.press("page6", "enter")                               # 숫자 키 7
    assert got == ["107"]
    r.press("left", "left", "left", "left")                 # 첫 칸에서 ← = 닫기
    assert r.app.screen.navigator.top is not scr


# ── 제로 핀 ───────────────────────────────────────────────────────────

def test_new_zero_pin_from_lcd_goes_to_zero(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zpins")
    r.render()
    r.press("enter")                                        # 핀이 없으면 첫 줄이 "+ 새 제로 핀"
    assert r.top == "pinedit"
    ed = r.screen()
    assert ed.values["dev"] == "zero"
    assert ed.values["pin"] == 17                           # I2C(2·3)는 센서 몫이라 뒤로
    r.press("enter")                                        # 저장
    r.render()
    assert r.top == "zpins"
    assert [d["name"] for d in r.state.zero_pins] == ["lamp"] and r.state.zero_pins[0]["pin"] == 17
    assert r.state.gpio_pins == []
    assert r.hub.gpio.is_remote("zero.lamp")
    assert load_state(r.path, Config()).zero_pins[0]["name"] == "lamp"
    r.zero.sent.clear()
    r.press("enter")                                        # 목록에서 켜기 → 제로로 보낸다
    assert {"op": "set", "pin": "lamp", "level": 1.0} in r.zero.sent
    r.zero.set_online(False)
    r.press("enter")                                        # 끊긴 동안: 기억했다가 붙으면 맞춘다
    assert "제로가 끊겨 있어요" in r.bodies()


def test_pi4_pin_editor_can_switch_to_zero(tmp_path):
    """짝 맺은 제로가 있으면 Pi 4 "핀"의 새 핀 칸에 기기 칸이 생기고, 같은 번호를 제로에 쓸 수 있다."""
    st = State.from_config(Config())
    st.gpio_pins = [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out"}]
    r = ZRig(tmp_path, state=st)
    r.press("open:pins")
    r.render()
    r.press("down", "enter")                                # + 새 핀
    assert r.top == "pinedit"
    ed = r.screen()
    assert ed.values["dev"] == "pi" and ed.values["pin"] != 17
    r.press("right")                                        # 기기: Pi 4 → 제로
    assert ed.values["dev"] == "zero" and ed.values["pin"] == 17    # 제로에서는 17이 비어 있다
    r.press("enter")
    assert [d["pin"] for d in r.state.zero_pins] == [17]
    assert [d["name"] for d in r.state.gpio_pins] == ["lamp"]


def test_delete_zero_pin_with_del_key(tmp_path):
    st = State.from_config(Config())
    st.zero_pins = [{"name": "porch", "kind": "lamp", "pin": 6, "mode": "out", "label": "현관등"}]
    r = ZRig(tmp_path, state=st)
    r.press("open:zpins")
    r.render()
    assert "zero.porch" in r.hub.gpio.names
    r.press("del")                                          # 목록의 Del = 바로 지우기 (2단계 핀 목록과 같다)
    assert r.top == "zpins"
    assert r.state.zero_pins == [] and "zero.porch" not in r.hub.gpio.names
    assert "핀 지움" in [t for t, _ in r.toasts]


# ── 확인 창 · 전원 · 짝 풀기 ─────────────────────────────────────────

def test_power_asks_first_and_back_cancels(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zpower")
    r.render()
    r.go_row("reboot")
    r.press("enter")
    assert r.top == "confirm"
    r.press("left")                                         # 아니요
    assert r.top == "zpower"
    assert not [q for q in r.zero.requests if q[0] == "power"]
    r.press("enter", "enter")                               # 다시 → 예
    r.settle()
    assert r.top == "zpower"
    assert ("power", {"what": "reboot"}) in r.zero.requests
    assert "다시 켜요" in r.bodies()


def test_unpair_from_lcd(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zconnect")
    r.render()
    r.go_row("unpair")
    r.press("enter", "enter")
    r.settle()
    assert not r.zero.paired
    assert ("unpair", {}) in r.zero.requests
    assert "짝을 풀었어요" in r.bodies()


def test_zero_screens_explain_when_offline(tmp_path):
    r = ZRig(tmp_path, online=False)
    for app_id in ("zstatus", "zsensors", "znet", "zpinmap", "zpower"):
        r.press("open:" + app_id)
        r.render()
        assert r.top == app_id
        r.press("back")
    r.press("open:zpower")
    r.render()
    r.press("enter")                                        # 끊겨 있으면 확인 창 대신 까닭
    assert r.top == "zpower" and "케이블" in r.bodies()


def test_zero_settings_toggle_reach_the_link(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zconnect")
    r.render()
    r.go_row("off")
    r.press("enter")
    assert r.state.zero_off_mode == "off" and r.zero.off_mode == "off"
    r.go_row("on")
    r.press("enter")
    assert r.state.zero_on is False and r.zero.enabled is False
    assert load_state(r.path, Config()).zero_on is False


# ── 제로 Wi-Fi · 센서 ────────────────────────────────────────────────

def test_zero_wifi_password_typed_on_lcd(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:znet")
    r.settle()
    r.go_row("wifi")
    r.press("enter")
    assert r.top == "zwifi"
    r.settle()
    r.go_row("ap:Office-5G")
    r.press("enter")
    assert r.top == "textentry"
    r.type("abc")
    r.press("enter")
    assert "8자 이상" in r.bodies() and r.top == "textentry"
    r.type("defgh1")
    r.press("bksp")                                         # 앞 글자 지우기
    r.type("2")
    r.press("left", "left", "del")                          # 커서 글자 지우기 (h)
    assert r.screen().value == "abcdefg2"
    r.press("enter")
    r.settle()
    assert r.top == "zwifi"
    assert ("wifi_connect", {"ssid": "Office-5G", "password": "abcdefg2"}) in r.zero.requests
    assert "2분 안에" in r.bodies()


def test_zero_sensors_list_i2c_and_onewire(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zsensors")
    r.settle()
    rows = [row for _, row in r.screen().items(r.app.screen._ctx_view(r.t))]
    labels = {row.label: row.right for row in rows}
    assert labels["0x3C"] == "OLED" and labels["0x76"] == "BME280" and labels["0x68"] == "커널 사용"
    assert labels["28-0316a2794bff"] == "21.4°C"


# ── 연결 묶음 ─────────────────────────────────────────────────────────

def test_wifi_connect_with_password_and_forget(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:wifi")
    r.settle()
    assert [a.ssid for a in r.screen().aps] == ["HomeWiFi", "Office-5G", "Cafe Free"]
    r.go_row("ap:Office-5G")
    r.press("enter")
    assert r.top == "textentry"
    r.type("pass word9")
    r.press("enter")
    r.settle()
    assert ["nmcli", "--wait", "30", "device", "wifi", "connect", "Office-5G", "password", "pass word9"] in r.net.calls
    r.go_row("ap:Office-5G")
    r.press("del")                                          # 저장 안 한 Wi-Fi는 잊을 게 없다
    assert "저장한 Wi-Fi만" in r.bodies()
    r.go_row("ap:HomeWiFi")
    r.press("del")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    assert ["nmcli", "connection", "delete", "id", "HomeWiFi"] in r.net.calls


def test_wifi_off_warns_when_internet_or_zero_use_it(tmp_path):
    r = ZRig(tmp_path)
    r.net.routes.insert(0, {"dev": "wlan0", "gateway": "192.168.0.1", "metric": 10})
    r.press("open:wifi")
    r.settle()
    r.go_row("radio")
    r.press("enter")
    assert r.top == "confirm"
    assert "끊겨요" in r.screen().body
    r.press("left")
    assert ["nmcli", "radio", "wifi", "off"] not in r.net.calls


def test_usb_storage_eject_from_lcd(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:usb")
    r.render()
    r.go_row("d:1-1.3")
    r.press("enter")
    assert r.top == "usbdev"
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    assert ["udisksctl", "unmount", "-b", "/dev/sda1"] in r.net.calls
    assert ["udisksctl", "power-off", "-b", "/dev/sda"] in r.net.calls
    assert "꺼냈어요" in r.bodies()


def test_usb_zero_is_marked_and_lan_disconnect_warns(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:usb")
    r.render()
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["d:1-1.4"].right == "제로" and rows["d:1-1.4"].icon == "zero"
    r.press("back", "open:network")
    r.render()
    r.go_row("if:usb0")
    r.press("enter")
    assert r.top == "lanif"
    r.settle()
    r.press("enter")                                        # 끊기 → 제로가 쓰는 길이라 경고
    assert r.top == "confirm" and "제로" in r.screen().body
    r.press("left")
    assert not [c for c in r.net.calls if c[:3] == ["nmcli", "device", "disconnect"]]


def test_share_internet_to_zero_over_usb(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:zconnect")
    r.render()
    r.go_row("share")
    r.press("enter", "enter")
    r.settle()
    add = next(c for c in r.net.calls if c[:4] == ["nmcli", "connection", "add", "type"])
    assert "usb0" in add and "shared" in add
    assert r.zero.kicks >= 1                                 # 주소가 바뀌니 바로 다시 찾는다


def test_net_notify_toggle_is_saved(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:network")
    r.render()
    r.go_row("notify")
    r.press("enter")
    assert r.state.net_notify is False
    assert load_state(r.path, Config()).net_notify is False


def test_hijack_row_fixes_route_after_confirm(tmp_path):
    r = ZRig(tmp_path)
    r.net.hijack = {"dev": "usb0", "via": "10.12.194.1", "other": "eth0", "zero": True}
    r.press("open:network")
    r.render()
    r.go_row("hijack")
    r.press("enter")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    assert any("ipv4.never-default" in c for c in r.net.calls)


def test_bluetooth_connect_device(tmp_path):
    r = ZRig(tmp_path)
    r.press("open:bluetooth")
    r.render()
    r.go_row("d:AA:BB:CC:DD:EE:02")
    r.press("enter")
    r.settle()
    assert any(c[:1] == ["bluetoothctl"] and "connect" in c for c in r.net.calls)


# ── 공통 조각 ─────────────────────────────────────────────────────────

def test_tick_outcome_setting_is_applied(tmp_path):
    """화면의 tick이 낸 설정 변경(pending)도 앱이 저장한다."""
    r = ZRig(tmp_path)

    class Flip(Screen):
        app_id = "zhelp"

        def tick(self, dt, v):
            if v.state.net_notify:
                self.pending = Outcome(setting=_setting("net_notify", False))

    r.app.screen.navigator.push(Flip(r.app.core, r.app.fonts, r.app.svc))
    r.render()
    r.render()
    assert r.state.net_notify is False
    assert load_state(r.path, Config()).net_notify is False


def test_text_entry_with_arrow_keys_only(tmp_path):
    r = ZRig(tmp_path)
    got = []
    scr = TextEntry(r.app.core, r.app.fonts, r.app.svc, "이름", lambda t, v: got.append(t), max_len=4)
    r.app.screen.navigator.push(scr)
    r.press("down")                                         # 끝에서 ↓ = 새 글자 a
    r.press("down")                                         # a → b
    r.press("right", "up")                                  # 새 글자 ~ (거꾸로)
    r.press("up")                                           # ~ → `
    assert scr.value == "b`" and scr.cur == 1                # 커서는 고르던 글자 위
    r.press("right")
    r.type("xyz")                                           # 4자까지만
    assert scr.value == "b`xy"
    r.press("enter")
    assert got == ["b`xy"]


def test_secret_entry_hides_old_characters(tmp_path):
    r = ZRig(tmp_path)
    scr = TextEntry(r.app.core, r.app.fonts, r.app.svc, "Wi-Fi", lambda t, v: None, secret=True)
    r.app.screen.navigator.push(scr)
    r.type("abcd")
    shown = scr._shown(r.t + 5.0)
    assert shown == ["*", "*", "*", "*"]
    r.press("left")
    assert scr._shown(r.t + 5.0) == ["*", "*", "*", "d"]        # 커서 글자만


def test_wrap_breaks_chinese_between_characters():
    class M:
        def measure(self, s, small=True):
            return len(s) * 10
    lines = wrap(M(), "关闭 Zero。引脚全部关闭，再开机需拔插电源。", 100)
    assert all(len(line) * 10 <= 100 for line in lines)
    assert not any(line.startswith(("。", "，")) for line in lines)
    assert "".join(lines).replace(" ", "") == "关闭Zero。引脚全部关闭，再开机需拔插电源。"
    assert wrap(M(), "한국어 낱말은 빈칸에서 나눠요", 70) == ["한국어 낱말은", "빈칸에서", "나눠요"]


def test_list_rows_never_overlap(tmp_path):
    from soundclock.render.pages import _faces
    from soundclock.ui.base import fit_row
    fonts = FontBank(FONTS)
    ui, small = _faces("ko")
    label, right = fit_row(fonts, "Logitech USB Receiver", "키보드", 120, ui, small)
    assert label.endswith("…") and right == "키보드"
    assert fonts.width(label, *ui) + fonts.width(right, *small) + 5 <= 120
    label, right = fit_row(fonts, "usb0", "제로 · 10.12.194.5 · 아주 긴 설명", 110, ui, small)
    assert label == "usb0" and right.endswith("…")
    assert fit_row(fonts, "짧음", "값", 120, ui, small) == ("짧음", "값")


def test_low_voltage_on_zero_is_announced_once(tmp_path):
    """제로가 status로 전압 부족을 알리면 한 번만 알림 (10분 안에는 다시 알리지 않는다)."""
    from soundclock.zero.link import LOW_VOLT_REPEAT_S, ZeroLink
    t = [100.0]
    toasts = []
    link = ZeroLink(PairStore(tmp_path / "z.json"), clock=lambda: t[0], on_toast=lambda a, b: toasts.append((a, b)),
                    run=lambda argv, timeout=10.0: (127, "", ""), ifaces=lambda: [])
    for bits in (0x0, 0x50005, 0x50005, 0x50000, 0x50005):
        link._dispatch({"op": "status", "throttled": bits})
        t[0] += 2.0
    assert [a for a, _ in toasts] == ["제로 전원"]                 # 다시 떨어져도 10분 안이라 조용히
    t[0] += LOW_VOLT_REPEAT_S
    link._dispatch({"op": "status", "throttled": 0x0})
    link._dispatch({"op": "status", "throttled": 0x1})
    assert len(toasts) == 2
    link.stop()


def test_terminal_status_and_zero_commands(tmp_path):
    """SSH로 점검: status에 제로·인터넷 한 줄, zero에 자세히."""
    import io
    from soundclock import cli
    from soundclock.ctl import CtlServer
    r = ZRig(tmp_path)
    path = tmp_path / "s.sock"
    srv = CtlServer(path, cli.ctl_handler(r.app))
    srv.start()
    try:
        out = io.StringIO()
        assert cli.main(["status"], out, path) == 0
        text = out.getvalue()
        assert "제로: USB 연결됨 · 3ms" in text and "인터넷: 연결됨 (eth0)" in text
        out = io.StringIO()
        assert cli.main(["zero"], out, path) == 0
        text = out.getvalue()
        assert "zero2w" in text and "usb 10.12.194.1" in text and "전에 전압 부족" in text
        r.zero.set_online(False)
        out = io.StringIO()
        assert cli.main(["zero"], out, path) == 0
        assert "닿지 않아요" in out.getvalue() and "데이터 케이블" in out.getvalue()
    finally:
        srv.stop()
