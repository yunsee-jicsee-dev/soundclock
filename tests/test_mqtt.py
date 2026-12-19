"""MQTT 클라이언트(외부 라이브러리 없이)와 브로커 도우미: 패킷 · 가짜 브로커(진짜 TCP)와 연결 · 브로커 찾기 ·
mosquitto 설치 스크립트(가짜 sudo·systemctl로)."""
import os
import socket
import ssl
import subprocess
import threading
import time

import pytest

from soundclock.iot import broker as bk
from soundclock.iot import mqtt
from soundclock.iot.mqtt import (CONNACK, CONNECT, DISCONNECT, PINGREQ, PINGRESP, PUBACK, PUBCOMP, PUBLISH, PUBREC,
                                 PUBREL, SUBACK, SUBSCRIBE, MqttClient, MqttError, Reader, ack_packet,
                                 connect_packet, enc_len, packet, parse_publish, publish_packet, subscribe_packet,
                                 topic_matches, why)


def until(pred, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


# ── 가짜 브로커 ───────────────────────────────────────────────────────

def parse_connect(body: bytes) -> dict:
    i = 0

    def s() -> bytes:
        nonlocal i
        n = int.from_bytes(body[i:i + 2], "big")
        v = body[i + 2:i + 2 + n]
        i += 2 + n
        return bytes(v)
    proto = s()
    level, flags = body[i], body[i + 1]
    keep = int.from_bytes(body[i + 2:i + 4], "big")
    i += 4
    cid = s().decode()
    will = None
    if flags & 0x04:
        wt = s().decode()
        will = (wt, s(), bool(flags & 0x20))
    user = s().decode() if flags & 0x80 else None
    pw = s().decode() if flags & 0x40 else None
    return {"proto": proto, "level": level, "flags": flags, "keepalive": keep, "client_id": cid, "will": will,
            "user": user, "password": pw}


class Conn:
    def __init__(self, sock):
        self.sock = sock
        self.info: dict = {}
        self.subs: list = []
        self.clean = False
        self.connected = False
        self.alive = True
        self.lock = threading.Lock()

    def send(self, data: bytes) -> None:
        with self.lock:
            try:
                self.sock.sendall(data)
            except OSError:
                pass


class FakeBroker:
    """시험용 MQTT 3.1.1 브로커 (127.0.0.1, 진짜 TCP). 받은 것은 모두 남긴다.
    users: {"사용자": "비밀번호"}면 확인한다 (틀린 비밀번호 4, 모르는 사용자·익명 5).
    refuse: CONNACK 거절 코드. raw: MQTT가 아닌 답(웹 서버처럼). silent_ping: 핑에 답하지 않는다."""

    def __init__(self, users=None, refuse: int = 0, raw: bool = False, silent_ping: bool = False):
        self.users, self.refuse, self.raw, self.silent_ping = users, refuse, raw, silent_ping
        self.retained: dict = {}
        self.published: list = []                # (client_id, 주제, 내용, qos, retain)
        self.acks: list = []                     # 클라이언트가 보낸 (종류, 번호)
        self.conns: list = []
        self.connects = self.pings = self.disconnects = 0
        self.wills: list = []
        self._pid = 0
        self.cond = threading.Condition(threading.RLock())
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.port = self.srv.getsockname()[1]
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    # 시험에서 쓰는 것
    def wait(self, pred, timeout: float = 5.0) -> bool:
        with self.cond:
            return self.cond.wait_for(pred, timeout)

    def live(self) -> list:
        with self.cond:
            return [c for c in self.conns if c.alive and c.connected]

    def inject(self, topic: str, payload, qos: int = 0, retain: bool = False) -> int:
        """브로커가 보내는 것처럼 (그 주제를 구독한 클라이언트에게)."""
        with self.cond:
            self._pid = self._pid % 65535 + 1
            pid = self._pid
            targets = [c for c in self.conns if c.alive and any(topic_matches(f, topic) for f, _ in c.subs)]
        pkt = publish_packet(topic, payload, retain=retain, qos=qos, pid=pid)
        for c in targets:
            c.send(pkt)
        return pid

    def drop(self) -> None:
        """브로커 쪽에서 모든 연결을 끊는다."""
        with self.cond:
            conns = list(self.conns)
        for c in conns:
            try:
                c.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self.closed = True
        try:
            self.srv.close()
        except OSError:
            pass
        self.drop()

    def topics(self, topic: str) -> list:
        with self.cond:
            return [p for _, t, p, _, _ in self.published if t == topic]

    # 안쪽
    def _accept(self) -> None:
        while not self.closed:
            try:
                sock, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock) -> None:
        c = Conn(sock)
        with self.cond:
            self.conns.append(c)
        rd = Reader()
        try:
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                for p in rd.feed(data):
                    if not self._packet(c, p):
                        return
        except (OSError, MqttError):
            pass
        finally:
            with self.cond:
                c.alive = False
                will = c.info.get("will") if c.connected and not c.clean else None
                self.cond.notify_all()
            if will is not None:
                self.wills.append(will)
                self._route(c, will[0], will[1], will[2])
            try:
                sock.close()
            except OSError:
                pass

    def _route(self, src, topic: str, payload: bytes, retain: bool, qos: int = 0) -> None:
        with self.cond:
            self.published.append((src.info.get("client_id", ""), topic, payload, qos, retain))
            if retain:
                if payload:
                    self.retained[topic] = payload
                else:
                    self.retained.pop(topic, None)
            targets = [c for c in self.conns if c.alive and c.connected and
                       any(topic_matches(f, topic) for f, _ in c.subs)]
            self.cond.notify_all()
        for c in targets:
            c.send(publish_packet(topic, payload))

    def _packet(self, c, p) -> bool:
        ptype, flags, body = p
        if not c.connected:
            if ptype != CONNECT or body[:6] != b"\x00\x04MQTT" or self.raw:
                c.send(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return False
            info = parse_connect(body)
            code = self.refuse
            if not code and self.users is not None:
                if info["user"] not in self.users:
                    code = 5
                elif self.users[info["user"]] != info["password"]:
                    code = 4
            with self.cond:
                c.info = info
                self.connects += 1
                c.connected = not code
                self.cond.notify_all()
            c.send(packet(CONNACK, 0, bytes([0, code])))
            return not code
        if ptype == SUBSCRIBE:
            pid, i, got = body[:2], 2, []
            while i < len(body):
                n = int.from_bytes(body[i:i + 2], "big")
                got.append((body[i + 2:i + 2 + n].decode(), body[i + 2 + n]))
                i += 3 + n
            with self.cond:
                c.subs += got
                self.cond.notify_all()
                keep = [(t, v) for t, v in self.retained.items() if any(topic_matches(f, t) for f, _ in got)]
            c.send(packet(SUBACK, 0, pid + bytes(min(q, 1) for _, q in got)))
            for t, v in keep:
                c.send(publish_packet(t, v, retain=True))
        elif ptype == PUBLISH:
            topic, payload, qos, retain, pid = parse_publish(flags, body)
            if qos == 1:
                c.send(ack_packet(PUBACK, pid))
            elif qos == 2:
                c.send(ack_packet(PUBREC, pid))
            self._route(c, topic, payload, retain, qos)
        elif ptype in (PUBACK, PUBREC, PUBCOMP):
            pid = int.from_bytes(body[:2], "big")
            with self.cond:
                self.acks.append((ptype, pid))
                self.cond.notify_all()
            if ptype == PUBREC:
                c.send(ack_packet(PUBREL, pid))
        elif ptype == PINGREQ:
            with self.cond:
                self.pings += 1
                self.cond.notify_all()
            if not self.silent_ping:
                c.send(packet(PINGRESP, 0))
        elif ptype == DISCONNECT:
            with self.cond:
                c.clean = True
                self.disconnects += 1
                self.cond.notify_all()
            return False
        return True


@pytest.fixture
def mkbroker():
    made = []

    def make(**kw):
        b = FakeBroker(**kw)
        made.append(b)
        return b
    yield make
    for b in made:
        b.close()


@pytest.fixture
def mkclient():
    made = []

    def make(broker_or_host, port=None, *, start=True, **kw):
        got: list = []
        states: list = []
        if isinstance(broker_or_host, FakeBroker):
            host, port = "127.0.0.1", broker_or_host.port
        else:
            host = broker_or_host
        kw.setdefault("backoff", (0.05,))
        kw.setdefault("client_id", "t1")
        kw.setdefault("on_message", lambda t, p, r: got.append((t, p, r)))
        user_state = kw.pop("on_state", None)

        def on_state(s, e):
            states.append((s, e))
            if user_state is not None:
                user_state(s, e)
        c = MqttClient(host, port or 1883, on_state=on_state, **kw)
        c.got, c.states = got, states
        made.append(c)
        if start:
            c.start()
        return c
    yield make
    for c in made:
        c.stop(timeout=3.0)


# ── 패킷 ──────────────────────────────────────────────────────────────

def test_remaining_length_boundaries():
    for n, b in [(0, b"\x00"), (127, b"\x7f"), (128, b"\x80\x01"), (16383, b"\xff\x7f"), (16384, b"\x80\x80\x01"),
                 (2_097_151, b"\xff\xff\x7f"), (2_097_152, b"\x80\x80\x80\x01"), (268_435_455, b"\xff\xff\xff\x7f")]:
        assert enc_len(n) == b, n
    for bad in (-1, 268_435_456):
        with pytest.raises(ValueError):
            enc_len(bad)


def test_reader_joins_fragments_and_splits_packets():
    big = publish_packet("a/b", b"x" * 300, retain=True)
    two = packet(PINGRESP, 0) + big
    rd = Reader()
    out = []
    for i in range(len(two)):                              # 한 바이트씩
        out += rd.feed(two[i:i + 1])
    assert [p[0] for p in out] == [PINGRESP, PUBLISH]
    assert parse_publish(out[1][1], out[1][2]) == ("a/b", b"x" * 300, 0, True, 0)
    assert Reader().feed(two + packet(PINGRESP, 0))[2] == (PINGRESP, 0, b"")
    with pytest.raises(MqttError, match="길이가 이상해요"):
        Reader().feed(b"\x30\xff\xff\xff\xff\x01")
    with pytest.raises(MqttError, match="너무 커요"):
        Reader(limit=100).feed(publish_packet("t", b"y" * 200))


def test_publish_and_ack_packets_round_trip():
    pkt = publish_packet("주제/한글", "켜짐", qos=1, pid=513)
    (ptype, flags, body), = Reader().feed(pkt)
    assert ptype == PUBLISH and parse_publish(flags, body) == ("주제/한글", "켜짐".encode(), 1, False, 513)
    with pytest.raises(MqttError):
        parse_publish(0x06, body)                          # qos 3
    with pytest.raises(MqttError):
        parse_publish(0, b"\x00")
    with pytest.raises(MqttError):
        parse_publish(0x02, b"\x00\x01a")                  # qos 1인데 번호가 없다
    assert ack_packet(PUBREL, 7) == b"\x62\x02\x00\x07"     # PUBREL은 플래그 0010
    assert ack_packet(PUBACK, 7) == b"\x40\x02\x00\x07"
    assert subscribe_packet(9, [("a/#", 1)])[:1] == b"\x82"


def test_connect_packet_fields():
    (ptype, flags, body), = Reader().feed(connect_packet("cid", 30, "user", "pw", ("r/status", "offline", True)))
    assert ptype == CONNECT and flags == 0
    info = parse_connect(body)
    assert info == {"proto": b"MQTT", "level": 4, "flags": 0x02 | 0x04 | 0x20 | 0x80 | 0x40, "keepalive": 30,
                    "client_id": "cid", "will": ("r/status", b"offline", True), "user": "user", "password": "pw"}
    info = parse_connect(Reader().feed(connect_packet("x", 10))[0][2])
    assert info["flags"] == 0x02 and info["user"] is None and info["will"] is None
    info = parse_connect(Reader().feed(connect_packet("x", 10, "only-user"))[0][2])
    assert info["user"] == "only-user" and info["password"] is None


def test_topic_matching():
    yes = [("a/b", "a/b"), ("a/+/c", "a/b/c"), ("a/#", "a/b/c"), ("a/#", "a"), ("#", "x/y"), ("+/+", "a/b"),
           ("homeassistant/status", "homeassistant/status"), ("r/pin/+/set", "r/pin/fan/set")]
    no = [("a/b", "a/b/c"), ("a/+", "a/b/c"), ("a/+/c", "a/b/d"), ("r/pin/+/set", "r/pin/fan/level/set"),
          ("a/b/c", "a/b")]
    assert all(topic_matches(f, t) for f, t in yes)
    assert not any(topic_matches(f, t) for f, t in no)


def test_errors_read_as_korean():
    assert why(MqttError("그대로")) == "그대로"
    assert why(ConnectionRefusedError()) == "브로커가 연결을 거절했어요 (주소·포트 확인)"
    assert why(socket.gaierror(-2, "Name or service not known")) == "브로커 주소를 못 찾았어요"
    assert why(TimeoutError()) == "브로커가 답하지 않아요"
    assert why(ConnectionResetError()) == "브로커와 연결이 끊겼어요"
    assert why(ssl.SSLCertVerificationError("bad")) == "TLS 인증서를 믿을 수 없어요"
    assert why(ssl.SSLError("x")) == "TLS로 연결하지 못했어요 (포트·TLS 설정 확인)"
    assert why(OSError(101, "Network is unreachable")) == "연결 오류: Network is unreachable"
    assert why(ValueError("x")).startswith("ValueError")


def test_publish_queue_drops_oldest_when_full(monkeypatch):
    monkeypatch.setattr(mqtt, "MAX_QUEUE", 3)
    c = MqttClient("h", client_id="t")
    assert not c.publish("a", "1")                          # 붙어 있지 않으면 받지 않는다
    c.state = "connected"
    for i in range(5):
        assert c.publish("a", str(i))
    assert c.dropped == 2 and len(c._out) == 3
    assert c.keepalive == 30 and MqttClient("h", client_id="t", keepalive=0).keepalive == 1


# ── 가짜 브로커와 연결 ────────────────────────────────────────────────

def test_connect_subscribe_receive_publish_and_stop(mkbroker, mkclient):
    b = mkbroker()
    c = mkclient(b, on_connect=lambda cl: cl.subscribe([("a/#", 1)]), will=("r/status", "offline", True))
    assert until(lambda: c.connected)
    assert b.wait(lambda: any(("a/#", 1) in x.subs for x in b.live()))
    assert b.live()[0].info["will"] == ("r/status", b"offline", True)
    b.inject("a/b", b"hi")
    assert until(lambda: c.got == [("a/b", b"hi", False)]) and c.received == 1
    assert c.publish("r/status", "online", retain=True)
    assert b.wait(lambda: b.retained.get("r/status") == b"online")
    assert until(lambda: c.sent == 1)
    c.stop(goodbye=[("r/status", "offline", True)])
    assert c.state == "off" and not c.publish("r/x", "1")
    assert b.wait(lambda: b.disconnects == 1 and b.retained.get("r/status") == b"offline")
    assert b.wills == []                                    # 깨끗이 끊었다 → 유언은 없다
    assert [s for s, _ in c.states] == ["connecting", "connected", "off"]


def test_connect_carries_user_password_keepalive_and_client_id(mkbroker, mkclient):
    b = mkbroker(users={"soundclock": "pw-1"})
    c = mkclient(b, user="soundclock", password="pw-1", keepalive=7, client_id="soundclock-pi4")
    assert until(lambda: c.connected)
    info = b.live()[0].info
    assert (info["user"], info["password"], info["keepalive"], info["client_id"]) == \
        ("soundclock", "pw-1", 7, "soundclock-pi4")
    assert info["flags"] & 0x02                             # 깨끗한 세션


def test_wrong_password_waits_and_retries(mkbroker, mkclient):
    b = mkbroker(users={"soundclock": "right"})
    c = mkclient(b, user="soundclock", password="wrong", backoff=(0.05, 0.1))
    assert b.wait(lambda: b.connects >= 3)
    assert ("waiting", "사용자 이름이나 비밀번호가 틀렸어요") in c.states
    assert "connected" not in [s for s, _ in c.states]
    anon = mkclient(b, client_id="t2")
    assert until(lambda: ("waiting", "브로커가 허락하지 않아요 (사용자·비밀번호 확인)") in anon.states)


def test_refusal_codes(mkbroker, mkclient):
    c = mkclient(mkbroker(refuse=3))
    assert until(lambda: ("waiting", "브로커가 지금 받지 못해요") in c.states)
    c = mkclient(mkbroker(refuse=9), client_id="t2")
    assert until(lambda: ("waiting", "브로커가 거절했어요 (9)") in c.states)


def test_reconnects_after_the_broker_drops_and_subscribes_again(mkbroker, mkclient):
    b = mkbroker()
    calls = []
    c = mkclient(b, on_connect=lambda cl: (calls.append(1), cl.subscribe([("a/b", 0)])))
    assert until(lambda: c.connected) and b.wait(lambda: any(x.subs for x in b.live()))
    b.drop()
    assert until(lambda: len(calls) == 2 and c.connected)
    assert ("waiting", "브로커와 연결이 끊겼어요") in c.states
    assert b.wait(lambda: b.connects == 2 and any(x.subs for x in b.live()))
    b.inject("a/b", b"again")
    assert until(lambda: ("a/b", b"again", False) in c.got)


def test_acks_qos1_qos2_and_passes_retain_flag(mkbroker, mkclient):
    b = mkbroker()
    b.retained["q/kept"] = b"old"
    c = mkclient(b, on_connect=lambda cl: cl.subscribe([("q/#", 2)]))
    assert until(lambda: ("q/kept", b"old", True) in c.got)      # 남아 있던 것은 retain 표시와 함께
    p1 = b.inject("q/1", b"one", qos=1)
    p2 = b.inject("q/2", b"two", qos=2)
    assert b.wait(lambda: (PUBACK, p1) in b.acks and (PUBREC, p2) in b.acks and (PUBCOMP, p2) in b.acks)
    assert until(lambda: [t for t, _, _ in c.got] == ["q/kept", "q/1", "q/2"])


def test_answer_that_is_not_mqtt(mkbroker, mkclient):
    c = mkclient(mkbroker(raw=True))
    assert until(lambda: ("waiting", "브로커의 답이 MQTT가 아니에요 (포트 확인)") in c.states)


def test_tls_against_a_plain_port_is_explained(mkbroker, mkclient):
    c = mkclient(mkbroker(), tls=True)
    assert until(lambda: any(s == "waiting" for s, _ in c.states))
    err = [e for s, e in c.states if s == "waiting"][0]
    assert "TLS" in err or err == "브로커와 연결이 끊겼어요", err


def test_ping_keeps_a_quiet_connection(mkbroker, mkclient):
    b = mkbroker()
    c = mkclient(b, keepalive=1)
    assert until(lambda: c.connected)
    assert b.wait(lambda: b.pings >= 3, timeout=6)
    assert c.connected and [s for s, _ in c.states].count("connected") == 1


def test_ping_without_answer_drops_and_reconnects(mkbroker, mkclient):
    b = mkbroker(silent_ping=True)
    c = mkclient(b, keepalive=1)
    assert until(lambda: ("waiting", "브로커가 핑에 답하지 않아요") in c.states, timeout=8)
    assert b.pings >= 1
    assert until(lambda: b.connects >= 2)


def test_big_packet_from_broker_drops_the_connection(mkbroker, mkclient):
    b = mkbroker()
    c = mkclient(b, on_connect=lambda cl: cl.subscribe([("big", 0)]))
    assert until(lambda: c.connected) and b.wait(lambda: any(x.subs for x in b.live()))
    b.inject("big", b"z" * (mqtt.MAX_PACKET + 10))
    assert until(lambda: ("waiting", "패킷이 너무 커요") in c.states)
    assert until(lambda: c.connected)                       # 그리고 다시 붙는다


def test_host_is_asked_on_every_try(mkbroker, mkclient):
    b = mkbroker()
    hosts = iter(["", "", "127.0.0.1"])
    c = mkclient(lambda: next(hosts, "127.0.0.1"), b.port)
    assert until(lambda: c.connected)
    assert [e for s, e in c.states if s == "waiting"] == ["브로커 주소가 없어요"] * 2
    assert c.host == "127.0.0.1"


def test_refused_port(mkclient):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    c = mkclient("127.0.0.1", port)
    assert until(lambda: ("waiting", "브로커가 연결을 거절했어요 (주소·포트 확인)") in c.states)
    assert c.retry_at is not None or c.state == "connecting"


def test_stop_while_waiting_and_before_start():
    c = MqttClient("127.0.0.1", 1, client_id="t", backoff=(30.0,))
    c.start()
    assert until(lambda: c.state == "waiting")
    t0 = time.monotonic()
    c.stop()
    assert c.state == "off" and time.monotonic() - t0 < 2.0
    c.start()                                               # 한 번 멈춘 것은 다시 시작하지 않는다
    assert c._thread is not None and not c._thread.is_alive()
    MqttClient("h", client_id="t").stop()                   # 시작 안 한 것도 그냥 끝난다


# ── 브로커 찾기 · 비밀번호 ────────────────────────────────────────────

def test_probe_tells_open_auth_and_not_mqtt(mkbroker):
    b = mkbroker()
    assert bk.probe("127.0.0.1", b.port) == "open"
    assert b.wait(lambda: b.disconnects == 1)
    assert bk.probe("127.0.0.1", mkbroker(users={"a": "b"}).port) == "auth"
    assert bk.probe("127.0.0.1", mkbroker(refuse=3).port) == "mqtt"
    assert bk.probe("127.0.0.1", mkbroker(raw=True).port) is None
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert bk.probe("127.0.0.1", port) is None


def test_scan_hosts_only_own_small_networks():
    hosts = bk.scan_hosts([("192.168.0.11", 24)])
    assert len(hosts) == 253 and "192.168.0.11" not in hosts and hosts[0] == "192.168.0.1"
    assert len(bk.scan_hosts([("10.0.5.9", 16)])) == 253        # /16도 /24만 훑는다
    assert bk.scan_hosts([("127.0.0.1", 8), ("169.254.3.4", 16), ("nope", 24)]) == []
    assert len(bk.scan_hosts([("192.168.0.11", 24), ("192.168.0.12", 24)])) == 254   # 겹치는 것은 한 번
    assert bk.scan_hosts([("10.12.194.5", 28)]) == [f"10.12.194.{i}" for i in range(1, 15) if i != 5]   # 작은 망은 그대로


def test_find_brokers_asks_first_names_longer_and_keeps_order():
    asked = []
    lock = threading.Lock()

    def probe(h, port, timeout):
        with lock:
            asked.append((h, port, timeout))
        if h == "homeassistant.local":
            time.sleep(0.3)                                  # 느린 이름 찾기
            return "auth"
        return {"127.0.0.1": "open", "192.168.0.50": "auth", "192.168.0.1": None}.get(h)
    t0 = time.monotonic()
    found = bk.find_brokers(["127.0.0.1", "homeassistant.local", "127.0.0.1", ""], [("192.168.0.11", 24)],
                            port=1883, probe_fn=probe)
    assert time.monotonic() - t0 < 2.0
    assert found == [("127.0.0.1", "open"), ("homeassistant.local", "auth"), ("192.168.0.50", "auth")]
    t = {h: tm for h, _, tm in asked}
    assert t["127.0.0.1"] >= 0.8 and t["homeassistant.local"] >= 0.8 and t["192.168.0.50"] == 0.35
    assert len(asked) == 2 + 253
    assert bk.find_brokers([], [], probe_fn=probe) == []


def test_password_file_is_private(tmp_path):
    pw = bk.new_password()
    assert len(pw) == 24 and all(ch.isalnum() or ch in "-_" for ch in pw) and pw != bk.new_password()
    assert bk.pw_line(pw) == f"soundclock:{pw}\n".encode()
    path = bk.write_pw_file(pw, str(tmp_path))
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert open(path, "rb").read() == bk.pw_line(pw)


# ── mosquitto 설치 스크립트 (가짜 sudo · systemctl · mosquitto_passwd) ──

STUB_PASSWD = r"""#!/bin/sh
echo "mosquitto_passwd $*" >> "$LOG"
sed -i 's/:.*/:$7$101$hashed/' "$2"
"""
STUB_SUDO = r"""#!/bin/sh
echo "sudo $*" >> "$LOG"
if [ "${NEEDPW:-0}" = 1 ] && [ "$1" = "-n" ]; then echo "sudo: a password is required" >&2; exit 1; fi
[ "$1" = "-n" ] && shift
case "$1" in
  tee) cat >> "$LOG" ;;
  install) cp "$8" "$OUT/installed.passwd" ;;
  env) case "$*" in *" install mosquitto mosquitto-clients") cp "$OUT/passwd.stub" "$BIN/mosquitto_passwd" ;; esac ;;
  systemctl) ;;
esac
exit 0
"""
STUB_SYSTEMCTL = r"""#!/bin/sh
echo "systemctl $*" >> "$LOG"
[ "$1" = "is-active" ] && exit "${ACTIVE:-0}"
exit 0
"""


def run_setup(tmp_path, have_passwd: bool, active: int = 0, need_pw: bool = False):
    binp, out = tmp_path / "bin", tmp_path / "out"
    binp.mkdir()
    out.mkdir()
    log = tmp_path / "log.txt"
    log.write_text("")
    (out / "passwd.stub").write_text(STUB_PASSWD)
    (out / "passwd.stub").chmod(0o755)
    for name, body in [("sudo", STUB_SUDO), ("systemctl", STUB_SYSTEMCTL), ("sleep", "#!/bin/sh\nexit 0\n")] + \
            ([("mosquitto_passwd", STUB_PASSWD)] if have_passwd else []):
        (binp / name).write_text(body)
        (binp / name).chmod(0o755)
    pw = bk.new_password()
    pw_path = bk.write_pw_file(pw, str(tmp_path))
    env = {"PATH": f"{binp}:{os.environ['PATH']}", "LOG": str(log), "OUT": str(out), "BIN": str(binp),
           "ACTIVE": str(active), "HOME": str(tmp_path), "NEEDPW": "1" if need_pw else "0"}
    p = subprocess.run(["bash", "-c", bk.SETUP_SCRIPT, "soundclock-mqtt", pw_path], env=env, capture_output=True,
                       text=True, timeout=30)
    return p, pw, pw_path, log.read_text(), out


def test_setup_script_parses():
    assert subprocess.run(["bash", "-n", "-c", bk.SETUP_SCRIPT]).returncode == 0
    assert "allow_anonymous false" in bk.SETUP_SCRIPT and "listener 1883" in bk.SETUP_SCRIPT


def test_setup_script_installs_hashes_and_removes_the_password_file(tmp_path):
    p, pw, pw_path, log, out = run_setup(tmp_path, have_passwd=False)
    assert p.returncode == 0, p.stderr
    steps = [ln for ln in p.stdout.splitlines() if ln.startswith("→")]
    assert steps == ["→ mosquitto 설치", "→ 사용자 만들기 (soundclock)",
                     "→ 설정 쓰기 (/etc/mosquitto/conf.d/soundclock.conf)", "→ 다시 시작",
                     "→ 브로커가 준비됐어요 (포트 1883)"]
    assert "apt-get -o DPkg::Lock::Timeout=120 update" in log
    assert "install mosquitto mosquitto-clients" in log and "DEBIAN_FRONTEND=noninteractive" in log
    assert f"mosquitto_passwd -U {pw_path}" in log
    assert "install -m 0600 -o mosquitto -g mosquitto" in log
    assert "listener 1883\nallow_anonymous false\npassword_file /etc/mosquitto/soundclock.passwd" in log
    assert "systemctl enable mosquitto" in log and "systemctl restart mosquitto" in log
    assert (out / "installed.passwd").read_text() == "soundclock:$7$101$hashed\n"   # 해시만 옮긴다
    assert not os.path.exists(pw_path)                                                # 원본은 지운다
    assert pw not in log and pw not in p.stdout and pw not in p.stderr                # 비밀번호는 명령줄·출력에 없다


def test_setup_script_skips_install_and_reports_failure(tmp_path):
    p, pw, pw_path, log, out = run_setup(tmp_path, have_passwd=True, active=3)
    assert p.returncode != 0
    assert "→ mosquitto 설치" not in p.stdout and "apt-get" not in log
    assert "→ 실패했어요. 까닭: journalctl -u mosquitto -n 20" in p.stdout
    assert "→ 브로커가 준비됐어요 (포트 1883)" not in p.stdout
    assert not os.path.exists(pw_path)


def test_setup_script_says_when_sudo_wants_a_password(tmp_path):
    p, pw, pw_path, log, out = run_setup(tmp_path, have_passwd=False, need_pw=True)
    assert p.returncode != 0
    assert "→ 실패했어요. 까닭: sudo가 비밀번호를 물어요 (Pi OS 첫 사용자는 원래 묻지 않아요)" in p.stdout
    assert "journalctl" not in p.stdout                  # 브로커 탓이 아니다
    assert "apt-get" not in log and "→ mosquitto 설치" not in p.stdout
    assert not os.path.exists(pw_path)


def test_setup_script_failure_before_the_service_does_not_blame_the_service(tmp_path):
    binp = tmp_path / "bin"
    p, pw, pw_path, log, out = run_setup(tmp_path, have_passwd=True)
    assert p.returncode == 0
    (binp / "mosquitto_passwd").write_text("#!/bin/sh\necho 'Error: Unable to open file' >&2\nexit 1\n")
    pw_path2 = bk.write_pw_file(pw, str(tmp_path))
    env = {"PATH": f"{binp}:{os.environ['PATH']}", "LOG": str(tmp_path / "log.txt"), "OUT": str(out),
           "BIN": str(binp), "ACTIVE": "0", "HOME": str(tmp_path), "NEEDPW": "0"}
    q = subprocess.run(["bash", "-c", bk.SETUP_SCRIPT, "soundclock-mqtt", pw_path2], env=env, capture_output=True,
                       text=True, timeout=30)
    assert q.returncode != 0
    assert "→ 실패했어요 (바로 위 줄을 봐 주세요)" in q.stdout and "journalctl" not in q.stdout
    assert "→ 다시 시작" not in q.stdout
    assert not os.path.exists(pw_path2)
