"""MQTT 3.1.1 클라이언트 (외부 라이브러리 없이): 연결·구독·보내기·핑·다시 붙기.

스레드 하나가 소켓을 혼자 쓴다: 연결 → CONNECT/CONNACK → on_connect(구독) →
받기·보내기·핑 → 끊기면 잠깐 쉬고 다시 (2초에서 60초까지 늘어난다. 한 번 붙었다 끊기면 다시 2초부터).
publish()는 어느 스레드에서나 부를 수 있고 대기열에 넣는다. 끊겨 있는 동안 보내려던 것은 버린다:
다시 붙으면 쓰는 쪽(HassBridge)이 지금 상태를 모두 다시 보낸다 (상태는 retain으로 브로커에 남긴다).
보내기는 QoS 0 (TCP가 순서와 도착을 지킨다). 받기는 QoS 0~2 모두 답한다.
클라이언트 하나는 한 번만 시작한다: 설정이 바뀌면 멈추고 새로 만든다.
"""
from __future__ import annotations

import logging
import select
import socket
import ssl
import threading
import time
from collections import deque

log = logging.getLogger(__name__)

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 10, 11, 12, 13, 14
MAX_PACKET = 256 * 1024                 # 받는 패킷 크기 한도 (넘으면 끊는다)
MAX_QUEUE = 2000                        # 못 보내고 쌓인 것 한도 (넘으면 오래된 것부터 버린다)
BACKOFF_S = (2.0, 4.0, 8.0, 15.0, 30.0, 60.0)
CONNECT_TIMEOUT_S = 10.0
CONNACK_TEXT = {1: "브로커가 MQTT 3.1.1을 받지 않아요", 2: "브로커가 클라이언트 이름을 거절했어요",
                3: "브로커가 지금 받지 못해요", 4: "사용자 이름이나 비밀번호가 틀렸어요",
                5: "브로커가 허락하지 않아요 (사용자·비밀번호 확인)"}
NOT_MQTT = "브로커의 답이 MQTT가 아니에요 (포트 확인)"


class MqttError(Exception):
    """브로커와 말이 안 맞을 때 (사람이 읽을 말)."""


# ── 패킷 ──────────────────────────────────────────────────────────────

def enc_len(n: int) -> bytes:
    """남은 길이 (1~4바이트, 7비트씩)."""
    if not 0 <= n <= 268_435_455:
        raise ValueError("패킷이 너무 커요")
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | 0x80 if n else b)
        if not n:
            return bytes(out)


def enc_str(s) -> bytes:
    b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    if len(b) > 65535:
        raise ValueError("글이 너무 길어요")
    return len(b).to_bytes(2, "big") + b


def _bytes(payload) -> bytes:
    return payload if isinstance(payload, bytes) else str(payload).encode("utf-8")


def packet(ptype: int, flags: int, body: bytes = b"") -> bytes:
    return bytes([(ptype << 4) | flags]) + enc_len(len(body)) + body


def connect_packet(client_id: str, keepalive: int = 30, user: str = "", password: str = "", will=None,
                   clean: bool = True) -> bytes:
    """will: (주제, 내용, retain) — 갑자기 끊기면 브로커가 대신 보낸다."""
    flags = 0x02 if clean else 0
    payload = enc_str(client_id)
    if will is not None:
        topic, msg, retain = will
        flags |= 0x04 | (0x20 if retain else 0)
        payload += enc_str(topic) + enc_str(_bytes(msg))
    if user:
        flags |= 0x80
        payload += enc_str(user)
        if password:
            flags |= 0x40
            payload += enc_str(password)
    body = enc_str("MQTT") + bytes([4, flags]) + int(keepalive).to_bytes(2, "big")
    return packet(CONNECT, 0, body + payload)


def publish_packet(topic: str, payload, retain: bool = False, qos: int = 0, pid: int = 0) -> bytes:
    body = enc_str(topic) + (pid.to_bytes(2, "big") if qos else b"") + _bytes(payload)
    return packet(PUBLISH, (qos << 1) | (1 if retain else 0), body)


def subscribe_packet(pid: int, filters) -> bytes:
    body = pid.to_bytes(2, "big") + b"".join(enc_str(t) + bytes([q]) for t, q in filters)
    return packet(SUBSCRIBE, 0x02, body)


def ack_packet(ptype: int, pid: int) -> bytes:
    return packet(ptype, 0x02 if ptype == PUBREL else 0, pid.to_bytes(2, "big"))


def parse_publish(flags: int, body: bytes) -> tuple:
    """→ (주제, 내용, qos, retain, 패킷 번호)."""
    qos = (flags >> 1) & 3
    if len(body) < 2 or qos == 3:
        raise MqttError("PUBLISH가 깨졌어요")
    tlen = int.from_bytes(body[:2], "big")
    if len(body) < 2 + tlen + (2 if qos else 0):
        raise MqttError("PUBLISH가 깨졌어요")
    topic = body[2:2 + tlen].decode("utf-8", "replace")
    i = 2 + tlen
    pid = 0
    if qos:
        pid = int.from_bytes(body[i:i + 2], "big")
        i += 2
    return topic, bytes(body[i:]), qos, bool(flags & 1), pid


class Reader:
    """바이트 → [(종류, 플래그, 몸)] (조각나서 와도 이어 붙인다)."""

    def __init__(self, limit: int = MAX_PACKET):
        self.buf = bytearray()
        self.limit = limit

    def feed(self, data: bytes) -> list:
        self.buf += data
        out = []
        while len(self.buf) >= 2:
            n, mult, i = 0, 1, 1
            while True:
                if i >= len(self.buf):
                    return out                      # 길이가 아직 다 안 왔다
                b = self.buf[i]
                n += (b & 0x7F) * mult
                mult *= 128
                i += 1
                if not b & 0x80:
                    break
                if i > 4:
                    raise MqttError("패킷 길이가 이상해요")
            if n > self.limit:
                raise MqttError("패킷이 너무 커요")
            if len(self.buf) < i + n:
                return out
            first = self.buf[0]
            out.append((first >> 4, first & 0x0F, bytes(self.buf[i:i + n])))
            del self.buf[:i + n]
        return out


def topic_matches(flt: str, topic: str) -> bool:
    """구독 주제(+ · # 와일드카드)가 주제와 맞는지."""
    f, t = flt.split("/"), topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(f) == len(t)


def why(e: BaseException) -> str:
    """연결 오류 → 사람이 읽을 말."""
    if isinstance(e, MqttError):
        return str(e)
    if isinstance(e, ssl.SSLCertVerificationError):
        return "TLS 인증서를 믿을 수 없어요"
    if isinstance(e, ssl.SSLError):
        return "TLS로 연결하지 못했어요 (포트·TLS 설정 확인)"
    if isinstance(e, socket.gaierror):
        return "브로커 주소를 못 찾았어요"
    if isinstance(e, ConnectionRefusedError):
        return "브로커가 연결을 거절했어요 (주소·포트 확인)"
    if isinstance(e, TimeoutError):
        return "브로커가 답하지 않아요"
    if isinstance(e, ConnectionError):
        return "브로커와 연결이 끊겼어요"
    if isinstance(e, OSError):
        return f"연결 오류: {e.strerror or e}"[:60]
    return f"{type(e).__name__}: {e}"[:60]


# ── 클라이언트 ────────────────────────────────────────────────────────

class MqttClient:
    """브로커 하나에 붙어 있는 클라이언트. state: off · connecting · connected · waiting(다시 붙기 전).
    host는 글이나 () → 글 (붙을 때마다 묻는다: 제로 브로커는 길에 따라 주소가 바뀐다).
    on_connect(클라이언트) · on_message(주제, 내용 바이트, retain) · on_state(상태, 오류)는 연결 스레드에서 부른다."""

    def __init__(self, host, port: int = 1883, *, client_id: str, user: str = "", password: str = "",
                 tls: bool = False, keepalive: int = 30, will=None, on_connect=None, on_message=None,
                 on_state=None, opener=None, backoff=BACKOFF_S):
        self.host_fn = host if callable(host) else (lambda: host)
        self.port = int(port)
        self.client_id, self.user, self.password, self.tls = client_id, user, password, tls
        self.keepalive = max(1, int(keepalive))
        self.will = will
        self.on_connect, self.on_message, self.on_state = on_connect, on_message, on_state
        self.opener = opener or self._open
        self.backoff = tuple(backoff) or BACKOFF_S
        self.state = "off"
        self.error = ""
        self.host = ""                       # 마지막으로 붙어 본 주소
        self.since = time.monotonic()
        self.retry_at: float | None = None
        self.sent = 0                       # 보낸 PUBLISH 수
        self.received = 0                   # 받은 PUBLISH 수
        self.dropped = 0                    # 대기열이 넘쳐 버린 수
        self._out: deque = deque()
        self._goodbye: list = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pid = 0
        self._got_connack = False

    @property
    def connected(self) -> bool:
        return self.state == "connected"

    # ── 바깥에서 ──
    def start(self) -> None:
        if self._thread is None and not self._stop.is_set():
            self._thread = threading.Thread(target=self._run, name="soundclock-mqtt", daemon=True)
            self._thread.start()

    def stop(self, goodbye=(), timeout: float = 3.0) -> None:
        """끝내기. goodbye: 끊기 전에 보낼 [(주제, 내용, retain)] (예: 상태 offline)."""
        self._goodbye = [publish_packet(t, p, r) for t, p, r in goodbye]
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)

    def publish(self, topic: str, payload, retain: bool = False) -> bool:
        """보내기 (대기열에 넣는다). 끊겨 있으면 False."""
        if self.state != "connected":
            return False
        pkt = publish_packet(topic, payload, retain)
        with self._lock:
            if len(self._out) >= MAX_QUEUE:
                self._out.popleft()
                self.dropped += 1
            self._out.append(pkt)
        return True

    def subscribe(self, filters) -> None:
        """[(주제, qos)] 구독 (on_connect에서 부른다)."""
        with self._lock:
            self._pid = self._pid % 65535 + 1
            self._out.append(subscribe_packet(self._pid, list(filters)))

    # ── 연결 스레드 ──
    def _set(self, state: str) -> None:
        self.state = state
        self.since = time.monotonic()
        cb = self.on_state
        if cb is not None:
            try:
                cb(state, self.error)
            except Exception:
                log.exception("MQTT 상태 알림 오류")

    def _open(self):
        host = self.host
        sock = socket.create_connection((host, self.port), timeout=CONNECT_TIMEOUT_S)
        if self.tls:
            try:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host.split("%")[0])
            except Exception:
                sock.close()
                raise
        return sock

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            self.retry_at = None
            self._got_connack = False
            self._set("connecting")
            sock = None
            try:
                self.host = str(self.host_fn() or "")
                if not self.host:
                    raise MqttError("브로커 주소가 없어요")
                sock = self.opener()
                self._session(sock)
            except Exception as e:                # 무엇이 잘못돼도 다시 붙는다
                self.error = why(e)
                log.info("MQTT %s:%s — %s", self.host, self.port, self.error)
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
            if self._stop.is_set():
                break
            if self._got_connack:                # 한 번은 붙었다 → 처음부터 짧게 쉰다
                attempt = 0
            delay = self.backoff[min(attempt, len(self.backoff) - 1)]
            attempt += 1
            self.retry_at = time.monotonic() + delay
            self._set("waiting")
            self._stop.wait(delay)
        self.retry_at = None
        self._set("off")

    def _recv(self, sock, reader: Reader) -> list:
        try:
            data = sock.recv(65536)
        except (ssl.SSLWantReadError, BlockingIOError, InterruptedError, socket.timeout):
            return []
        if not data:
            raise ConnectionError("브로커가 연결을 끊었어요")
        return reader.feed(data)

    def _session(self, sock) -> None:
        """붙어 있는 동안. 멈추라고 하면 그냥 끝나고, 문제가 생기면 예외를 던진다."""
        reader = Reader()
        sock.settimeout(CONNECT_TIMEOUT_S)
        sock.sendall(connect_packet(self.client_id, self.keepalive, self.user, self.password, self.will))
        sock.settimeout(0.25)
        end = time.monotonic() + CONNECT_TIMEOUT_S
        pkts: list = []
        while not pkts:
            if self._stop.is_set():
                return
            if time.monotonic() > end:
                raise TimeoutError("CONNACK")
            try:
                pkts = self._recv(sock, reader)
            except ConnectionError:
                if reader.buf:                       # 뭔가 답하고 끊었다 (웹 서버 같은 것)
                    raise MqttError(NOT_MQTT) from None
                raise
            except MqttError:
                raise MqttError(NOT_MQTT) from None
            if not pkts and reader.buf[:1] not in (b"", b"\x20"):
                raise MqttError(NOT_MQTT)            # 첫 바이트부터 CONNACK이 아니다
        ptype, _, body = pkts[0]
        if ptype != CONNACK or len(body) < 2:
            raise MqttError(NOT_MQTT)
        if body[1] != 0:
            raise MqttError(CONNACK_TEXT.get(body[1], f"브로커가 거절했어요 ({body[1]})"))
        self._got_connack = True
        with self._lock:
            self._out.clear()
        self.error = ""
        self._set("connected")
        try:
            if self.on_connect is not None:
                self.on_connect(self)
        except Exception:
            log.exception("MQTT on_connect 오류")
        sock.settimeout(2.0)
        last_out = time.monotonic()
        ping_at: float | None = None
        for p in pkts[1:]:
            self._handle(sock, p)
        while not self._stop.is_set():
            with self._lock:
                out = list(self._out)
                self._out.clear()
            for p in out:
                sock.sendall(p)
                if p[0] >> 4 == PUBLISH:
                    self.sent += 1
            if out:
                last_out = time.monotonic()
            pending = sock.pending() if hasattr(sock, "pending") else 0
            if pending or select.select([sock], [], [], 0.1)[0]:
                for p in self._recv(sock, reader):
                    if p[0] == PINGRESP:
                        ping_at = None
                    self._handle(sock, p)
            now = time.monotonic()
            if ping_at is None and now - last_out >= self.keepalive / 2:
                sock.sendall(packet(PINGREQ, 0))
                ping_at = last_out = now
            elif ping_at is not None and now - ping_at > self.keepalive:
                raise MqttError("브로커가 핑에 답하지 않아요")
        with self._lock:                         # 멈추기 전에 남은 것 + 작별 인사
            out = list(self._out) + self._goodbye
            self._out.clear()
        for p in out:
            sock.sendall(p)
        sock.sendall(packet(DISCONNECT, 0))

    def _handle(self, sock, p) -> None:
        ptype, flags, body = p
        if ptype == PUBLISH:
            topic, payload, qos, retain, pid = parse_publish(flags, body)
            if qos == 1:
                sock.sendall(ack_packet(PUBACK, pid))
            elif qos == 2:
                sock.sendall(ack_packet(PUBREC, pid))
            self.received += 1
            cb = self.on_message
            if cb is not None:
                try:
                    cb(topic, payload, retain)
                except Exception:
                    log.exception("MQTT 받은 것 처리 오류: %s", topic)
        elif ptype == PUBREL and len(body) >= 2:
            sock.sendall(ack_packet(PUBCOMP, int.from_bytes(body[:2], "big")))
        elif ptype == SUBACK and 0x80 in body[2:]:
            log.warning("MQTT 구독 일부를 브로커가 거절했어요")
