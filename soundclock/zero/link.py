"""제로와의 연결 (Pi 4 쪽): 찾기 → 인증 → 핀 맞추기 → 사건 받기 → 끊기면 다시.

- 스레드 하나가 연결을 맡는다. 다른 스레드(화면·GPIO)는 send()·request()로 맡기기만 한다.
- 길: USB > 랜선 > Wi-Fi. Wi-Fi로 붙어 있어도 20초마다 더 좋은 길이 있는지 본다.
  쓰던 길의 인터페이스가 사라지면(USB를 뽑음) 바로 다시 찾는다.
- 3초마다 ping, 10초 동안 아무것도 안 오면 끊긴 것으로 본다.
- 처음 붙을 때(앱을 막 켰을 때) 제로 출력 값을 따른다: Pi 4를 다시 켜도 제로 전등이 그대로.
  그 뒤로는 Pi 4 값이 기준이다. 끊긴 동안 바꾼 값은 다시 붙을 때 맞춘다.
- 에이전트 2.0의 관리 요청(proto.SIGNED_OPS)에는 request()가 알아서 서명을 붙인다. 파일 보내기·받기,
  에이전트 업데이트, 길 속도 재기는 여러 요청을 잇는 도우미(send_file·get_file·update_agent·speed_test).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import select
import socket
import threading
import time
from collections import deque
from typing import Callable

from ..net import sysnet
from ..net.cmd import run_cmd
from ..net.jobs import Job
from . import discover as disco
from .proto import (AGENT_APP, CHUNK, DEAD_AFTER_S, DISCO_PORT, PING_EVERY_S, PORT, SIGNED_OPS, LineReader,
                    auth_mac, encode, new_nonce, new_token, req_sig, valid_code, welcome_mac)
from .names import josa
from .perf import point as perf_point
from .store import PairStore

log = logging.getLogger(__name__)

BACKOFF_S = (1.0, 2.0, 5.0)
BETTER_EVERY_S = 20.0
SETUP_DEBOUNCE_S = 0.2
CONNECT_TIMEOUT_S = 2.5
OFF_MODES = ("keep", "off")
LOW_VOLT_REPEAT_S = 600.0         # 전압 부족 알림 사이 (같은 문제를 자꾸 알리지 않게)

NOT_ONLINE = "제로에 연결되어 있지 않아요"
OLD_AGENT = "제로 에이전트가 예전 것이에요 (제로 → 제로 업데이트)"
MAX_GET = 16 << 20


class ZeroLink:
    def __init__(self, store: PairStore, *, name: str = "", enabled: bool = True, off_mode: str = "keep",
                 port: int = PORT, disco_port: int = DISCO_PORT, run=run_cmd, probe=None, ifaces=None,
                 extra_targets=(), clock=time.monotonic, wall=time.time,
                 on_state: Callable[[bool, str], None] | None = None,
                 on_toast: Callable[[str, str], None] | None = None):
        self.store = store
        self.name = name or socket.gethostname()
        self.enabled = enabled
        self.off_mode = off_mode if off_mode in OFF_MODES else "keep"
        self.port, self.disco_port = port, disco_port
        self.run = run
        self.probe = probe or disco.probe
        self.ifaces = ifaces or (lambda: sysnet.interfaces(self.run))
        self.extra_targets = tuple(extra_targets)
        self.clock, self.wall = clock, wall
        self.on_state = on_state or (lambda online, why: None)
        self.on_toast = on_toast or (lambda title, body: None)
        self.on_remote: Callable | None = None      # (전체 핀 이름, level, angle) — 매니저가 정한다
        self.devices: dict = {}                     # 짧은 이름 → ZeroDevice
        self.online = False
        self.route: disco.Route | None = None
        self.hello: dict = {}
        self.status: dict = {}
        self.status_at = 0.0
        self.temps: deque = deque(maxlen=150)       # (wall, °C) 2초마다 → 5분
        self.latency_ms: float | None = None
        self.wifi_switch: dict | None = None
        self.problem = ""                           # 짧은 까닭 (찾는 중·인증 실패…)
        self.denied = False                         # 제로가 열쇠를 거절함 → 다시 짝을 맺어야
        self.since = 0.0                            # 붙은(또는 끊긴) monotonic
        self.found: list = []                       # 마지막 찾기 결과 (화면 "찾기")
        self._lock = threading.RLock()
        self._outq: deque = deque()
        self._pending: dict = {}
        self._next_id = 1
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._stop = threading.Event()
        self._kick = threading.Event()
        self._thread: threading.Thread | None = None
        self._first_sync = True
        self._setup_at: float | None = None
        self._better: disco.Route | None = None
        self._checking = False
        self._route_gone = False
        self._low_volt = False
        self._low_volt_at = -LOW_VOLT_REPEAT_S
        self._sock: socket.socket | None = None
        self._nonces = ("", "")                   # 이 연결의 (제로 nonce, Pi 4 nonce): 관리 요청 서명
        self.jobs_done: deque = deque(maxlen=20)  # 제로가 알려 준 끝난 작업 (job_done)
        self.slot = 1                             # 제로 칸 번호 (ZeroFleet이 정한다)
        self.taken: Callable[[str], int] | None = None    # 제로 id → 그 제로를 가진 다른 칸 (ZeroFleet)
        self.perf: deque = deque(maxlen=150)      # (wall, status의 perf) 2초마다 → 5분 (성능 창)

    # ── 바깥에서 ──
    @property
    def paired(self) -> bool:
        return self.store.paired

    @property
    def agent_ver(self) -> str:
        return str(self.hello.get("ver", "")) if self.online else ""

    def has(self, cap: str) -> bool:
        """붙어 있는 에이전트가 이 기능(2.0 caps)을 아는지."""
        caps = self.hello.get("caps") if self.online else None
        return isinstance(caps, list) and cap in caps

    @property
    def admin(self) -> bool:
        """제로에서 관리 기능을 켜 뒀는지 (2.0, 기본 켬)."""
        return bool(self.hello.get("admin", False)) if self.online else False

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="soundclock-zero", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        try:
            self._wake_r.close()
            self._wake_w.close()
        except OSError:
            pass

    def kick(self) -> None:
        """지금 연결을 끊고 처음부터 (짝을 바꿈·켜고 끔·길이 사라짐)."""
        self._kick.set()
        self._wake()

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        self.kick()

    def set_off_mode(self, mode: str) -> None:
        if mode in OFF_MODES and mode != self.off_mode:
            self.off_mode = mode
            self._schedule_setup(0.0)

    def iface_changed(self, ifaces: list) -> None:
        """네트워크 감시가 인터페이스 목록이 바뀔 때 부른다. 쓰던 길이 사라졌으면 바로 다시 찾는다."""
        r = self.route
        if r is None or not self.online or r.path == "local":
            return
        f = next((x for x in ifaces if x.name == r.ifname), None)
        if r.ifname and (f is None or not f.up):
            self._route_gone = True
            self._wake()

    def _wake(self) -> None:
        try:
            self._wake_w.send(b"!")
        except OSError:
            pass

    def send(self, msg: dict) -> bool:
        with self._lock:
            if not self.online:
                return False
            self._outq.append(encode(msg))
        self._wake()
        return True

    def request(self, op: str, timeout: float = 10.0, **args) -> tuple:
        """요청 하나 → (ok, data 또는 사람이 읽을 오류). 연결 스레드가 아닌 곳에서 부른다."""
        ev = threading.Event()
        box: dict = {}
        with self._lock:
            if not self.online:
                return False, NOT_ONLINE
            rid = self._next_id
            self._next_id += 1
            msg = {"op": op, "id": rid, **args}
            if op in SIGNED_OPS:
                zn, pn = self._nonces
                token = self.store.token
                if not (zn and pn and token):
                    return False, OLD_AGENT
                msg["sig"] = req_sig(token, zn, pn, msg)
            self._pending[rid] = (ev, box)
            self._outq.append(encode(msg))
        self._wake()
        if not ev.wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            return False, "제로가 답하지 않아요"
        if "lost" in box:
            return False, "제로와 연결이 끊겼어요"
        msg = box["msg"]
        if msg.get("ok"):
            return True, msg.get("data")
        return False, str(msg.get("error") or "실패했어요")[:80]

    def job(self, op: str, timeout: float = 10.0, **args) -> Job:
        return Job(lambda: self.request(op, timeout, **args))

    # ── 여러 요청을 잇는 도우미 (화면의 Job에서 부른다) ──
    def send_file(self, data: bytes, remote: str, progress=None, mode: int | None = None) -> tuple:
        """Pi 4의 바이트 → 제로 파일 (집 폴더나 /tmp). (ok, {path,size} 또는 오류)."""
        sha = hashlib.sha256(data).hexdigest()
        off = 0
        while True:
            chunk = data[off:off + CHUNK]
            final = off + len(chunk) >= len(data)
            args = {"path": remote, "offset": off, "data": base64.b64encode(chunk).decode(), "final": final}
            if final:
                args["sha"] = sha
                if mode is not None:
                    args["mode"] = mode
            ok, res = self.request("file_put", 20.0, **args)
            if not ok:
                return False, res
            off += len(chunk)
            if progress is not None:
                progress(off, len(data))
            if final:
                return True, res

    def get_file(self, remote: str, progress=None, max_size: int = MAX_GET) -> tuple:
        """제로 파일 → (ok, 바이트 또는 오류)."""
        out = bytearray()
        while True:
            ok, res = self.request("file_get", 20.0, path=remote, offset=len(out), n=CHUNK)
            if not ok:
                return False, res
            if not isinstance(res, dict):
                return False, "제로의 답이 이상해요"
            if res.get("size", 0) > max_size:
                return False, "파일이 너무 커요"
            chunk = base64.b64decode(str(res.get("data", "")))
            out += chunk
            if progress is not None:
                progress(len(out), res.get("size", 0))
            if res.get("eof") or not chunk:
                return True, bytes(out)

    def update_agent(self, data: bytes, progress=None) -> tuple:
        """새 에이전트 파일을 보낸다. 제로가 시험해 보고 바꾼 뒤 다시 시작한다 (그동안 잠깐 끊긴다)."""
        if not self.has("update"):
            return False, OLD_AGENT
        ok, res = self.request("update_begin", 10.0, size=len(data), sha=hashlib.sha256(data).hexdigest())
        if not ok:
            return False, res
        off = 0
        while off < len(data):
            chunk = data[off:off + CHUNK]
            ok, res = self.request("update_chunk", 20.0, offset=off, data=base64.b64encode(chunk).decode())
            if not ok:
                return False, res
            off += len(chunk)
            if progress is not None:
                progress(off, len(data))
        return self.request("update_commit", 90.0)

    def speed_test(self, rounds: int = 4) -> tuple:
        """제로까지 왕복 시간(ms)과 받기·보내기 속도(바이트/초). 요청을 차례로 보내서 잰다."""
        if not self.has("speed"):
            return False, OLD_AGENT
        rtts = []
        for _ in range(5):
            t = time.perf_counter()
            ok, res = self.request("speed", 5.0, down=0)
            if not ok:
                return False, res
            rtts.append(time.perf_counter() - t)
        t = time.perf_counter()
        for _ in range(rounds):
            ok, res = self.request("speed", 10.0, down=CHUNK)
            if not ok:
                return False, res
        down_s = time.perf_counter() - t
        blob = base64.b64encode(os.urandom(CHUNK)).decode()
        t = time.perf_counter()
        for _ in range(rounds):
            ok, res = self.request("speed", 10.0, up=blob)
            if not ok:
                return False, res
        up_s = time.perf_counter() - t
        rtts.sort()
        return True, {"rtt_ms": round(rtts[len(rtts) // 2] * 1000.0, 1),
                      "down": int(rounds * CHUNK / max(down_s, 1e-6)), "up": int(rounds * CHUNK / max(up_s, 1e-6)),
                      "path": self.route.path if self.route is not None else ""}

    # 장치 (GpioManager가 연 제로 핀)
    def attach(self, dev) -> None:
        with self._lock:
            self.devices[dev.short] = dev
        self._schedule_setup()

    def detach(self, dev) -> None:
        with self._lock:
            if self.devices.get(dev.short) is dev:
                del self.devices[dev.short]
        self._schedule_setup()

    def device_write(self, dev, msg: dict) -> None:
        """ZeroDevice.write: 붙어 있으면 보내고, 아니면 다시 붙을 때 setup이 맞춘다."""
        self.send(msg)

    def _schedule_setup(self, delay: float = SETUP_DEBOUNCE_S) -> None:
        with self._lock:
            self._setup_at = self.clock() + delay
        self._wake()

    def setup_msg(self) -> dict:
        with self._lock:
            pins = [d.wire() for d in self.devices.values()]
        return {"op": "setup", "pins": pins, "on_disconnect": self.off_mode}

    # ── 찾기·짝 맺기 (화면의 Job에서) ──
    def discover(self, timeout: float = 1.5, targets=()) -> list:
        """제로 찾기. targets: 방송이 막힌 망(손님 Wi-Fi 등)에서 직접 물어볼 주소·이름."""
        targets = list(targets) + list(self.extra_targets) + self.store.addrs
        try:
            found = self.probe(timeout=timeout, port=self.disco_port, targets=targets, run=self.run,
                               ifaces=self.ifaces())
        except OSError as e:
            log.warning("제로 찾기 실패: %s", e)
            found = []
        self.found = found
        return found

    def _ifaces_safe(self) -> list:
        try:
            return list(self.ifaces())
        except OSError:
            return []

    def pair(self, found: disco.Found, code: str, route: disco.Route | None = None) -> tuple:
        """6자리 코드로 짝을 맺는다. (ok, 사람이 읽을 말)."""
        if not valid_code(code):
            return False, "코드는 숫자 6자리예요"
        other = self.taken(found.id) if self.taken is not None else 0
        if other:
            return False, f"이 제로는 이미 제로 {other}{josa(other, '이에요', '예요')}"
        amb = disco.shared_v4(self.found or [found], self._ifaces_safe())
        routes = [route] if route else sorted(found.routes, key=lambda r: disco.route_key(r, amb))
        if not routes:
            return False, "제로 주소를 모르겠어요"
        last = "제로에 닿지 않아요"
        for r in routes:
            try:
                sock = socket.create_connection((r.host, found.port), timeout=CONNECT_TIMEOUT_S)
            except OSError as e:
                last = f"제로에 닿지 않아요 ({e.strerror or e})"
                continue
            try:
                return self._pair_on(sock, r, found, code)
            except (OSError, ValueError) as e:
                last = f"짝 맺기 중에 끊겼어요 ({e})"[:80]
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
        return False, last

    def _pair_on(self, sock, route, found, code: str) -> tuple:
        sock.settimeout(5.0)
        reader = LineReader()
        hello = _recv_one(sock, reader)
        if hello.get("op") != "hello" or hello.get("app") != AGENT_APP:
            return False, "SOUND CLOCK 제로 에이전트가 아니에요"
        if found.id and hello.get("id") != found.id:
            raise ValueError("그 주소에서 다른 제로가 답했어요")   # 같은 주소를 쓰는 제로 두 대 → 다음 길로
        token, nonce = new_token(), new_nonce()
        sock.sendall(encode({"op": "pair", "code": code, "token": token, "nonce": nonce, "name": self.name}))
        reply = _recv_one(sock, reader)
        if reply.get("op") == "denied":
            why = reply.get("why")
            if why == "code":
                left = reply.get("left", 0)
                if left:
                    return False, f"코드가 달라요 (남은 기회 {left}번)"
                return False, "코드가 여러 번 틀려서 잠겼어요. 1분 뒤에 다시"
            if why == "wait":
                return False, f"잠겨 있어요. {reply.get('secs', 60)}초 뒤에 다시"
            return False, "짝 맺기를 거절했어요"
        if reply.get("op") != "welcome" or not hmac.compare_digest(
                str(reply.get("mac", "")), welcome_mac(token, hello.get("nonce", "00"), nonce)):
            return False, "제로의 답이 이상해요"
        with self._lock:
            self.store.set_pair(str(hello.get("id")), token, str(hello.get("host", found.host)),
                                str(hello.get("model", found.model)), found.port, route.ip if not route.v6 else "")
            self.denied = False
            self.problem = ""
            self._first_sync = False          # 새 짝: 제로 값을 따를 것이 없다
        try:
            sock.sendall(encode({"op": "bye", "why": "paired"}))
        except OSError:
            pass
        self.kick()
        return True, "짝을 맺었어요"

    def unpair(self) -> tuple:
        """짝 풀기. 붙어 있으면 제로도 열쇠를 지운다."""
        msg = "짝을 풀었어요"
        if self.online:
            ok, err = self.request("unpair", 5.0)
            if not ok:
                msg = "Pi 4에서만 풀었어요 (제로는 나중에 코드로 다시 맺으면 돼요)"
        else:
            msg = "Pi 4에서만 풀었어요 (제로는 나중에 코드로 다시 맺으면 돼요)"
        with self._lock:
            self.store.forget()
            self.denied = False
            self.problem = ""
            self.status = {}
            self.temps.clear()
            self.perf.clear()
            self.wifi_switch = None
        self.kick()
        return True, msg

    # ── 연결 스레드 ──
    def _run(self) -> None:
        fails = 0
        while not self._stop.is_set():
            self._kick.clear()
            if not self.enabled or not self.store.paired or self.denied:
                self.problem = "" if not self.denied else self.problem
                self._wait(1.0)
                continue
            routes = self._candidates()
            if not routes:
                self.problem = "찾는 중"
                self._wait(BACKOFF_S[min(fails, len(BACKOFF_S) - 1)])
                fails += 1
                continue
            ok = False
            for r in routes:
                if self._stop.is_set() or self._kick.is_set():
                    break
                result = self._session(r)
                if result == "ok":
                    ok = True
                    break
                if result in ("denied", "stop"):
                    break
            if ok:
                fails = 0
                if self._better is not None:          # 더 좋은 길로 바로
                    continue
            else:
                if not self.problem:
                    self.problem = "닿지 않아요"
                self._wait(BACKOFF_S[min(fails, len(BACKOFF_S) - 1)])
                fails += 1

    def _wait(self, secs: float) -> None:
        end = self.clock() + secs
        while not self._stop.is_set() and not self._kick.is_set():
            left = end - self.clock()
            if left <= 0:
                return
            r, _, _ = select.select([self._wake_r], [], [], min(left, 0.5))
            if r:
                self._drain_wake()

    def _drain_wake(self) -> None:
        try:
            while self._wake_r.recv(256):
                pass
        except OSError:
            pass

    def _candidates(self) -> list:
        """해 볼 길 (좋은 것부터): 더 좋은 길 → 찾기 결과 → 예전 주소 → 이름.local."""
        out: list = []
        if self._better is not None:
            out.append(self._better)
            self._better = None
        everyone = self.discover(1.2)
        found = [f for f in everyone if f.id == self.store.id]
        ifaces = None
        if found:
            ifaces = self.ifaces()
            amb = disco.shared_v4(everyone, ifaces)
            out += sorted(found[0].routes, key=lambda r: disco.route_key(r, amb))
            if found[0].port and found[0].port != self.store.port:
                self.store.remember("", port=found[0].port)
        for a in self.store.addrs:
            if not any(r.ip == a for r in out):
                ifaces = ifaces if ifaces is not None else self.ifaces()
                out.append(disco.classify(a, 0, ifaces))
        if not found and self.store.hostname:
            ifaces = ifaces if ifaces is not None else self.ifaces()
            for fam, sa in disco.resolve(self.store.hostname + ".local", self.port):
                ip = sa[0]
                if not any(r.ip == ip for r in out):
                    out.append(disco.classify(ip, sa[3] if len(sa) >= 4 else 0, ifaces))
        return out

    def _session(self, route: disco.Route) -> str:
        """한 번 붙어서 끊길 때까지. "ok"(붙었다가 끊김)·"fail"·"denied"·"stop"."""
        port = self.store.port or self.port
        try:
            sock = socket.create_connection((route.host, port), timeout=CONNECT_TIMEOUT_S)
        except OSError:
            return "fail"
        sock.settimeout(5.0)
        reader = LineReader()
        try:
            hello = _recv_one(sock, reader)
            if hello.get("op") != "hello" or hello.get("app") != AGENT_APP:
                sock.close()
                return "fail"
            if hello.get("id") != self.store.id:
                sock.close()
                return "fail"                      # 그 주소에 다른 제로가 있다
            nonce = new_nonce()
            token = self.store.token
            sock.sendall(encode({"op": "auth", "nonce": nonce, "name": self.name,
                                 "mac": auth_mac(token, str(hello.get("nonce", "00")), nonce)}))
            reply = _recv_one(sock, reader)
        except (OSError, ValueError):
            sock.close()
            return "fail"
        if reply.get("op") == "denied":
            sock.close()
            with self._lock:
                self.denied = True
                self.problem = "다시 짝을 맺어 주세요"
            self.on_toast("제로가 연결을 거절했어요", "제로에서 짝이 풀렸거나 코드가 바뀌었어요. 제로 연결에서 다시 짝을 맺어 주세요")
            return "denied"
        if reply.get("op") != "welcome" or not hmac.compare_digest(
                str(reply.get("mac", "")), welcome_mac(token, str(hello.get("nonce", "00")), nonce)):
            sock.close()
            self.problem = "제로의 답이 이상해요"
            return "fail"
        self._go_online(sock, route, hello, reply, (str(hello.get("nonce", "")), nonce))
        try:
            self._loop(sock, reader)
        finally:
            self._go_offline(sock)
        return "ok"

    def _go_online(self, sock, route, hello: dict, welcome: dict, nonces: tuple = ("", "")) -> None:
        sock.setblocking(False)
        adopt = []
        with self._lock:
            if self._first_sync:
                snap = welcome.get("pins") if isinstance(welcome.get("pins"), dict) else {}
                for short, dev in self.devices.items():
                    w = snap.get(short)
                    if isinstance(w, dict) and dev.fresh and dev.spec.is_output:
                        adopt.append((dev, w))
            self._first_sync = False
        for dev, w in adopt:                    # 잠금 밖에서 (매니저 잠금을 잡는다)
            dev.adopt(w.get("level", 0.0), w.get("angle"))
        with self._lock:
            self._sock = sock
            self._nonces = nonces
            self.route = route
            self.hello = hello
            self.problem = ""
            self.since = self.clock()
            self.online = True
            self._outq.clear()
            self._outq.append(encode(self.setup_msg()))
            self._setup_at = None
            self._route_gone = False
        self.store.remember(route.ip if not route.v6 else "", str(hello.get("host", "")),
                            str(hello.get("model", "")))
        ws = welcome.get("wifi_switch")
        if isinstance(ws, dict):
            self._on_wifi_switch(ws)
        log.info("제로 연결됨: %s (%s)", route.label(), route.path)
        self.on_state(True, route.path)

    def _go_offline(self, sock) -> None:
        with self._lock:
            was = self.online
            self.online = False
            self._sock = None
            self._nonces = ("", "")
            self.since = self.clock()
            self.latency_ms = None
            pending, self._pending = self._pending, {}
            self._outq.clear()
        try:
            sock.close()
        except OSError:
            pass
        for ev, box in pending.values():
            box["lost"] = True
            ev.set()
        if was:
            log.info("제로 연결 끊김")
            self.on_state(False, "")

    def _loop(self, sock, reader: LineReader) -> None:
        last_rx = self.clock()
        next_ping = self.clock()
        next_better = self.clock() + BETTER_EVERY_S
        out = b""
        while not self._stop.is_set():
            if self._kick.is_set() or self._route_gone or self._better is not None:
                return
            now = self.clock()
            with self._lock:
                while self._outq:
                    out += self._outq.popleft()
                if self._setup_at is not None and now >= self._setup_at:
                    self._setup_at = None
                    out += encode(self.setup_msg())
            if now >= next_ping:
                next_ping = now + PING_EVERY_S
                out += encode({"op": "ping", "t": round(now, 3)})
            if now - last_rx > DEAD_AFTER_S:
                self.problem = "답이 없어서 다시 연결해요"
                return
            if now >= next_better:
                next_better = now + BETTER_EVERY_S
                self._check_better()
            try:
                r, w, _ = select.select([sock, self._wake_r], [sock] if out else [], [], 0.5)
            except (OSError, ValueError):
                return
            if self._wake_r in r:
                self._drain_wake()
            if sock in w and out:
                try:
                    n = sock.send(out)
                    out = out[n:]
                except BlockingIOError:
                    pass
                except OSError:
                    return
            if sock in r:
                try:
                    data = sock.recv(65536)
                except BlockingIOError:
                    continue
                except OSError:
                    return
                if not data:
                    return
                last_rx = self.clock()
                try:
                    msgs = reader.feed(data)
                except ValueError:
                    return
                for m in msgs:
                    if self._dispatch(m) == "close":
                        return

    def _check_better(self) -> None:
        """지금 길보다 좋은 길(USB·랜선)이 있으면 _better에 넣는다 (따로 스레드에서)."""
        r = self.route
        if r is None or r.path in ("usb", "local") or self._checking:
            return
        self._checking = True

        def job():
            try:
                everyone = self.discover(1.0)
                found = [f for f in everyone if f.id == self.store.id]
                if found and found[0].routes:
                    amb = disco.shared_v4(everyone, self._ifaces_safe())
                    best = min(found[0].routes, key=lambda x: disco.route_key(x, amb))
                    if disco.route_key(best, amb) < disco.route_key(r, amb):
                        log.info("제로로 가는 더 좋은 길: %s", best.path)
                        self._better = best
                        self._wake()
            finally:
                self._checking = False
        threading.Thread(target=job, name="soundclock-zero-better", daemon=True).start()

    def _dispatch(self, m: dict) -> str | None:
        op = m.get("op")
        if op == "pong":
            t = m.get("t")
            if isinstance(t, (int, float)):
                self.latency_ms = max(0.0, (self.clock() - t) * 1000.0)
        elif op == "status":
            self.status = m
            self.status_at = self.clock()
            t = m.get("temp")
            if isinstance(t, (int, float)):
                self.temps.append((self.wall(), float(t)))
            self.perf.append((self.wall(), perf_point(m)))
            ws = m.get("wifi_switch")
            if isinstance(ws, dict) and ws != self.wifi_switch:
                self._on_wifi_switch(ws)
            self._check_power(m.get("throttled"))
        elif op == "pin":
            dev = self.devices.get(str(m.get("pin")))
            if dev is not None:
                dev.remote_input(bool(m.get("active")))
        elif op == "pulse":
            dev = self.devices.get(str(m.get("pin")))
            n = m.get("n")
            if dev is not None and isinstance(n, int) and n > 0:
                dev.remote_pulses(n)
        elif op == "pin_error":
            dev = self.devices.get(str(m.get("pin")))
            if dev is not None:
                dev.remote_error = str(m.get("error", ""))[:50]
                lv = m.get("level")
                if isinstance(lv, (int, float)):
                    dev.adopt(float(lv), None)
                self.on_toast(f"제로 {dev.spec.title}", dev.remote_error)
        elif op == "setup_ok":
            pins = m.get("pins") if isinstance(m.get("pins"), dict) else {}
            for short, r in pins.items():
                dev = self.devices.get(short)
                if dev is None or not isinstance(r, dict):
                    continue
                dev.remote_error = str(r.get("error", ""))[:50]
                if not dev.spec.is_output and isinstance(r.get("level"), (int, float)):
                    dev.remote_input(r["level"] >= 0.5)
            warns = m.get("warn") or []
            if warns:
                self.on_toast("제로 핀", str(warns[0])[:60])
        elif op == "wifi_switch":
            self._on_wifi_switch(m)
        elif op == "job_done":
            self.jobs_done.append(m)
            state = m.get("state")
            word = {"done": "끝났어요", "failed": "실패했어요", "cancelled": "멈췄어요"}.get(state, str(state))
            self.on_toast("제로 작업", f"{str(m.get('title', ''))[:30]} · {word}")
        elif op == "reply":
            with self._lock:
                p = self._pending.pop(m.get("id"), None)
            if p is not None:
                p[1]["msg"] = m
                p[0].set()
        elif op == "bye":
            why = m.get("why")
            if why == "unpaired":
                pass                                  # unpair()가 정리한다
            elif why == "replaced":
                self.problem = "다른 연결이 이어받았어요"
            elif why == "shutdown":
                self.problem = "제로가 꺼지는 중"
            return "close"
        return None

    def _check_power(self, bits) -> None:
        """제로의 전압이 지금 부족하면 알린다 (Pi 4 USB에서 전원을 받을 때 흔하다). 10분에 한 번까지."""
        low = isinstance(bits, int) and bool(bits & 0x1)
        now = self.clock()
        if low and not self._low_volt and now - self._low_volt_at >= LOW_VOLT_REPEAT_S:
            self._low_volt_at = now
            self.on_toast("제로 전원", "전압이 부족해요 · 짧은 데이터 케이블이나 따로 전원을 써요")
        self._low_volt = low

    def _on_wifi_switch(self, ws: dict) -> None:
        old = self.wifi_switch or {}
        self.wifi_switch = dict(ws)
        state = ws.get("state")
        if state == "testing" and self.online:
            self.send({"op": "wifi_confirm", "id": 0})      # 우리가 닿으니 새 Wi-Fi를 유지해도 된다
        if state != old.get("state") or ws.get("ssid") != old.get("ssid"):
            ssid = ws.get("ssid", "")
            if state == "kept":
                self.on_toast("제로 Wi-Fi", f"{ssid}에 연결했어요")
            elif state == "rolled_back":
                self.on_toast("제로 Wi-Fi 되돌림", f"{ssid}로 바꾼 뒤 닿지 않아서 예전 Wi-Fi로 돌아갔어요")
            elif state == "failed":
                self.on_toast("제로 Wi-Fi", f"되돌리지 못했어요: {ws.get('error', '')}"[:60])

    # ── 화면에 보일 말 ──
    def state_text(self, lang: str = "ko") -> str:
        zh = lang == "zh"
        if not self.store.paired:
            return "未配对" if zh else "짝 없음"
        if not self.enabled:
            return "已关闭" if zh else "꺼 둠"
        if self.online and self.route is not None:
            return disco.path_text(self.route.path, lang) + (" 已连接" if zh else " 연결됨")
        if self.denied:
            return "需重新配对" if zh else "다시 짝 맺기"
        return "连接中" if zh else (self.problem or "연결 중")


def _recv_one(sock, reader: LineReader) -> dict:
    """줄 하나를 받는다 (sock은 시간 제한이 있는 블로킹 소켓)."""
    while True:
        msgs = reader.feed(b"")
        if msgs:
            return msgs[0]
        data = sock.recv(65536)
        if not data:
            raise OSError("연결이 닫혔어요")
        msgs = reader.feed(data)
        if msgs:
            if len(msgs) > 1:                      # 남은 줄은 다시 넣어 둔다
                reader.buf = b"".join(encode(x) for x in msgs[1:]) + reader.buf
            return msgs[0]
