"""제로 에이전트(zero/soundclock_zero.py)와 Pi 4 쪽 연결(soundclock.zero)을 이 컴퓨터 안에서 붙여 본다."""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import stat
import threading
import time
from pathlib import Path

import pytest

from soundclock.config import Config, State
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.gpio.pinctrl import parse_pinctrl
from soundclock.zero import PairStore, ZeroLink
from soundclock.zero import proto
from soundclock.zero.discover import Found, Route, probe

ROOT = Path(__file__).resolve().parents[1]


def load_agent():
    spec = importlib.util.spec_from_file_location("soundclock_zero", ROOT / "zero" / "soundclock_zero.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


A = load_agent()


class FakeRun:
    """에이전트·Pi 4가 부르는 명령 흉내 (nmcli·ip·pinctrl …)."""

    def __init__(self):
        self.calls = []
        self.active = "home"
        self.saved = {"home"}
        self.fail_connect = False

    def __call__(self, argv, timeout=10.0):
        self.calls.append(list(argv))
        a = [x for x in argv if x not in ("sudo", "-n")]
        if a[:1] == ["ip"]:
            return 1, "", "no ip"
        if a[:2] == ["pinctrl", "get"]:
            return 0, " 2: ip    pu | hi // GPIO2 = input\n17: op dh pd | lo // GPIO17 = output\n", ""
        if a[:1] == ["nmcli"]:
            if "connection" in a and "show" in a and "--active" in a:
                return 0, f"{self.active}:802-11-wireless:wlan0\n", ""
            if "connection" in a and "show" in a:
                return 0, "".join(f"{n}\n" for n in sorted(self.saved)), ""
            if "wifi" in a and "connect" in a:
                if self.fail_connect:
                    return 4, "", "Error: Secrets were required, but not provided."
                ssid = a[a.index("connect") + 1]
                self.saved.add(ssid)
                self.active = ssid
                return 0, f"Device 'wlan0' successfully activated with '{ssid}'.", ""
            if "connection" in a and "up" in a:
                self.active = a[-1]
                return 0, "", ""
            if "connection" in a and "delete" in a:
                self.saved.discard(a[-1])
                return 0, "", ""
            if "wifi" in a and "list" in a:
                return 0, "*:home:80:WPA2:6\n :cafe\\:5G:55:WPA2:36\n :home:40:WPA2:1\n", ""
            return 0, "", ""
        if a[:1] == ["true"]:
            return 0, "", ""
        return 127, "", "없음"


class Box:
    """에이전트를 스레드로 돌리고, 시험이 끝나면 멈춘다."""

    def __init__(self, tmp_path, *, gpio=None, run=None, clock=None):
        self.store = A.Store(tmp_path / "agent")
        self.gpio = gpio or A.FakeGpio()
        self.run = run or FakeRun()
        kw = {"clock": clock} if clock else {}
        self.agent = A.Agent(self.store, self.gpio, port=0, disco_port=0, bind="127.0.0.1", run=self.run,
                             sysinfo=A.SysInfo(root=str(tmp_path / "noroot"), run=self.run), **kw)
        self.agent.open_sockets()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while not self.stop.is_set():
            with self.lock:
                self.agent.step(0.02)

    def close(self):
        self.stop.set()
        self.thread.join(2)
        self.agent.pins.close()
        self.agent.close_sockets()


@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    yield b
    b.close()


def found_for(box) -> Found:
    return Found(box.store.id, "zero", "Pi Zero 2 W", box.store.paired, box.agent.port, "1.0",
                 [Route("127.0.0.1", 0, "lo", "local")])


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def make_link(tmp_path, box, **kw):
    store = PairStore(tmp_path / "pi4" / "zero.json")
    link = ZeroLink(store, name="pi4", port=box.agent.port, disco_port=box.agent.disco_port,
                    run=FakeRun(), ifaces=lambda: [], extra_targets=("127.0.0.1",), **kw)
    return link


def raw(box):
    s = socket.create_connection(("127.0.0.1", box.agent.port), timeout=3)
    s.settimeout(3)
    r = proto.LineReader()
    return s, r


def recv(s, r):
    while True:
        msgs = r.feed(b"")
        if msgs:
            return msgs[0]
        data = s.recv(65536)
        assert data, "연결이 닫혔어요"
        msgs = r.feed(data)
        if msgs:
            r.buf = b"".join(proto.encode(x) for x in msgs[1:]) + r.buf
            return msgs[0]


# ── 에이전트 혼자 ─────────────────────────────────────────────

def test_agent_store_is_private_and_stable(tmp_path):
    st = A.Store(tmp_path / "a")
    mode = stat.S_IMODE(os.stat(st.path).st_mode)
    assert mode == 0o600
    assert len(st.id) == 16 and len(st.code) == 6 and st.code.isdigit()
    again = A.Store(tmp_path / "a")
    assert (again.id, again.code) == (st.id, st.code)
    assert not again.paired


def test_hmac_matches_both_sides():
    tok, zn, pn = "ab" * 32, "01" * 16, "02" * 16
    assert A.auth_mac(tok, zn, pn) == proto.auth_mac(tok, zn, pn)
    assert A.welcome_mac(tok, zn, pn) == proto.welcome_mac(tok, zn, pn)
    assert A.auth_mac(tok, zn, pn) != A.welcome_mac(tok, zn, pn)


def test_check_spec_rules():
    used = {}
    s, why = A.check_spec({"name": "lamp", "pin": 17, "mode": "out", "level": 1}, used, A.LOCKED)
    assert why is None and s["level"] == 1.0 and used == {17: "lamp"}
    assert "2~27" in A.check_spec({"name": "x", "pin": 0, "mode": "out"}, used, A.LOCKED)[1]
    assert "잠겨" in A.check_spec({"name": "x", "pin": 5, "mode": "out"}, used, {5: "테스트"})[1]
    assert "이미" in A.check_spec({"name": "y", "pin": 17, "mode": "in"}, used, A.LOCKED)[1]
    assert A.check_spec({"name": "Bad", "pin": 5, "mode": "out"}, used, A.LOCKED)[0] is None
    assert A.check_spec({"name": "z", "pin": 5, "mode": "laser"}, used, A.LOCKED)[0] is None
    assert A.check_spec({"name": "z", "pin": 28, "mode": "out"}, used, A.LOCKED)[0] is None


def test_unauthenticated_cannot_control(box):
    s, r = raw(box)
    hello = recv(s, r)
    assert hello["op"] == "hello" and hello["paired"] is False and len(hello["nonce"]) == 32
    s.sendall(proto.encode({"op": "setup", "pins": [{"name": "lamp", "pin": 17, "mode": "out", "level": 1}]}))
    assert recv(s, r) == {"op": "denied", "why": "auth"}
    assert box.gpio.devs == {}
    s.close()


def test_wrong_code_counts_down_then_locks(box):
    for left in (4, 3, 2, 1):
        s, r = raw(box)
        recv(s, r)
        s.sendall(proto.encode({"op": "pair", "code": "000000" if box.store.code != "000000" else "111111",
                                "token": "ab" * 32, "nonce": "01" * 16}))
        m = recv(s, r)
        assert m == {"op": "denied", "why": "code", "left": left}
        s.close()
    s, r = raw(box)
    recv(s, r)
    s.sendall(proto.encode({"op": "pair", "code": "999999" if box.store.code != "999999" else "888888",
                            "token": "ab" * 32, "nonce": "01" * 16}))
    assert recv(s, r)["left"] == 0
    s.close()
    s, r = raw(box)                         # 맞는 코드도 잠긴 동안은 안 된다
    recv(s, r)
    s.sendall(proto.encode({"op": "pair", "code": box.store.code, "token": "ab" * 32, "nonce": "01" * 16}))
    m = recv(s, r)
    assert m["op"] == "denied" and m["why"] == "wait" and 50 <= m["secs"] <= 61
    assert not box.store.paired
    s.close()


def test_discovery_answers_probe(box):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(2)
    s.sendto(json.dumps({"op": "probe", "app": "soundclock", "v": 1}).encode(), ("127.0.0.1", box.agent.disco_port))
    data, _ = s.recvfrom(2048)
    m = json.loads(data)
    assert m["op"] == "here" and m["id"] == box.store.id and m["port"] == box.agent.port
    s.sendto(b"junk", ("127.0.0.1", box.agent.disco_port))          # 이상한 것은 무시
    s.sendto(json.dumps({"op": "probe", "app": "other"}).encode(), ("127.0.0.1", box.agent.disco_port))
    with pytest.raises(socket.timeout):
        s.settimeout(0.3)
        s.recvfrom(2048)
    s.close()
    found = probe(timeout=0.6, port=box.agent.disco_port, ifaces=[], targets=["127.0.0.1"], broadcast=False)
    assert [f.id for f in found] == [box.store.id]
    assert found[0].best.path == "local"


# ── Pi 4 ↔ 제로 ──────────────────────────────────────────────

def test_pair_with_code_then_connect(tmp_path, box):
    link = make_link(tmp_path, box)
    ok, msg = link.pair(found_for(box), "12345")
    assert not ok and "6자리" in msg
    wrong = "000000" if box.store.code != "000000" else "111111"
    ok, msg = link.pair(found_for(box), wrong)
    assert not ok and "남은 기회 4번" in msg
    ok, msg = link.pair(found_for(box), box.store.code)
    assert ok, msg
    assert link.store.paired and box.store.paired
    assert link.store.token == box.store.token
    assert stat.S_IMODE(os.stat(link.store.path).st_mode) == 0o600
    states = []
    link.on_state = lambda online, path: states.append((online, path))
    link.start()
    try:
        assert wait_for(lambda: link.online)
        assert states[0] == (True, "local")
        assert link.state_text() == "이 Pi 연결됨"
        assert wait_for(lambda: link.status.get("op") == "status", 4)
    finally:
        link.stop()
    assert states[-1] == (False, "")


def test_re_pair_replaces_old_token(tmp_path, box):
    first = make_link(tmp_path / "one", box)
    assert first.pair(found_for(box), box.store.code)[0]
    second = make_link(tmp_path / "two", box)
    assert second.pair(found_for(box), box.store.code)[0]
    assert box.store.token == second.store.token != first.store.token
    first.start()
    try:
        assert wait_for(lambda: first.denied, 4)            # 예전 열쇠는 거절
        assert "짝" in first.problem
        assert not first.online
    finally:
        first.stop()


def zero_hub(tmp_path, link, pins):
    st = State()
    st.zero_pins = pins
    return GpioHub(Config(), st, backend=FakeBackend(), stats_path=tmp_path / "s.json", log_dir=tmp_path / "log",
                   zero=link)


def test_zero_pins_follow_through_gpio_manager(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    hub = zero_hub(tmp_path, link, [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out"},
                                    {"name": "door", "kind": "door", "pin": 27, "mode": "in"},
                                    {"name": "flow", "kind": "flow", "pin": 22, "mode": "count"}])
    assert hub.gpio.names == ["zero.lamp", "zero.door", "zero.flow"]
    assert hub.gpio.is_remote("zero.lamp")
    assert not hub.gpio.remote_online("zero.lamp")
    # 끊긴 동안 켜면 원하는 값으로 기억 → 붙으면 맞춘다
    assert hub.gpio.set("zero.lamp", "on", "lcd") is None
    link.start()
    try:
        assert wait_for(lambda: 17 in box.gpio.devs and box.gpio.devs[17].level == 1.0)
        assert hub.gpio.remote_online("zero.lamp")
        hub.gpio.set("zero.lamp", "off", "lcd")
        assert wait_for(lambda: box.gpio.devs[17].level == 0.0)
        # 입력: 제로 → Pi 4 (출처 zero)
        box.gpio.drive(27, True)
        assert wait_for(lambda: (hub.tick(), hub.gpio.is_on("zero.door"))[1])
        assert hub.gpio.last_change("zero.door")[0] == "zero"
        for _ in range(5):
            box.gpio.drive(22, True)
        assert wait_for(lambda: hub.gpio.pulse_info("zero.flow")[2] == 5, 4)
    finally:
        hub.close()
        link.stop()


def test_first_connect_adopts_zero_outputs(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    # 제로 쪽에는 이미 lamp가 켜져 있다 (Pi 4가 다시 켜진 상황)
    box.agent.pins.setup([{"name": "lamp", "pin": 17, "mode": "out", "level": 1.0}])
    link2 = make_link(tmp_path, box)              # 새로 켠 Pi 4 앱 (같은 짝 파일)
    hub = zero_hub(tmp_path, link2, [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out"}])
    assert not hub.gpio.is_on("zero.lamp")
    link2.start()
    try:
        assert wait_for(lambda: link2.online)
        assert wait_for(lambda: hub.gpio.is_on("zero.lamp"))
        time.sleep(0.4)
        assert box.gpio.devs[17].level == 1.0      # 끄지 않았다
        assert hub.gpio.last_change("zero.lamp")[0] == "zero"
    finally:
        hub.close()
        link2.stop()
    assert box.gpio.devs[17].level == 1.0          # Pi 4 앱이 꺼져도 "그대로"


def test_requests_and_errors(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.request("pinctrl")[1] == "제로에 연결되어 있지 않아요"
    assert link.pair(found_for(box), box.store.code)[0]
    link.start()
    try:
        assert wait_for(lambda: link.online)
        ok, data = link.request("pinctrl")
        table = parse_pinctrl(data["text"])
        assert ok and table[2].func == "ip" and table[2].high and table[17].func == "op" and not table[17].high
        ok, data = link.request("wifi_scan")
        assert ok and [a["ssid"] for a in data] == ["home", "cafe:5G"] and data[0]["in_use"]
        ok, err = link.request("nope")
        assert not ok and "모르는" in err
        job = link.job("pinctrl")
        assert wait_for(lambda: job.done) and job.ok
    finally:
        link.stop()


def test_wifi_switch_confirmed_when_reachable(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    toasts = []
    link.on_toast = lambda t, b: toasts.append((t, b))
    link.start()
    try:
        assert wait_for(lambda: link.online)
        ok, data = link.request("wifi_connect", 10, ssid="cafe", password="12345678")
        assert ok and data["state"] == "testing"
        assert wait_for(lambda: box.agent.wifi_switch and box.agent.wifi_switch["state"] == "kept")
        assert box.run.active == "cafe"
        ok, err = link.request("wifi_connect", 10, ssid="x", password="short")
        assert not ok and "8~63" in err
    finally:
        link.stop()


def test_wifi_switch_rolls_back_without_confirm(tmp_path):
    now = [100.0]
    run = FakeRun()
    b = Box(tmp_path, run=run, clock=lambda: now[0])
    try:
        data, err = b.agent._wifi_connect("cafe", "12345678")
        assert err is None and data["state"] == "testing"
        with b.lock:
            b.agent.step(0.01)                        # _start_switch
        assert b.agent.wifi_switch["state"] == "testing" and b.agent.wifi_switch["made"]
        now[0] += A.ROLLBACK_S + 1
        assert wait_for(lambda: b.agent.wifi_switch["state"] == "rolled_back")
        assert run.active == "home" and "cafe" not in run.saved
    finally:
        b.close()


def test_failed_wifi_connect_removes_new_profile(tmp_path):
    run = FakeRun()
    run.fail_connect = True
    b = Box(tmp_path, run=run)
    try:
        data, err = b.agent._wifi_connect("cafe", "12345678")
        assert data is None and "Secrets" in err
        assert run.active == "home"
    finally:
        b.close()


def test_off_mode_turns_outputs_off_after_grace(tmp_path):
    now = [100.0]
    b = Box(tmp_path, clock=lambda: now[0])
    try:
        b.agent.on_disconnect = "off"
        b.agent.pins.setup([{"name": "lamp", "pin": 17, "mode": "out", "level": 1.0}])
        c = A.Conn(socket.socket(), ("x", 1), now[0])
        with b.lock:
            b.agent.conns.append(c)
            b.agent._make_ctrl(c)
            b.agent._drop(c, "test")
        assert b.gpio.devs[17].level == 1.0             # 바로 끄지 않는다 (잠깐 끊김 대비)
        now[0] += A.GRACE_S + 0.5
        assert wait_for(lambda: b.gpio.devs[17].level == 0.0)
    finally:
        b.close()


def test_replaced_controller_gets_bye(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    tok = link.store.token
    socks = []
    for _ in range(2):
        s, r = raw(box)
        hello = recv(s, r)
        nonce = proto.new_nonce()
        s.sendall(proto.encode({"op": "auth", "nonce": nonce, "mac": proto.auth_mac(tok, hello["nonce"], nonce)}))
        w = recv(s, r)
        assert w["op"] == "welcome" and w["mac"] == proto.welcome_mac(tok, hello["nonce"], nonce)
        socks.append((s, r))
    assert recv(*socks[0]) == {"op": "bye", "why": "replaced"}
    for s, _ in socks:
        s.close()


def test_unpair_clears_both_sides(tmp_path, box):
    link = make_link(tmp_path, box)
    assert link.pair(found_for(box), box.store.code)[0]
    link.start()
    try:
        assert wait_for(lambda: link.online)
        ok, msg = link.unpair()
        assert ok and msg == "짝을 풀었어요"
        assert not link.store.paired and not box.store.paired
        assert not link.store.path.exists()
        assert wait_for(lambda: not link.online)
    finally:
        link.stop()


def test_cli_show_code(tmp_path, capsys):
    assert A.main(["--dir", str(tmp_path / "c"), "--show-code"]) == 0
    out = capsys.readouterr().out
    assert "짝 맺기 코드" in out and "짝: 없음" in out
    assert A.main(["--dir", str(tmp_path / "c"), "--new-code"]) == 0
    st = A.Store(tmp_path / "c")
    assert len(st.code) == 6 and st.code.isdigit()
    st.pair("ab" * 32, "pi4")
    assert A.main(["--dir", str(tmp_path / "c"), "--unpair"]) == 0
    assert not A.Store(tmp_path / "c").paired


def test_power_needs_permission(tmp_path):
    run = FakeRun()
    b = Box(tmp_path, run=run)
    try:
        assert b.agent._power_req("dance")[1].startswith("reboot")
        data, err = b.agent._power_req("reboot")          # FakeRun: sudo -n -l systemctl → 127
        assert data is None and "권한" in err
    finally:
        b.close()
