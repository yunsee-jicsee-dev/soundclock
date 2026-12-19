"""MQTT · HA 화면: LCD 키만으로 켜기 · 브로커(주소·포트·TLS·사용자·비밀번호·찾기) · 이름 · HA에서 지우기 ·
제로를 브로커로(가짜 제로) · 이 Pi 4를 브로커로(가짜 명령) · 상태·보내는 것·연결 방법 보기 (한국어·중국어)."""
import base64
import os
import subprocess

from soundclock.iot import broker as bk
from soundclock.iot.hass import HassBridge
from soundclock.iot.store import MqttStore
from soundclock.ui import mqtt_apps

import test_zero_ui
from test_hass import FakeClient
from test_sysjob_ssh import FakeProc
from test_zero_admin_ui import pump, reqs
from test_zero_ui import ZRig

no_screen_errors = test_zero_ui.no_screen_errors          # 저절로 쓰는 fixture: 화면 오류가 없어야 한다

ROWS = ["on", "state", "broker", "disc", "ents", "resend", "zero", "pi4", "help", "node", "forget"]


def mrig(tmp_path, **store_kw) -> ZRig:
    clients: list = []

    def factory(*a, **kw):
        clients.append(FakeClient(*a, **kw))
        return clients[-1]

    def make(rig):
        st = MqttStore(tmp_path / "mqtt.json")
        st.update(node="pi4test", **store_kw)
        return HassBridge(st, hub=rig.hub, zero=rig.zero, net=rig.net, client_factory=factory,
                          clock=lambda: rig.t, read_temp=lambda: 47.3, hostname="pi4test")
    r = ZRig(tmp_path, mqtt=make)
    r.clients = clients
    return r


def open_mqtt(r):
    r.press("open:mqtt")
    r.settle()
    assert r.top == "mqtt"


def pick(r, key):
    r.go_row(key)
    r.press("enter")
    r.settle()


def view_lines(r) -> list:
    r.settle()
    return list(r.screen().lines)


def connect(r):
    """다리가 클라이언트를 만들고 붙은 척 → 알리기까지."""
    r.mqtt.step(r.t)
    r.clients[-1].connect()
    r.mqtt.step(r.t)
    return r.clients[-1]


def test_rows_and_every_screen_renders_in_both_languages(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "find_brokers", lambda first, ifaces, **kw: [("127.0.0.1", "open")])
    for lang in ("ko", "zh"):
        r = mrig(tmp_path / lang, host="192.168.0.5", on=True, user="soundclock", password="pw-1")
        r.app.state.language = lang
        connect(r)
        open_mqtt(r)
        assert [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))] == ROWS
        r.render()
        for key, top in [("state", "ztext"), ("ents", "ztext"), ("help", "ztext"), ("broker", "mqttbroker")]:
            pick(r, key)
            assert r.top == top, key
            pump(r, 2)
            if key == "broker":
                pick(r, "find")
                assert r.top == "mqttfind"
                pump(r, 1)
                r.press("back")
            r.press("back")
            r.render()
            assert r.top == "mqtt"


def test_turn_on_asks_for_a_broker_first_then_connects(tmp_path):
    r = mrig(tmp_path)
    open_mqtt(r)
    pick(r, "on")
    assert r.top == "mqttbroker" and r.toasts[-1] == ("MQTT · HA", "브로커 주소를 먼저 넣어요")
    pick(r, "host")
    assert r.top == "textentry"
    r.type("bad host")
    r.press("enter")
    assert r.top == "textentry" and r.toasts[-1][1] == "주소가 이상해요 (예: 192.168.0.10)"
    r.press(*["del"] * 8)
    r.type("192.168.0.5")
    r.press("enter")
    assert r.top == "mqttbroker" and r.toasts[-1][1] == "바꿨어요 · 다시 붙어요"
    s = r.mqtt.store
    assert s.host == "192.168.0.5" and s.made == "" and not s.on
    r.press("back")
    pick(r, "on")
    assert s.on and r.toasts[-1] == ("MQTT", "켬")
    r.mqtt.step(r.t)
    assert r.clients[-1].host_fn() == "192.168.0.5" and r.mqtt.state == "connecting"
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["state"].right == "붙는 중…" and rows["broker"].right == "192.168.0.5"
    r.clients[-1].connect()
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["state"].right.startswith("붙음")
    pick(r, "on")
    assert not s.on and r.toasts[-1] == ("MQTT", "끔")
    r.mqtt.step(r.t)
    assert r.mqtt.state == "off" and r.clients[-1].goodbye == [("soundclock/pi4test/status", "offline", True)]


def test_broker_port_tls_user_and_password(tmp_path):
    r = mrig(tmp_path, host="192.168.0.5")
    open_mqtt(r)
    pick(r, "broker")
    pick(r, "port")
    r.press(*["del"] * 4)
    r.type("99999")
    r.press("enter")
    assert r.top == "textentry" and r.toasts[-1][1] == "1~65535 숫자를 넣어요"
    r.press(*["del"] * 5)
    r.type("1884")
    r.press("enter")
    s = r.mqtt.store
    assert r.top == "mqttbroker" and s.port == 1884
    pick(r, "tls")
    assert s.tls and s.port == 1884                          # 1883이 아니면 포트는 그대로
    pick(r, "tls")
    r.mqtt.set_config(port=1883)
    pick(r, "tls")
    assert s.tls and s.port == 8883 and r.toasts[-1] == ("TLS", "켬 · 포트 8883")
    pick(r, "tls")
    assert not s.tls and s.port == 1883
    pick(r, "user")
    r.type("my user")
    r.press("enter")
    assert r.toasts[-1][1] == "빈칸 없이 넣어요"
    r.press(*["del"] * 7)
    r.type("soundclock")
    r.press("enter")
    assert s.user == "soundclock"
    pick(r, "pw")
    assert r.screen().secret and r.screen().value == ""     # 비밀번호는 보여 주지 않고 새로 넣는다
    r.type("s3cret!")
    r.press("enter")
    assert s.password == "s3cret!"
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["pw"].right == "****" and rows["user"].right == "soundclock"
    pick(r, "pw")
    r.press("enter")                                         # 비워 두고 OK = 지우기
    assert s.password == ""
    assert os.stat(tmp_path / "mqtt.json").st_mode & 0o777 == 0o600


def test_find_brokers_and_pick_one(tmp_path, monkeypatch):
    asked = []

    def fake(first, ifaces, **kw):
        asked.append((list(first), list(ifaces)))
        return [("127.0.0.1", "open"), ("192.168.0.50", "auth")]
    monkeypatch.setattr(bk, "find_brokers", fake)
    r = mrig(tmp_path)
    open_mqtt(r)
    pick(r, "broker")
    pick(r, "find")
    assert r.top == "mqttfind"
    r.settle()
    assert asked == [(["127.0.0.1", "10.12.194.1", "homeassistant.local"],
                      [("192.168.0.11", 24), ("192.168.0.10", 24)])]
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert list(rows) == ["h:127.0.0.1", "h:192.168.0.50", "again"]
    assert rows["h:192.168.0.50"].right == "비밀번호" and rows["h:127.0.0.1"].right == "익명"
    pick(r, "again")
    assert len(asked) == 2
    pick(r, "h:192.168.0.50")
    assert r.top == "mqttbroker" and r.toasts[-1] == ("브로커", "192.168.0.50 · 사용자·비밀번호를 넣어요")
    s = r.mqtt.store
    assert (s.host, s.port, s.tls, s.made) == ("192.168.0.50", 1883, False, "")
    monkeypatch.setattr(bk, "find_brokers", lambda first, ifaces, **kw: [])
    pick(r, "find")
    r.settle()
    assert [k for k, _ in r.screen().items(r.app.screen._ctx_view(r.t))] == ["none", "again"]


def test_node_name_entry(tmp_path):
    r = mrig(tmp_path, host="192.168.0.5")
    open_mqtt(r)
    pick(r, "node")
    assert r.screen().value == "pi4test"
    r.press(*["del"] * 7)
    r.type("Kitchen Pi")
    r.press("enter")
    assert r.top == "textentry" and r.toasts[-1][1] == "영문 소문자·숫자·_·- (32자까지)"
    r.press(*["del"] * 10)
    r.type("Kitchen")                                        # 대문자는 소문자로
    r.press("enter")
    assert r.top == "mqtt" and r.toasts[-1][1] == "soundclock/kitchen/…"
    assert r.mqtt.store.node == "kitchen"
    r.mqtt.set_config(on=True)
    r.mqtt.step(r.t)
    assert r.mqtt.root == "soundclock/kitchen"


def test_status_entities_and_help_views(tmp_path):
    r = mrig(tmp_path, host="192.168.0.5", on=True, user="soundclock", password="pw-123")
    c = connect(r)
    c.deliver("soundclock/pi4test/notify", "안녕")
    open_mqtt(r)
    pick(r, "state")
    lines = view_lines(r)
    assert lines[0].startswith("상태: 붙음")
    assert "브로커: 192.168.0.5:1883" in lines and "사용자: soundclock" in lines
    assert "주제: soundclock/pi4test/…" in lines
    assert any(ln.startswith("보냄 ") and "받음 1" in ln for ln in lines)
    assert any(ln.startswith("HA 자동 발견: 켬 · ") for ln in lines)
    assert "  notify ← 안녕" in lines and "  → 됐어요" in lines and "받은 명령: 1" in lines
    r.press("back")
    pick(r, "ents")
    lines = view_lines(r)
    assert "센서 · CPU 온도" in lines and "  …/sensor/cpu_temp" in lines and "알림 · LCD 알림" in lines
    assert "감지 · 연결 (Zero)" in lines
    r.press("back")
    pick(r, "help")
    lines = view_lines(r)
    assert "설정 → 기기 및 서비스 → 통합 추가 → MQTT" in lines
    assert "브로커: 192.168.0.5" in lines and "포트: 1883" in lines and "비밀번호: pw-123" in lines
    assert "run: 동작은 MQTT로 받지 않아요." in lines
    r.press("back")
    pick(r, "resend")
    assert r.toasts[-1][1] == "HA에 다시 알렸어요"
    c.state = "waiting"
    pick(r, "resend")
    assert r.toasts[-1][1] == "브로커에 붙어 있지 않아요"


def test_forget_from_ha_confirms_and_needs_a_connection(tmp_path):
    r = mrig(tmp_path, host="192.168.0.5", on=True)
    open_mqtt(r)
    pick(r, "forget")
    assert r.top == "confirm"
    r.press("enter")
    assert r.top == "mqtt" and r.toasts[-1][1] == "브로커에 붙어 있을 때만 지울 수 있어요"
    c = connect(r)
    topics = list(r.mqtt.store.published)
    assert topics
    pick(r, "forget")
    r.press("enter")
    assert r.toasts[-1][1] == "지웠어요 (자동 발견 끔)"
    r.mqtt.step(r.t)
    assert all((t, "", True) in c.pubs for t in topics) and r.mqtt.store.discovery is False
    pick(r, "disc")
    assert r.mqtt.store.discovery and r.toasts[-1] == ("HA 자동 발견 켬", "HA에 핀·장면·센서를 알려요")


def test_make_the_zero_a_broker(tmp_path):
    r = mrig(tmp_path)
    open_mqtt(r)
    pick(r, "zero")
    assert r.top == "confirm"
    r.press("enter")
    r.settle()
    assert r.top == "zjob"
    puts = reqs(r, "file_put")
    assert [(p["path"], p["mode"]) for p in puts] == [(bk.ZERO_PW, 0o600), (bk.ZERO_SH, 0o600)]
    line = base64.b64decode(puts[0]["data"])
    assert line.startswith(b"soundclock:") and line.endswith(b"\n")
    pw = line[len(b"soundclock:"):-1].decode()
    assert len(pw) == 24
    assert base64.b64decode(puts[1]["data"]).decode() == bk.SETUP_SCRIPT
    job, = reqs(r, "job_start")
    assert job["kind"] == "sh" and job["title"] == "MQTT 브로커 만들기" and job["limit"] == 900
    assert job["cmd"] == (f"bash {bk.ZERO_SH} {bk.ZERO_PW}; c=$?; rm -f {bk.ZERO_SH} {bk.ZERO_PW}; exit $c")
    assert pw not in job["cmd"]                               # 비밀번호는 명령줄에 없다
    assert r.screen().title("ko") == "MQTT 브로커 만들기"
    s = r.mqtt.store
    assert not s.on
    r.zero.jobs.finish()
    pump(r)
    assert r.screen().state == "done"
    assert (s.on, s.host, s.port, s.user, s.password, s.made) == (True, "10.12.194.1", 1883, "soundclock", pw, "zero")
    r.mqtt.step(r.t)
    assert r.clients[-1].host_fn() == "10.12.194.1" and r.clients[-1].password == pw
    r.press("back")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["zero"].right == "✓" and rows["broker"].right == "제로 10.12.194.1"
    r.zero.status["ips"] = {"usb0": "10.12.194.1", "wlan0": "192.168.0.42"}
    pick(r, "help")
    assert "브로커: 192.168.0.42" in view_lines(r)          # HA는 제로의 Wi-Fi 주소로


def test_zero_broker_refusals(tmp_path):
    r = mrig(tmp_path)
    open_mqtt(r)
    r.zero.set_agent("1.0")
    pick(r, "zero")
    assert r.top == "mqtt" and r.toasts[-1][0] == "에이전트가 예전 것이에요"
    r.zero.set_agent("2.0", admin=False)
    pick(r, "zero")
    assert r.toasts[-1][0] == "관리 기능이 꺼져 있어요"
    r.zero.set_online(False)
    pick(r, "zero")
    assert r.top == "mqtt" and reqs(r, "file_put") == []
    r.zero.set_agent("2.0")
    r.zero.set_online(True)
    r.zero.replies["file_put"] = (False, "집 폴더나 /tmp에만 쓸 수 있어요")
    pick(r, "zero")
    r.press("enter")
    r.settle()
    assert r.top == "mqtt" and r.toasts[-1][1] == "집 폴더나 /tmp에만 쓸 수 있어요"
    assert reqs(r, "job_start") == []


class FakeBash:
    def __init__(self, code: int = 0):
        self.calls: list = []
        self.code = code
        self.seen = b""

    def __call__(self, argv, stdout=None, stderr=None, stdin=None, start_new_session=False, env=None):
        self.calls.append(list(argv))
        self.seen = open(argv[-1], "rb").read()               # 스크립트가 받을 비밀번호 파일
        out = "→ mosquitto 설치\n→ 사용자 만들기 (soundclock)\n→ 브로커가 준비됐어요 (포트 1883)\n"
        return FakeProc(argv, out, self.code, stdin == subprocess.PIPE)


def test_make_this_pi4_a_broker(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    fake = FakeBash()
    r = mrig(tmp_path)
    open_mqtt(r)
    r.screen().popen = fake
    pick(r, "pi4")
    assert r.top == "confirm"
    r.press("enter")
    assert r.top == "zjob"
    job = r.screen().src
    assert job.wait(10) and job.state == "done", list(job.lines)
    pump(r)
    argv, = fake.calls
    assert argv[:3] == ["bash", "-c", bk.SETUP_SCRIPT] and argv[3] == "soundclock-mqtt"
    pw = fake.seen.decode().split(":", 1)[1].strip()
    assert fake.seen == bk.pw_line(pw) and not any(pw in a for a in argv)
    assert not os.path.exists(argv[4])                         # 끝나면 비밀번호 파일을 지운다
    assert "→ 브로커가 준비됐어요 (포트 1883)" in [t for _, t in job.lines]
    s = r.mqtt.store
    assert (s.on, s.host, s.user, s.password, s.made) == (True, "127.0.0.1", "soundclock", pw, "pi4")
    assert r.mqtt.ha_host() == "192.168.0.11"
    r.press("back")
    rows = dict(r.screen().items(r.app.screen._ctx_view(r.t)))
    assert rows["pi4"].right == "✓" and rows["broker"].right == "Pi 4"


def test_failed_pi4_broker_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    fake = FakeBash(code=1)
    r = mrig(tmp_path)
    open_mqtt(r)
    r.screen().popen = fake
    pick(r, "pi4")
    r.press("enter")
    job = r.screen().src
    assert job.wait(10) and job.state == "failed"
    pump(r)
    assert not r.mqtt.store.on and r.mqtt.store.made == ""
    assert not os.path.exists(fake.calls[0][4])


def test_app_wires_language_and_notify(tmp_path):
    r = mrig(tmp_path, host="192.168.0.5", on=True)
    c = connect(r)
    r.app.state.language = "zh"
    r.mqtt.step(r.t)
    assert c.configs()["homeassistant/sensor/soundclock_pi4test/cpu_temp/config"]["name"] == "CPU 温度"
    c.deliver("soundclock/pi4test/notify", '{"title": "门铃", "message": "有人"}')
    r.hub.tick(r.t)                                           # 서비스 스레드에서 → 데스크톱 카드 + LCD 토스트
    r.render()
    assert r.app.notifier.shown[-1] == ("门铃", "有人") and ("门铃", "有人") in r.toasts
    assert mqtt_apps.FACTORIES == {"mqtt": mqtt_apps.MqttApp}
