"""제로 여러 대 (3.3): 칸·짝 파일·핀 이름·겹치는 USB 주소·조사·연결 조건·HA·터미널·성능 기록."""
import socket

import pytest

from soundclock.binds import parse_when, when_text
from soundclock.cli import ctl_handler, fleet_info
from soundclock.config import Config, State, load_state
from soundclock.demo import ZERO2_ID, ZERO_ID, DemoZero, demo_fleet, demo_status
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.gpio.userdefs import free_zero_pins
from soundclock.net.sysnet import Iface
from soundclock.zero import (ZeroFleet, clamp_count, event_name, is_zero, short_name, slot_path, zero_prefix,
                             zero_slot)
from soundclock.zero.discover import Found, Route, route_key, shared_v4
from soundclock.zero.link import ZeroLink
from soundclock.zero.names import josa, slotify, zero_name
from soundclock.zero.perf import has_detail, point, rate, series
from soundclock.zero.proto import AGENT_APP, encode
from soundclock.zero.store import PairStore

from test_hass import DEV, ROOT, Rig, cfg_topic


# ── 이름 ──────────────────────────────────────────────────────────────

def test_pin_names_carry_the_zero_number():
    assert zero_prefix(1) == "zero." and zero_prefix(2) == "zero2." and zero_prefix(4) == "zero4."
    assert zero_slot("zero.fan") == 1 and zero_slot("zero2.fan") == 2 and zero_slot("zero4.x") == 4
    assert zero_slot("fan") == 0 and zero_slot("zero5.fan") == 0 and zero_slot("zerofan") == 0
    assert short_name("zero3.lamp") == "lamp" and short_name("zero.lamp") == "lamp" and short_name("lamp") == "lamp"
    assert is_zero("zero2.x") and not is_zero("zeroes") and not is_zero("zero1.x")
    assert event_name(1) == "zero" and event_name(3) == "zero3"
    assert clamp_count(0) == 1 and clamp_count(9) == 4 and clamp_count("2") == 2 and clamp_count(None) == 1


def test_pair_file_per_zero(tmp_path):
    base = tmp_path / "zero.json"
    assert slot_path(1, base) == base and slot_path(2, base) == tmp_path / "zero2.json"


def test_korean_particles_follow_the_number():
    assert slotify("제로가 연결을 거절했어요", 1) == "제로 1이 연결을 거절했어요"
    assert slotify("제로가 연결을 거절했어요", 2) == "제로 2가 연결을 거절했어요"
    assert slotify("제로로 보내기", 3) == "제로 3으로 보내기" and slotify("제로로 보내기", 1) == "제로 1로 보내기"
    assert slotify("제로를 찾는 중", 3) == "제로 3을 찾는 중" and slotify("제로는 꺼져요", 4) == "제로 4는 꺼져요"
    assert slotify("제로와 끊겼어요", 1) == "제로 1과 끊겼어요" and slotify("제로에 연결", 2) == "제로 2에 연결"
    assert slotify("제로 연결됨", 4) == "제로 4 연결됨" and slotify("Zero 已连接", 2, "zh") == "Zero 2 已连接"
    assert slotify("연결됨", 2) == "제로 2 · 연결됨" and slotify("제로리", 2) == "제로 2 · 제로리"
    assert josa(2, "이에요", "예요") == "예요" and josa(3, "이에요", "예요") == "이에요"
    assert zero_name(2) == "제로 2" and zero_name(2, "zh") == "Zero 2" and zero_name(1, multi=False) == "제로"


# ── 묶음 ──────────────────────────────────────────────────────────────

def test_fleet_count_turns_zeros_on_and_off(tmp_path):
    f = demo_fleet(tmp_path, count=1)
    z1, z2 = f.link(1), f.link(2)
    assert f.links() == [z1] and not f.multi and f.slots() == [1]
    f.set_count(2)
    assert f.links() == [z1, z2] and f.multi and z2.enabled and f.online_count == 2
    f.set_count(1)
    assert not z2.enabled and z2.paired                 # 개수를 줄여도 짝은 그대로
    f.set_enabled(False)
    assert not z1.enabled and not z2.enabled
    f.set_count(3)                                      # 제로 3은 새로 만든다 (짝 없음)
    z3 = f.link(3)
    assert z3 is not None and not z3.paired and z3.slot == 3 and not z3.enabled
    f.set_enabled(True)
    assert z1.enabled and z2.enabled and z3.enabled
    assert f.slot_of(z2) == 2 and f.slot_of_id(ZERO2_ID) == 2 and f.slot_of_id(ZERO_ID) == 1


def test_of_wraps_one_link(tmp_path):
    z = DemoZero(PairStore(tmp_path / "zero.json"))
    f = ZeroFleet.of(z)
    assert f.link(1) is z and f.link(2) is None and f.count == 1 and f.links() == [z]
    assert ZeroFleet.of(f) is f and ZeroFleet.of(None) is None
    assert f.link(0) is None and f.link(5) is None and f.link("x") is None


def test_real_fleet_opens_a_pair_file_per_zero(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    f = ZeroFleet.open(count=2, enabled=True, run=lambda argv, timeout=10.0: (127, "", ""),
                       probe=lambda **kw: [], ifaces=lambda: [])
    try:
        z1, z2 = f.link(1), f.link(2)
        assert isinstance(z1, ZeroLink) and isinstance(z2, ZeroLink)
        assert z1.store.path == tmp_path / "soundclock" / "zero.json"
        assert z2.store.path == tmp_path / "soundclock" / "zero2.json"
        assert z1.enabled and z2.enabled and f.link(3) is not None and not f.link(3).enabled
    finally:
        f.stop()


def test_one_zero_belongs_to_one_slot(tmp_path):
    f = demo_fleet(tmp_path, count=2)
    z1, z2 = f.link(1), f.link(2)
    zero_b = next(x for x in z1.demo_found if x.id == ZERO2_ID)
    ok, text = z1.pair(zero_b, "123456")
    assert not ok and text == "이 제로는 이미 제로 2예요" and z1.store.id == ZERO_ID
    f.set_count(1)                                      # 제로 2 칸이 안 보이면 그 짝을 풀고 옮긴다
    ok, text = z1.pair(zero_b, "123456")
    assert ok and z1.store.id == ZERO2_ID and not z2.paired


def test_real_link_refuses_the_same_zero_twice(tmp_path):
    f = ZeroFleet({1: ZeroLink(PairStore(tmp_path / "zero.json"), probe=lambda **kw: [], ifaces=lambda: []),
                   2: ZeroLink(PairStore(tmp_path / "zero2.json"), probe=lambda **kw: [], ifaces=lambda: [])},
                  count=2)
    f.link(1).store.set_pair("ab" * 8, "cd" * 32, "zero", "Pi Zero 2 W", 47811, "")
    ok, text = f.link(2).pair(Found("ab" * 8, routes=[Route("127.0.0.1", 0, "lo", "local")]), "123456")
    assert not ok and text == "이 제로는 이미 제로 1이에요"


def test_pairing_skips_an_address_that_another_zero_answers(tmp_path):
    """USB로 두 대: 같은 10.12.194.1에서 다른 제로가 답하면 그 길은 넘긴다 (짝을 잘못 맺지 않는다)."""
    link = ZeroLink(PairStore(tmp_path / "zero.json"), probe=lambda **kw: [], ifaces=lambda: [])
    a, b = socket.socketpair()
    try:
        b.sendall(encode({"op": "hello", "app": AGENT_APP, "id": "ff" * 8, "nonce": "00"}))
        with pytest.raises(ValueError):
            link._pair_on(a, Route("10.12.194.1", 0, "usb0", "usb"), Found("aa" * 8), "123456")
        b.setblocking(False)
        with pytest.raises(BlockingIOError):                     # 코드를 보내지 않았다
            b.recv(100)
    finally:
        a.close()
        b.close()
    assert not link.paired


def test_shared_usb_address_goes_after_ipv6():
    usb0 = Iface("usb0", 4, "usb", True, True, v4=[("10.12.194.5", 28, "")])
    usb1 = Iface("usb1", 5, "usb", True, True, v4=[("10.12.194.6", 28, "")])
    a = Found("a" * 16, routes=[Route("10.12.194.1", 0, "usb0", "usb"), Route("fe80::1", 4, "usb0", "usb")])
    b = Found("b" * 16, routes=[Route("10.12.194.1", 0, "usb0", "usb"), Route("fe80::2", 5, "usb1", "usb"),
                                Route("192.168.0.43", 0, "wlan0", "wifi")])
    amb = shared_v4([a, b], [usb0, usb1])
    assert amb == {"10.12.194.1"}
    assert [r.ip for r in sorted(b.routes, key=lambda r: route_key(r, amb))] == \
        ["fe80::2", "10.12.194.1", "192.168.0.43"]
    assert shared_v4([a], [usb0, usb1]) == {"10.12.194.1"}       # 한 대만 답해도 usb0·usb1이 같은 망이면
    assert shared_v4([a], [usb0]) == set()                        # 한 대면 예전 그대로 (IPv4 먼저)
    assert [r.ip for r in sorted(a.routes, key=lambda r: route_key(r))] == ["10.12.194.1", "fe80::1"]


# ── 핀 ────────────────────────────────────────────────────────────────

def multi_hub(tmp_path, fleet, pins):
    st = State()
    st.zero_pins = pins
    st.zero_count = fleet.count
    return GpioHub(Config(), st, backend=FakeBackend(), stats_path=tmp_path / "s.json", log_dir=tmp_path / "log",
                   zero=fleet)


def test_each_zero_has_its_own_pins(tmp_path):
    f = demo_fleet(tmp_path, count=2)
    hub = multi_hub(tmp_path, f, [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out"},
                                  {"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out", "slot": 2},
                                  {"name": "fan", "kind": "fan", "pin": 18, "mode": "pwm", "slot": 2}])
    try:
        assert hub.warnings == [] and hub.gpio.names == ["zero.lamp", "zero2.lamp", "zero2.fan"]
        assert set(f.link(1).devices) == {"lamp"} and set(f.link(2).devices) == {"lamp", "fan"}
        hub.gpio.set("zero2.lamp", "on", "lcd")
        assert f.link(2).sent[-1] == {"op": "set", "pin": "lamp", "level": 1.0}
        assert not any(m.get("op") == "set" for m in f.link(1).sent)
        assert hub.is_lcd_pin("zero2.fan") and hub.is_lcd_pin("zero.lamp") and not hub.is_lcd_pin("zero.fan")
        assert 17 not in free_zero_pins(hub.cfg, slot=1) and 18 in free_zero_pins(hub.cfg, slot=1)
        assert 18 not in free_zero_pins(hub.cfg, slot=2) and 18 in free_zero_pins(hub.cfg, keep=18, slot=2)
        f.link(2).set_online(False)
        assert not hub.gpio.remote_online("zero2.lamp") and hub.gpio.remote_online("zero.lamp")
    finally:
        hub.close()


def test_zero_pin_without_its_zero_shows_an_error(tmp_path):
    z = DemoZero(PairStore(tmp_path / "zero.json"))
    hub = multi_hub(tmp_path, ZeroFleet.of(z), [{"name": "lamp", "kind": "lamp", "pin": 17, "mode": "out",
                                                 "slot": 2}])
    try:
        assert hub.gpio.names == ["zero2.lamp"] and "제로 2" in hub.gpio.pin_error("zero2.lamp")
    finally:
        hub.close()


def test_bad_slot_falls_back_to_zero_one(tmp_path):
    f = demo_fleet(tmp_path, count=2)
    hub = multi_hub(tmp_path, f, [{"name": "a", "kind": "lamp", "pin": 5, "mode": "out", "slot": 9},
                                  {"name": "b", "kind": "lamp", "pin": 6, "mode": "out", "slot": True}])
    try:
        assert hub.gpio.names == ["zero.a", "zero.b"]
    finally:
        hub.close()


# ── 설정·연결 조건 ────────────────────────────────────────────────────

def test_zero_count_is_saved_and_checked(tmp_path):
    p = tmp_path / "state.json"
    p.write_text('{"zero_count": 3}', encoding="utf-8")
    assert load_state(p, Config()).zero_count == 3
    for bad in ("0", "5", "\"2\"", "true"):
        p.write_text('{"zero_count": %s}' % bad, encoding="utf-8")
        assert load_state(p, Config()).zero_count == 1


def test_conditions_for_zero_two():
    w = parse_when("zero2:online")
    assert w.kind == "zero2" and when_text(w, "ko") == "제로 2 연결됨" and when_text(w, "zh") == "Zero 2 已连接"
    assert when_text(parse_when("zero:offline"), "ko") == "제로 끊김"
    assert parse_when("pin:zero2.door:press").pin == "zero2.door"
    with pytest.raises(ValueError):
        parse_when("zero5:online")


# ── HA·터미널 ─────────────────────────────────────────────────────────

def test_home_assistant_gets_a_device_per_zero(tmp_path):
    r = Rig(tmp_path, zeros=lambda rig: demo_fleet(tmp_path, count=2, clock=lambda: rig.t),
            zero_pins=[{"name": "relay", "pin": 22, "mode": "out", "label": "릴레이"},
                       {"name": "pump", "pin": 23, "mode": "out", "label": "펌프", "slot": 2}])
    c = r.up()
    cf = c.configs()
    one = cf[cfg_topic("binary_sensor", "zero_link")]                    # 제로 1은 3.2까지와 같은 id
    two = cf[cfg_topic("binary_sensor", "zero2_link")]
    assert one["device"]["identifiers"] == [f"{DEV}_zero"] and two["device"]["identifiers"] == [f"{DEV}_zero2"]
    assert two["device"]["name"] == "SOUND CLOCK Zero 2 zero2w-b" and two["device"]["via_device"] == DEV
    pump = cf[cfg_topic("switch", "pin_zero2-pump")]
    assert pump["device"]["identifiers"] == [f"{DEV}_zero2"]
    assert pump["availability"] == [{"topic": f"{ROOT}/status"}, {"topic": f"{ROOT}/zero2/status"}]
    assert cf[cfg_topic("sensor", "zero2_cpu")]["state_topic"] == f"{ROOT}/zero2/cpu"
    assert c.last(f"{ROOT}/zero2/status") == "online" and c.last(f"{ROOT}/sensor/zero2_link") == "ON"
    cpu1, cpu2 = (r.zero.link(n).status["cpu"] for n in (1, 2))
    assert c.last(f"{ROOT}/zero/cpu") == str(round(cpu1)) and c.last(f"{ROOT}/zero2/cpu") == str(round(cpu2))
    assert round(cpu1) != round(cpu2)                                     # 제로마다 제 값
    r.zero.link(2).set_online(False)
    r.step(1.0)
    assert c.last(f"{ROOT}/zero2/status") == "offline" and c.last(f"{ROOT}/zero/status") == "online"
    r.zero.set_count(1)                                                   # 개수를 줄이면 제로 2는 HA에서 빠진다
    r.b.zeros_changed()
    r.step(1.0)
    assert c.last(cfg_topic("binary_sensor", "zero2_link")) == "" and c.last(cfg_topic("switch", "pin_zero2-pump"))
    assert c.last(cfg_topic("binary_sensor", "zero_link")) != ""


def test_terminal_lists_every_zero(tmp_path):
    f = demo_fleet(tmp_path, count=2)

    class FakeApp:
        zeros = f
        zero = f.link(1)
        net = None
        hub = None
    infos = fleet_info(FakeApp)
    assert [i["slot"] for i in infos] == [1, 2] and infos[1]["host"] == "zero2w-b"
    res = ctl_handler(FakeApp)({"cmd": "zero"})
    assert res["ok"] and res["host"] == "zero2w" and len(res["zeros"]) == 2


# ── 성능 기록 ─────────────────────────────────────────────────────────

def test_perf_points_from_new_and_old_agents():
    new = point(demo_status(0.5, 10))
    assert len(new["cores"]) == 4 and new["cpu"] is not None and 0 < new["mem"] < 100
    assert new["rx"] > 0 and new["disk"] is not None and new["temp"] > 40
    old = point({"cpu": 12.0, "mem": [100, 400], "temp": 50.0})
    assert old["cores"] is None and old["mem"] == 25.0 and old["rx"] is None and old["disk"] is None
    pts = [new, old]
    assert has_detail(pts) and not has_detail([old])
    assert series(pts, "cpu", core=2)[1] is None and series(pts, "net")[1] is None
    assert series(pts, "mem") == [new["mem"], 25.0]
    assert rate(512) == "512B/s" and rate(4096) == "4K/s" and rate(3 << 20) == "3.0M/s"
    assert point({"cpu": True, "mem": "x", "perf": {"cores": "x", "net": {"w": "bad"}}})["cpu"] is None


def test_link_keeps_five_minutes_of_perf(tmp_path):
    link = ZeroLink(PairStore(tmp_path / "zero.json"), probe=lambda **kw: [], ifaces=lambda: [])
    for i in range(200):
        link._dispatch({"op": "status", **demo_status(0.3, i)})
    assert len(link.perf) == 150 and link.perf[-1][1]["cores"] is not None
