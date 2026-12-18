"""Home Assistant 다리 (HassBridge): 자동 발견 설정 · 상태 · HA 명령 → GPIO · 장면·동작·알림 · 제로 센서 ·
설정 바꾸기 · HA에서 지우기 (가짜 클라이언트), 그리고 진짜 클라이언트 + 가짜 브로커로 처음부터 끝까지."""
import json
import os
import time

from soundclock.config import Config, State
from soundclock.demo import DemoZero, demo_net
from soundclock.gpio.backend import FakeBackend
from soundclock.gpio.hub import GpioHub
from soundclock.iot import hass
from soundclock.iot.hass import HassBridge, client_id, half, parse_pin_cmd, pin_oid, w1_oid, zero_lan_ip
from soundclock.iot.store import MqttStore, slug
from soundclock.zero.store import PairStore

from test_mqtt import FakeBroker, until

PINS = [{"name": "fan", "pin": 17, "mode": "out", "label": "선풍기"},
        {"name": "led", "pin": 12, "mode": "pwm", "label": "무드등"},
        {"name": "arm", "pin": 13, "mode": "servo"},
        {"name": "door", "pin": 5, "mode": "in", "label": "현관"},
        {"name": "flow", "pin": 6, "mode": "count", "per_unit": 450, "unit": "L"},
        {"name": "buzz", "pin": 18, "mode": "buzzer"},
        {"name": "wheel", "pin": 16, "mode": "count", "per_rev": 2}]
SCENES = [{"name": "night", "label": "밤", "pins": {"fan": "off", "led": "20%"}}]
ROOT = "soundclock/pi4test"
DEV = "soundclock_pi4test"


class FakeClient:
    """MqttClient 대신: 보낸 것을 남기고 connect()로 붙은 척한다. deliver()로 HA가 보낸 것처럼."""

    def __init__(self, host, port=1883, *, client_id, user="", password="", tls=False, keepalive=30, will=None,
                 on_connect=None, on_message=None, on_state=None):
        self.host_fn = host if callable(host) else (lambda: host)
        self.port, self.client_id, self.user, self.password, self.tls, self.will = \
            port, client_id, user, password, tls, will
        self.on_connect, self.on_message = on_connect, on_message
        self.state, self.error, self.host = "off", "", ""
        self.since, self.retry_at = time.monotonic(), None
        self.sent = self.received = self.dropped = 0
        self.pubs: list = []
        self.subs: list = []
        self.goodbye = None

    @property
    def connected(self):
        return self.state == "connected"

    def start(self):
        self.state = "connecting"

    def connect(self):
        self.host = self.host_fn()
        self.state = "connected"
        self.on_connect(self)

    def stop(self, goodbye=(), timeout=3.0):
        self.goodbye = list(goodbye)
        self.state = "off"

    def publish(self, topic, payload, retain=False):
        if self.state != "connected":
            return False
        self.pubs.append((topic, str(payload), retain))
        self.sent += 1
        return True

    def subscribe(self, filters):
        self.subs += list(filters)

    def deliver(self, topic, payload, retain=False):
        self.received += 1
        self.on_message(topic, payload.encode() if isinstance(payload, str) else payload, retain)

    # 보기
    def last(self, topic):
        vals = [p for t, p, _ in self.pubs if t == topic]
        return vals[-1] if vals else None

    def configs(self) -> dict:
        out = {}
        for t, p, r in self.pubs:
            if t.startswith("homeassistant/") and t.endswith("/config"):
                assert r, t                                    # 설정은 retain
                if p:
                    out[t] = json.loads(p)
                else:
                    out.pop(t, None)
        return out


def cfg_topic(comp, oid, node="pi4test"):
    return f"homeassistant/{comp}/soundclock_{node}/{oid}/config"


class Rig:
    def __init__(self, tmp_path, *, pins=PINS, zero=False, online=True, net=True, lang="ko", zeros=None,
                 zero_pins=None, **store_kw):
        st = State.from_config(Config())
        st.gpio_pins = [dict(p) for p in pins]
        st.gpio_scenes = [dict(s) for s in SCENES]
        self.t = 0.0
        self.zero = None
        if zero:
            st.zero_pins = [{"name": "relay", "pin": 22, "mode": "out", "label": "릴레이"}]
            self.zero = DemoZero(PairStore(tmp_path / "zero.json"), online=online, clock=lambda: self.t)
        if zeros is not None:                     # 제로 여러 대 (ZeroFleet)
            self.zero = zeros(self)
            st.zero_pins = [dict(d) for d in (zero_pins or [])]
        self.be = FakeBackend()
        self.hub = GpioHub(Config(), st, backend=self.be, stats_path=tmp_path / "s.json", log_dir=tmp_path / "l",
                           pinctrl_runner=lambda: ({}, ""), read_temp=lambda: 40.0, clock=lambda: self.t,
                           zero=self.zero)
        assert self.hub.warnings == []
        self.net = demo_net(clock=lambda: self.t) if net else None
        self.store = MqttStore(tmp_path / "mqtt.json")
        kw = {"on": True, "host": "192.168.0.5", "node": "pi4test"}
        kw.update(store_kw)
        self.store.update(**kw)
        self.clients: list = []
        self.notes: list = []
        self.lang = lang
        self.b = HassBridge(self.store, hub=self.hub, zero=self.zero, net=self.net, lang=lambda: self.lang,
                            notify=lambda t, b: self.notes.append((t, b)), client_factory=self._factory,
                            clock=lambda: self.t, wall=lambda: 1_800_000_000.0 + self.t, read_temp=lambda: 47.3,
                            hostname="pi4test")

    def _factory(self, *a, **kw):
        c = FakeClient(*a, **kw)
        self.clients.append(c)
        return c

    @property
    def c(self) -> FakeClient:
        return self.clients[-1]

    def step(self, dt: float = 0.0):
        self.t += dt
        self.hub.tick(self.t)
        self.b.step(self.t)

    def up(self):
        """브로커에 붙고 처음 알리기까지."""
        self.b.step(self.t)
        self.c.connect()
        self.step()
        return self.c

    def cmd(self, rest, payload, retain=False):
        self.c.deliver(f"{ROOT}/{rest}", payload, retain)


# ── 작은 것들 ─────────────────────────────────────────────────────────

def test_helpers():
    assert client_id("pi4") == "soundclock-pi4"
    long = client_id("a-very-long-kitchen-name")
    assert len(long) <= 23 and long.startswith("sc-a-very-long")
    assert pin_oid("zero.fan") == "pin_zero-fan" and w1_oid("28-0316a2794bff") == "w1_28-0316a2794bff"
    assert half(47.3) == "47.5" and half(47.2) == "47.0" and half(-3.76) == "-4.0"
    assert parse_pin_cmd("out", "on") == "on" and parse_pin_cmd("out", "TOGGLE") == "toggle"
    assert parse_pin_cmd("buzzer", "1") == "on" and parse_pin_cmd("out", "false") == "off"
    assert parse_pin_cmd("out", "blah") is None
    assert parse_pin_cmd("pwm", "35.4", level=True) == "35%" and parse_pin_cmd("pwm", "250", level=True) == "100%"
    assert parse_pin_cmd("pwm", "x", level=True) is None
    assert parse_pin_cmd("servo", "45") == "45deg" and parse_pin_cmd("servo", "-200") == "-90deg"
    assert parse_pin_cmd("servo", "None") == "off" and parse_pin_cmd("servo", "up") is None
    z = type("Z", (), {"status": {"ips": {"usb0": "10.12.194.1", "wlan0": "192.168.0.42"}}})()
    assert zero_lan_ip(z) == "192.168.0.42"
    z.status = {"ips": {"usb0": "10.12.194.1", "lo": "127.0.0.1", "end0": "192.168.1.7"}}
    assert zero_lan_ip(z) == "192.168.1.7"
    z.status = {"ips": {"usb0": "10.12.194.1"}}
    assert zero_lan_ip(z) == "" and zero_lan_ip(object()) == ""


def test_store_validates_and_keeps_secret(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"on": "yes", "host": "bad host!", "port": 70000, "tls": True, "user": "u",
                             "password": "p", "base": "Bad Base", "node": "Kitchen", "made": "cloud",
                             "published": ["a", 5, "b" * 300]}))
    s = MqttStore(p)
    assert (s.on, s.host, s.port, s.tls, s.user, s.password, s.base, s.node, s.made) == \
        (False, "", 1883, True, "u", "p", "soundclock", "", "")
    assert s.published == ["a"]
    s.update(host="192.168.0.5", node="kitchen")
    assert os.stat(p).st_mode & 0o777 == 0o600
    assert MqttStore(p).root() == "soundclock/kitchen"
    try:
        s.update(nope=1)
    except ValueError:
        pass
    else:
        raise AssertionError("모르는 이름")
    assert slug("Pi 4 / Kitchen!") == "pi_4_kitchen" and slug("!!!") == "pi4"
    assert MqttStore(tmp_path / "none.json").node_id() == slug(__import__("socket").gethostname())


# ── 자동 발견 ─────────────────────────────────────────────────────────

def test_announces_every_pin_scene_and_sensor(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    assert c.subs == [(f"{ROOT}/pin/+/set", 1), (f"{ROOT}/pin/+/level/set", 1), (f"{ROOT}/scene/+/run", 1),
                      (f"{ROOT}/notify", 1), (f"{ROOT}/do", 1), ("homeassistant/status", 1)]
    assert c.will == (f"{ROOT}/status", "offline", True) and c.client_id == "soundclock-pi4test"
    assert c.pubs[0] == (f"{ROOT}/status", "online", True)
    cf = c.configs()
    fan = cf[cfg_topic("switch", "pin_fan")]
    assert fan["name"] == "선풍기" and fan["unique_id"] == f"{DEV}_pin_fan"
    assert fan["state_topic"] == f"{ROOT}/pin/fan/state" and fan["command_topic"] == f"{ROOT}/pin/fan/set"
    assert fan["availability_topic"] == f"{ROOT}/status"
    assert fan["device"]["identifiers"] == [DEV] and fan["device"]["name"] == "SOUND CLOCK pi4test"
    assert fan["origin"]["name"] == "SOUND CLOCK"
    led = cf[cfg_topic("light", "pin_led")]
    assert led["brightness_scale"] == 100 and led["brightness_command_topic"] == f"{ROOT}/pin/led/level/set"
    arm = cf[cfg_topic("number", "pin_arm")]
    assert (arm["min"], arm["max"], arm["mode"], arm["unit_of_measurement"]) == (-90, 90, "slider", "°")
    assert cf[cfg_topic("binary_sensor", "pin_door")]["name"] == "현관"
    assert cf[cfg_topic("switch", "pin_buzz")]["icon"] == "mdi:bullhorn"
    assert cf[cfg_topic("sensor", "pin_flow_hz")]["unit_of_measurement"] == "Hz"
    assert cf[cfg_topic("sensor", "pin_flow_total")]["state_class"] == "total_increasing"
    assert cf[cfg_topic("sensor", "pin_flow_amount")]["unit_of_measurement"] == "L"
    assert cf[cfg_topic("sensor", "pin_wheel_rpm")]["unit_of_measurement"] == "rpm"
    assert cfg_topic("sensor", "pin_wheel_amount") not in cf
    night = cf[cfg_topic("button", "scene_night")]
    assert night["name"] == "장면 밤" and night["command_topic"] == f"{ROOT}/scene/night/run"
    assert cf[cfg_topic("sensor", "cpu_temp")]["device_class"] == "temperature"
    assert cf[cfg_topic("binary_sensor", "internet")]["device_class"] == "connectivity"
    assert cf[cfg_topic("notify", "notify")]["command_topic"] == f"{ROOT}/notify"
    assert cf[cfg_topic("text", "do")]["max"] == 200
    assert cfg_topic("sensor", "do_result") in cf
    assert not [t for t in cf if "zero" in t]
    assert sorted(r.store.published) == sorted(cf)
    assert sorted(json.loads((tmp_path / "mqtt.json").read_text())["published"]) == sorted(cf)
    assert r.b.announced and r.b.announced_at == 1_800_000_000.0


def test_states_are_retained_and_sent_only_when_changed(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    assert c.last(f"{ROOT}/pin/fan/state") == "OFF" and c.last(f"{ROOT}/pin/led/state") == "OFF"
    assert c.last(f"{ROOT}/pin/led/level") is None                        # 꺼져 있으면 밝기는 보내지 않는다
    assert c.last(f"{ROOT}/pin/arm/state") == "None"
    assert c.last(f"{ROOT}/pin/door/state") in ("ON", "OFF")
    assert c.last(f"{ROOT}/pin/flow/hz") == "0.0" and c.last(f"{ROOT}/pin/flow/total") == "0"
    assert c.last(f"{ROOT}/pin/flow/amount") == "0.000" and c.last(f"{ROOT}/pin/wheel/rpm") == "0"
    assert c.last(f"{ROOT}/sensor/cpu_temp") == "47.5"
    assert c.last(f"{ROOT}/sensor/internet") == ("ON" if r.net.online else "OFF")
    assert all(ret for t, _, ret in c.pubs if "/pin/" in t or "/sensor/" in t)
    n = len(c.pubs)
    r.step(0.5)
    assert len(c.pubs) == n                                               # 바뀐 것이 없으면 보내지 않는다
    r.hub.gpio.set("fan", "on", "lcd", r.t)
    r.hub.gpio.set("led", "60%", "lcd", r.t)
    r.hub.gpio.set("arm", "30deg", "lcd", r.t)
    r.step(0.5)
    new = c.pubs[n:]
    assert (f"{ROOT}/pin/fan/state", "ON", True) in new and (f"{ROOT}/pin/led/level", "60", True) in new
    assert (f"{ROOT}/pin/arm/state", "30", True) in new
    assert len(new) == 4                                                  # fan · led state · led level · arm


def test_count_sensors_every_five_seconds(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    r.hub.gpio.pulse_info = lambda name: (12.5, 12.0, 900)
    r.step(2.0)
    assert c.last(f"{ROOT}/pin/flow/total") == "0"
    r.step(3.1)
    assert c.last(f"{ROOT}/pin/flow/hz") == "12.5" and c.last(f"{ROOT}/pin/flow/total") == "900"
    assert c.last(f"{ROOT}/pin/flow/amount") == "2.000" and c.last(f"{ROOT}/pin/wheel/rpm") == "375"


# ── HA 명령 ───────────────────────────────────────────────────────────

def test_pin_commands_from_ha(tmp_path):
    r = Rig(tmp_path)
    r.up()
    g = r.hub.gpio
    r.cmd("pin/fan/set", "ON")
    assert g.is_on("fan") and r.b.commands == 1
    assert r.b.last_cmd == (1_800_000_000.0, "pin/fan/set", "ON", "ok", 1)
    r.step()
    assert r.c.last(f"{ROOT}/pin/fan/state") == "ON"
    r.cmd("pin/fan/set", "TOGGLE")
    assert not g.is_on("fan")
    r.cmd("pin/led/level/set", "35")
    assert g.state_value("led") == "35%"
    r.cmd("pin/led/set", "OFF")
    assert not g.is_on("led")
    r.cmd("pin/arm/set", "45")
    assert g.state_value("arm") == "45deg"
    r.cmd("pin/arm/set", "200")
    assert g.state_value("arm") == "90deg"
    r.cmd("pin/arm/set", "None")
    assert g.state_value("arm") == "off"
    r.cmd("pin/buzz/set", "ON")
    assert g.is_on("buzz")
    for rest, payload, err in [("pin/door/set", "ON", "입력 핀은 바꿀 수 없어요"),
                               ("pin/fan/level/set", "50", "밝기는 PWM 핀만 돼요"),
                               ("pin/nope/set", "ON", "'nope' 핀이 없어요"),
                               ("pin/fan/set", "blah", "모르는 값이에요: blah")]:
        r.cmd(rest, payload)
        assert r.b.last_cmd[1:4] == (rest, payload, err)
    n = r.b.commands
    r.cmd("pin/fan/set", "ON", retain=True)                               # 남아 있던 옛 명령
    r.c.deliver("soundclock/other/pin/fan/set", "ON")
    r.cmd("pin/fan/state", "ON")
    r.cmd("pin/fan/x/set", "ON")
    r.cmd("scene/night", "PRESS")
    assert r.b.commands == n and not g.is_on("fan")


def test_scene_do_and_notify_run_on_the_service_thread(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    g = r.hub.gpio
    g.set("fan", "on", "lcd", r.t)
    r.cmd("scene/night/run", "PRESS")
    assert g.is_on("fan") and r.b.last_cmd[3] == "…"                    # 서비스 스레드의 다음 tick에서
    r.step()
    assert not g.is_on("fan") and g.state_value("led") == "20%" and r.b.last_cmd[3] == "ok"
    r.cmd("scene/nope/run", "PRESS")
    r.step()
    assert r.b.last_cmd[3] == "'nope' 장면이 없어요"
    r.cmd("do", "gpio:fan:on")
    r.step()
    assert g.is_on("fan") and c.last(f"{ROOT}/do/result") == "ok"
    assert [p for t, p, ret in c.pubs if t == f"{ROOT}/do/result" and ret] == []   # 결과는 retain 아님
    r.cmd("do", "run:rm -rf /")
    r.step()
    assert "받지 않아요" in c.last(f"{ROOT}/do/result") and "받지 않아요" in r.b.last_cmd[3]
    r.cmd("notify", "문이 열렸어요")
    r.cmd("notify", json.dumps({"title": "현관", "message": "택배"}))
    r.cmd("notify", "{깨진 json")
    r.cmd("notify", "가" * 500)
    assert r.notes == []
    r.step()
    assert r.notes[:3] == [("Home Assistant", "문이 열렸어요"), ("현관", "택배"), ("Home Assistant", "{깨진 json")]
    assert r.notes[3] == ("Home Assistant", "가" * hass.MAX_TEXT)


def test_ha_restart_and_resend_announce_again(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    n = len(c.configs())
    c.pubs.clear()
    c.deliver("homeassistant/status", "offline")
    r.step()
    assert c.pubs == []
    c.deliver("homeassistant/status", "online")
    r.step()
    assert len(c.configs()) == n and c.last(f"{ROOT}/pin/fan/state") == "OFF"   # 설정과 상태 모두 다시
    c.pubs.clear()
    r.b.resend()
    r.step()
    assert len(c.configs()) == n


def test_language_change_renames_entities(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    r.lang = "zh"
    r.step()
    cf = c.configs()
    assert cf[cfg_topic("button", "scene_night")]["name"] == "场景 밤"
    assert cf[cfg_topic("sensor", "cpu_temp")]["name"] == "CPU 温度"
    assert cf[cfg_topic("sensor", "pin_flow_total")]["name"] == "flow 总数"


def test_removed_pins_are_cleared_from_ha_after_restart(tmp_path):
    Rig(tmp_path).up()
    r = Rig(tmp_path, pins=[p for p in PINS if p["name"] != "buzz"])
    c = r.up()
    gone = cfg_topic("switch", "pin_buzz")
    assert (gone, "", True) in c.pubs
    assert gone not in r.store.published and cfg_topic("switch", "pin_fan") in r.store.published


def test_discovery_off_clears_and_forget_needs_a_connection(tmp_path):
    r = Rig(tmp_path)
    c = r.up()
    topics = list(r.store.published)
    r.b.set_config(discovery=False)
    r.step()
    assert len(r.clients) == 1                                            # 다시 붙지 않는다
    assert all((t, "", True) in c.pubs for t in topics) and r.store.published == []
    r.b.set_config(discovery=True)
    r.step()
    assert sorted(r.store.published) == sorted(topics)
    c.state = "waiting"
    assert r.b.forget_ha() == "브로커에 붙어 있을 때만 지울 수 있어요"
    c.state = "connected"
    c.pubs.clear()
    assert r.b.forget_ha() is None
    r.step()
    assert all((t, "", True) in c.pubs for t in topics)
    assert r.store.published == [] and r.store.discovery is False
    assert MqttStore(tmp_path / "mqtt.json").discovery is False


def test_set_config_reconnects_only_for_connection_fields(tmp_path):
    r = Rig(tmp_path)
    old = r.up()
    r.b.set_config(discovery=True)
    r.step()
    assert len(r.clients) == 1
    r.b.set_config(host="192.168.0.9")
    r.step()
    assert len(r.clients) == 2 and old.goodbye == [(f"{ROOT}/status", "offline", True)]
    assert r.c.host_fn() == "192.168.0.9" and r.c.state == "connecting"
    r.b.set_config(node="kitchen")
    r.step()
    assert r.b.root == "soundclock/kitchen" and r.c.will == ("soundclock/kitchen/status", "offline", True)
    r.c.connect()
    r.step()
    assert cfg_topic("switch", "pin_fan", "kitchen") in r.c.configs()
    r.b.set_config(user="soundclock", password="pw", tls=True, port=8883)
    r.step()
    assert (r.c.user, r.c.password, r.c.tls, r.c.port) == ("soundclock", "pw", True, 8883)


def test_problem_states(tmp_path):
    r = Rig(tmp_path, host="")
    r.step()
    assert r.b.state == "problem" and r.b.error == "브로커 주소가 없어요" and r.clients == []
    r.b.set_config(on=False)
    r.step()
    assert r.b.state == "off" and r.b.error == ""
    r.b.set_config(on=True, host="192.168.0.5")
    r.step()
    assert r.b.state == "connecting" and r.c.state == "connecting"
    r.c.connect()
    assert r.b.state == "connected" and r.b.connected
    r.c.state, r.c.error = "waiting", "브로커가 답하지 않아요"
    assert r.b.state == "waiting" and r.b.error == "브로커가 답하지 않아요"


# ── 제로 ──────────────────────────────────────────────────────────────

def test_zero_broker_host_follows_the_route(tmp_path):
    r = Rig(tmp_path, zero=True, host="", made="zero")
    r.step()
    assert r.b.state == "connecting" and r.c.host_fn() == "10.12.194.1"      # 지금 쓰는 길 (USB)
    r.zero.status["ips"] = {"usb0": "10.12.194.1", "wlan0": "192.168.0.42"}
    assert r.b.ha_host() == "192.168.0.42"                                   # HA는 집 네트워크 쪽으로
    r.zero.set_online(False)
    assert r.c.host_fn() == ""
    r.b.set_config(host="192.168.0.42")
    assert r.b.broker_host() == "192.168.0.42"
    r2 = Rig(tmp_path / "p", made="pi4", host="127.0.0.1")
    assert r2.b.ha_host() == "192.168.0.11"                                  # Pi 4 Wi-Fi 주소
    r2.b.set_config(made="")
    assert r2.b.ha_host() == "192.168.0.11"                                  # 127.0.0.1은 HA에서 못 쓴다
    r2.b.set_config(host="192.168.0.77")
    assert r2.b.ha_host() == "192.168.0.77"


def test_zero_entities_states_and_onewire(tmp_path):
    r = Rig(tmp_path, zero=True)
    c = r.up()
    cf = c.configs()
    link = cf[cfg_topic("binary_sensor", "zero_link")]
    assert link["availability_topic"] == f"{ROOT}/status"                   # 연결 센서는 Pi 4가 알린다
    assert link["device"]["identifiers"] == [f"{DEV}_zero"]
    temp = cf[cfg_topic("sensor", "zero_temp")]
    assert temp["availability"] == [{"topic": f"{ROOT}/status"}, {"topic": f"{ROOT}/zero/status"}]
    assert temp["availability_mode"] == "all"
    d = temp["device"]
    assert d["via_device"] == DEV and d["name"] == "SOUND CLOCK Zero zero2w" and d["sw_version"] == "2.1"
    assert d["model"] == "Raspberry Pi Zero 2 W Rev 1.0"
    relay = cf[cfg_topic("switch", "pin_zero-relay")]
    assert relay["name"] == "릴레이" and relay["state_topic"] == f"{ROOT}/pin/zero.relay/state"
    assert relay["device"]["identifiers"] == [f"{DEV}_zero"] and "availability" in relay
    assert c.last(f"{ROOT}/sensor/zero_link") == "ON" and c.last(f"{ROOT}/zero/status") == "online"
    assert c.last(f"{ROOT}/zero/temp") == "47.0" and c.last(f"{ROOT}/zero/cpu") == "6"
    assert c.last(f"{ROOT}/zero/mem") == "30" and c.last(f"{ROOT}/zero/wifi") == "-58"
    assert c.last(f"{ROOT}/zero/undervolt") == "OFF"
    assert until(lambda: len(r.b._w1) == 2)                               # 1-Wire는 따로 읽는다
    assert ("onewire", {}) in r.zero.requests
    r.step()
    cf = c.configs()
    w1 = cf[cfg_topic("sensor", "w1_28-0316a2794bff")]
    assert w1["state_topic"] == f"{ROOT}/zero/w1/28-0316a2794bff" and w1["name"] == "1-Wire 794bff"
    assert c.last(f"{ROOT}/zero/w1/28-0316a2794bff") == "21.4" and c.last(f"{ROOT}/zero/w1/28-0416b1d2c3ff") == "4.1"
    r.cmd("pin/zero.relay/set", "ON")                                     # 제로 핀도 HA에서
    assert r.b.last_cmd[3] == "ok"
    r.zero.set_online(False)
    r.step()
    assert c.last(f"{ROOT}/sensor/zero_link") == "OFF" and c.last(f"{ROOT}/zero/status") == "offline"
    r.b._w1 = {}                                                          # 제로가 잠깐 없어도
    r.b.resend()
    r.step()
    assert cfg_topic("sensor", "w1_28-0316a2794bff") in r.store.published   # 1-Wire 설정은 남겨 둔다
    assert cfg_topic("sensor", "w1_28-0316a2794bff") in c.configs()
    r.zero.store.forget()                                                 # 짝을 끊으면 제로 센서는 지운다
    r.step()
    zero_sensors = lambda ts: [t for t in ts if "/zero_" in t or "/w1_" in t]   # noqa: E731
    assert zero_sensors(c.configs()) == [] and zero_sensors(r.store.published) == []
    assert cfg_topic("switch", "pin_zero-relay") in c.configs()              # 등록한 제로 핀은 남는다 (HA에서 '없음')


# ── 처음부터 끝까지 (진짜 클라이언트 + 가짜 브로커) ───────────────────

def test_end_to_end_with_real_client(tmp_path):
    fb = FakeBroker(users={"soundclock": "pw-9"})
    r = Rig(tmp_path, host="127.0.0.1", port=fb.port, user="soundclock", password="pw-9")
    b = HassBridge(r.store, hub=r.hub, net=r.net, lang=lambda: "ko", read_temp=lambda: 47.3, hostname="pi4test")
    try:
        b.start()
        assert fb.wait(lambda: fb.retained.get(f"{ROOT}/status") == b"online")
        assert fb.wait(lambda: cfg_topic("switch", "pin_fan") in fb.retained and
                       fb.retained.get(f"{ROOT}/pin/fan/state") == b"OFF")
        assert json.loads(fb.retained[cfg_topic("switch", "pin_fan")])["name"] == "선풍기"
        assert fb.wait(lambda: any(("homeassistant/status", 1) in c.subs for c in fb.live()))
        fb.inject(f"{ROOT}/pin/fan/set", b"ON", retain=True)                # 남아 있던 명령은 무시
        time.sleep(0.2)
        assert not r.hub.gpio.is_on("fan")
        fb.inject(f"{ROOT}/pin/fan/set", b"ON", qos=1)
        assert until(lambda: r.hub.gpio.is_on("fan"))
        assert fb.wait(lambda: fb.retained.get(f"{ROOT}/pin/fan/state") == b"ON")   # 바로 알린다
        fb.inject(f"{ROOT}/pin/led/level/set", b"40")
        assert fb.wait(lambda: fb.retained.get(f"{ROOT}/pin/led/level") == b"40")
        fb.inject("homeassistant/status", b"online")
        n = len(fb.topics(cfg_topic("switch", "pin_fan")))
        assert fb.wait(lambda: len(fb.topics(cfg_topic("switch", "pin_fan"))) > n)
        assert b.state == "connected" and b.client.sent > 20 and b.client.received >= 3
    finally:
        b.stop()
        fb.close()
    assert fb.retained.get(f"{ROOT}/status") == b"offline" and fb.disconnects == 1
    assert fb.wills == []
