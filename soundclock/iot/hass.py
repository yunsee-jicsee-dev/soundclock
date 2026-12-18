"""Home Assistant 다리: 핀·장면·센서를 MQTT로 알리고(자동 발견), HA에서 온 명령을 GPIO로 보낸다.

주제 (<root> = soundclock/<이름>):
  <root>/status                       online · offline (retain. 갑자기 끊기면 브로커가 offline을 대신 보낸다)
  <root>/pin/<핀>/state               ON · OFF (출력·입력 핀) · 서보 각도, 풀려 있으면 None (retain)
  <root>/pin/<핀>/set                 ← ON · OFF · TOGGLE · 서보 각도 · None(풀기)
  <root>/pin/<핀>/level · level/set   PWM 밝기 0~100
  <root>/pin/<핀>/hz · rpm · total · amount   펄스 세기 핀 (5초마다)
  <root>/scene/<장면>/run             ← 아무 내용 (장면 켜기)
  <root>/notify                       ← 글 (LCD 알림 + 데스크톱 카드). {"title","message"} JSON도 된다
  <root>/do                           ← 동작 말 (gpio:fan:on · scene:night · timer:5 …). 답은 <root>/do/result
  <root>/sensor/cpu_temp · internet · zero_link
  <root>/zero/status · temp · cpu · mem · wifi · undervolt · w1/<id>   (짝 맺은 제로)
HA 자동 발견: homeassistant/<종류>/soundclock_<이름>/<id>/config (retain). HA가 다시 켜지면
(homeassistant/status = online) 모두 다시 알린다. 없어진 핀·장면은 빈 설정을 보내 HA에서 지운다.
run: 동작은 MQTT로 받지 않는다 (브로커에 붙는 누구나 프로그램을 돌릴 수 있으니까).
retain으로 남아 있던 명령은 따르지 않는다 (다시 붙을 때마다 옛 명령이 되살아나지 않게).

스레드: 다리 스레드 하나가 0.5초마다 (또는 핀이 바뀌면 바로) 지금 상태를 보낸 것과 견주어
바뀐 것만 보낸다. 명령은 MQTT 스레드에서 받아 핀은 바로, 장면·알림·동작은 GPIO 서비스 스레드로 넘긴다.
"""
from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
import zlib

from .. import __version__
from ..zero.backend import zero_slot
from ..zero.fleet import ZeroFleet
from .mqtt import MqttClient

log = logging.getLogger(__name__)

DISCOVERY = "homeassistant"
HA_STATUS = f"{DISCOVERY}/status"
STEP_S = 0.5
COUNT_S = 5.0         # 펄스 세기 핀
ZERO_S = 10.0         # 제로 상태
W1_S = 60.0           # 제로 1-Wire 온도
MAX_TEXT = 200        # 받는 글 한도 (알림·동작)
STATES = ("off", "connecting", "connected", "waiting", "problem")
LOOPBACK = ("127.0.0.1", "localhost", "::1")

KO_ZH = lambda lang, ko, zh: zh if lang == "zh" else ko   # noqa: E731


def client_id(node: str) -> str:
    """MQTT 클라이언트 이름 (3.1.1은 23자까지 받으면 된다)."""
    cid = f"soundclock-{node}"
    if len(cid) <= 23:
        return cid
    return f"sc-{node[:13]}-{zlib.crc32(node.encode()) & 0xFFFF:04x}"


def pin_oid(name: str) -> str:
    """핀 이름 → HA id (제로 핀 'zero.fan' → 'pin_zero-fan': 점은 HA id에 못 쓰고, 핀 이름엔 '-'가 없다)."""
    return "pin_" + name.replace(".", "-")


def w1_oid(wid: str) -> str:
    return "w1_" + re.sub(r"[^A-Za-z0-9_-]", "_", wid)[:40]


def on_off(on) -> str:
    return "ON" if on else "OFF"


def half(x: float) -> str:
    """0.5 단위로 (온도가 조금씩 흔들려도 덜 보낸다)."""
    return f"{round(float(x) * 2) / 2:.1f}"


def parse_pin_cmd(mode: str, payload: str, level: bool = False) -> str | None:
    """HA에서 온 내용 → 핀 값 말 (모르는 것이면 None)."""
    p = payload.strip()
    u = p.upper()
    if level:                                   # PWM 밝기 0~100
        try:
            return f"{max(0, min(100, round(float(p))))}%"
        except ValueError:
            return None
    if mode == "servo":
        if u in ("NONE", "OFF"):
            return "off"
        try:
            return f"{max(-90, min(90, round(float(p))))}deg"
        except ValueError:
            return None
    return {"ON": "on", "OFF": "off", "TOGGLE": "toggle", "1": "on", "0": "off",
            "TRUE": "on", "FALSE": "off"}.get(u)


def zdev(slot: int) -> str:
    """제로 칸 → HA 기기 열쇠·주제 이름 (1 → "zero": 3.2까지와 같다, 2 → "zero2")."""
    return "zero" if slot <= 1 else f"zero{int(slot)}"


def zdev_slot(key: str) -> int:
    """"zero" → 1, "zero2" → 2, 그 밖 → 0."""
    m = re.match(r"^zero([2-4])?$", key or "")
    return 0 if m is None else int(m.group(1) or 1)


def zero_lan_ip(zero) -> str:
    """제로의 집 네트워크 주소 (HA가 붙을 주소): wlan0 → eth0 → 그 밖 (USB 쪽은 뺀다)."""
    st = getattr(zero, "status", None) or {}
    ips = st.get("ips") if isinstance(st, dict) else None
    if not isinstance(ips, dict):
        return ""
    for name in ("wlan0", "eth0"):
        if ips.get(name):
            return str(ips[name])
    for name, ip in ips.items():
        if not str(name).startswith(("usb", "lo")) and ip:
            return str(ip)
    return ""


class HassBridge:
    def __init__(self, store, *, hub=None, zero=None, net=None, lang=None, notify=None,
                 client_factory=MqttClient, clock=time.monotonic, wall=time.time, read_temp=None,
                 hostname: str = ""):
        self.store = store
        self.hub, self.net = hub, net
        self.zeros = ZeroFleet.of(zero)     # 제로 여러 대 (제로마다 HA 기기 하나)
        self.lang = lang or (lambda: "ko")
        self.notify = notify or (lambda title, body: None)
        self.client_factory = client_factory
        self.clock, self.wall = clock, wall
        self.read_temp = read_temp
        self.hostname = hostname or socket.gethostname()
        self.client = None
        self.problem = ""                   # 설정 문제 (브로커 주소가 없어요 …)
        self.commands = 0                   # 받은 명령 수
        self.last_cmd: tuple | None = None  # (wall, 주제 끝, 내용, 결과, 번호)
        self.announced: list = []           # 마지막으로 알린 것들 (entities())
        self.announced_at: float | None = None
        self._root = store.root()
        self._node = store.node_id()
        self._sent: dict = {}               # 주제 → 마지막 보낸 내용 (retain 상태)
        self._next: dict = {}               # 일 → 다음 시각
        self._sig = None                    # 마지막으로 알린 때의 핀·장면·말 …
        self._w1s: dict = {}                # 제로 칸 → {1-Wire id → °C}
        self._w1_busy: set = set()          # 1-Wire를 읽는 중인 제로 칸
        self._zero_vers: dict = {}          # 제로 칸 → 에이전트 버전 (끊겨도 기억)
        self._reconf = True
        self._forget = False
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if hub is not None:
            hub.listeners.append(self.on_pin_event)

    # ── 바깥에서 ──
    @property
    def root(self) -> str:
        return self._root

    @property
    def node(self) -> str:
        return self._node

    @property
    def zero(self):
        """제로 1 (브로커를 만드는 제로 · 예전 이름)."""
        return self.zeros.link(1) if self.zeros is not None else None

    @property
    def _w1(self) -> dict:                  # 제로 1의 1-Wire (예전 이름)
        return self._w1s.get(1, {})

    @_w1.setter
    def _w1(self, d: dict) -> None:
        self._w1s[1] = dict(d)

    def _zero_items(self) -> list:
        """HA에 알릴 제로들 (쓰는 칸 가운데 짝 맺은 것)."""
        return [(s, z) for s, z in self.zeros.items() if z.paired] if self.zeros is not None else []

    def zeros_changed(self) -> None:
        """제로 개수가 바뀌었다 → 다시 알린다."""
        self.resend()

    @property
    def state(self) -> str:
        """off · connecting · connected · waiting · problem."""
        if not self.store.on:
            return "off"
        if self.problem:
            return "problem"
        c = self.client
        return c.state if c is not None and c.state != "off" else "connecting"

    @property
    def connected(self) -> bool:
        c = self.client
        return c is not None and c.connected

    @property
    def error(self) -> str:
        if self.problem:
            return self.problem
        c = self.client
        return c.error if c is not None else ""

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="soundclock-mqtt-bridge", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None:
            t.join(6.0)
        else:
            self._close_client()

    def reconfigure(self) -> None:
        """설정이 바뀌었다 → 브로커에 새로 붙는다."""
        self._reconf = True
        self._wake.set()

    def resend(self) -> None:
        """HA에 모두 다시 알린다 (설정 + 상태)."""
        self._sig = None
        self._wake.set()

    def set_config(self, **kw) -> None:
        """설정 바꾸고 저장. 연결에 쓰는 것이 바뀌면 다시 붙고, 아니면 다시 알린다."""
        before = dict(self.store.data)
        self.store.update(**kw)
        conn = ("on", "host", "port", "tls", "user", "password", "base", "node", "made")
        if any(before.get(k) != self.store.data.get(k) for k in conn):
            self.reconfigure()
        else:
            self.resend()

    def forget_ha(self) -> str | None:
        """HA에서 이 기기를 지운다 (빈 설정을 보내고 자동 발견을 끈다). 못 하면 까닭."""
        if not self.connected:
            return "브로커에 붙어 있을 때만 지울 수 있어요"
        self._forget = True
        self._wake.set()
        return None

    def broker_host(self) -> str:
        """지금 붙을 주소. 제로가 브로커면 지금 쓰는 길의 주소 (USB·Wi-Fi에 따라 바뀐다)."""
        s = self.store
        z = self.zero
        if s.made == "zero" and z is not None and z.online and z.route is not None and z.route.host:
            return z.route.host
        return s.host

    def ha_host(self) -> str:
        """Home Assistant가 붙을 주소 (집 네트워크 쪽)."""
        s = self.store
        if s.made == "zero" and self.zero is not None:
            return zero_lan_ip(self.zero) or s.host
        if (s.made == "pi4" or s.host in LOOPBACK) and self.net is not None:   # 이 Pi 4 → 집 네트워크 주소
            for kind in ("wifi", "lan"):
                for f in self.net.iface(kind):
                    if getattr(f, "ip", ""):
                        return f.ip
        return s.host

    # ── GPIO 사건 (서비스 스레드) ──
    def on_pin_event(self, ev) -> None:
        if getattr(ev, "kind", "change") != "pulse":
            self._wake.set()

    # ── 다리 스레드 ──
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                log.exception("MQTT 다리 오류")
            self._wake.wait(STEP_S)
            self._wake.clear()
        self._close_client()

    def _close_client(self) -> None:
        c, self.client = self.client, None
        if c is not None:
            c.stop(goodbye=[(f"{self._root}/status", "offline", True)])

    def _new_client(self) -> None:
        self._close_client()
        self._sent.clear()
        self._sig = None
        s = self.store
        self._root, self._node = s.root(), s.node_id()
        self.problem = ""
        if not s.on:
            return
        if not s.host and s.made != "zero":
            self.problem = "브로커 주소가 없어요"
            return
        self.client = self.client_factory(
            self.broker_host, s.port, client_id=client_id(self._node), user=s.user, password=s.password,
            tls=s.tls, will=(f"{self._root}/status", "offline", True),
            on_connect=self._on_connect, on_message=self._on_message)
        self.client.start()

    def _due(self, what: str, now: float, every: float) -> bool:
        if now >= self._next.get(what, 0.0):
            self._next[what] = now + every
            return True
        return False

    def step(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        if self._reconf:
            self._reconf = False
            self._new_client()
        c = self.client
        if c is None or not c.connected:
            return
        if self._forget:
            self._forget = False
            self._do_forget(c)
        sig = self._signature()
        if sig != self._sig:
            self._announce(c)
            self._sig = sig
        self._publish_states(c, now)

    def _on_connect(self, client) -> None:
        r = self._root
        client.subscribe([(f"{r}/pin/+/set", 1), (f"{r}/pin/+/level/set", 1), (f"{r}/scene/+/run", 1),
                          (f"{r}/notify", 1), (f"{r}/do", 1), (HA_STATUS, 1)])
        self._sent.clear()
        self._sig = None                     # 다리 스레드가 모두 알리고 상태를 보낸다
        self._next.clear()
        self._wake.set()

    # ── 알릴 것 ──
    def _signature(self) -> tuple:
        pins, scenes = [], []
        hub = self.hub
        if hub is not None:
            gpio = hub.gpio
            for n in gpio.names:
                sp = gpio.spec(n)
                if sp is not None:
                    pins.append((n, sp.mode, sp.title, sp.per_rev, sp.per_unit, sp.unit, gpio.is_remote(n)))
            scenes = [(n, sc.title) for n, sc in list(hub.scenes.scenes.items())]
        zeros = []
        for slot, z in self._zero_items():
            self._zero_vers[slot] = z.agent_ver or self._zero_vers.get(slot, "")
            zeros.append((slot, z.store.hostname, z.store.model, self._zero_vers[slot],
                          tuple(sorted(self._w1s.get(slot, {})))))
        return (self.lang(), self.store.discovery, tuple(pins), tuple(scenes), tuple(zeros), self.net is not None)

    def entities(self) -> list[dict]:
        """알릴 것들: [{comp, oid, name, dev(pi4|zero), avail(pi4|zero), cfg}]."""
        lang = self.lang()
        r = self._root
        out: list[dict] = []

        def add(comp, oid, name, dev="pi4", avail=None, **cfg):
            out.append({"comp": comp, "oid": oid, "name": name, "dev": dev, "avail": avail or dev,
                        "cfg": {k: v for k, v in cfg.items() if v is not None}})
        hub = self.hub
        if hub is not None:
            gpio = hub.gpio
            for name in gpio.names:
                sp = gpio.spec(name)
                if sp is None:
                    continue
                t = f"{r}/pin/{name}"
                oid, title = pin_oid(name), sp.title
                dev = zdev(zero_slot(name) or 1) if gpio.is_remote(name) else "pi4"
                if sp.mode in ("out", "buzzer"):
                    add("switch", oid, title, dev, state_topic=f"{t}/state", command_topic=f"{t}/set",
                        icon="mdi:bullhorn" if sp.mode == "buzzer" else None)
                elif sp.mode == "pwm":
                    add("light", oid, title, dev, state_topic=f"{t}/state", command_topic=f"{t}/set",
                        brightness_state_topic=f"{t}/level", brightness_command_topic=f"{t}/level/set",
                        brightness_scale=100)
                elif sp.mode == "servo":
                    add("number", oid, title, dev, state_topic=f"{t}/state", command_topic=f"{t}/set",
                        min=-90, max=90, step=1, mode="slider", unit_of_measurement="°", icon="mdi:rotate-3d-variant")
                elif sp.mode == "in":
                    add("binary_sensor", oid, title, dev, state_topic=f"{t}/state")
                elif sp.mode == "count":
                    if sp.per_rev > 0:
                        add("sensor", oid + "_rpm", f"{title} RPM", dev, state_topic=f"{t}/rpm",
                            unit_of_measurement="rpm", state_class="measurement", icon="mdi:fan")
                    else:
                        add("sensor", oid + "_hz", f"{title} Hz", dev, state_topic=f"{t}/hz",
                            unit_of_measurement="Hz", state_class="measurement", icon="mdi:pulse")
                    add("sensor", oid + "_total", KO_ZH(lang, f"{title} 합계", f"{title} 总数"), dev,
                        state_topic=f"{t}/total", state_class="total_increasing", icon="mdi:counter")
                    if sp.per_unit > 0:
                        add("sensor", oid + "_amount", f"{title} {sp.unit}".strip(), dev, state_topic=f"{t}/amount",
                            unit_of_measurement=sp.unit or None, state_class="total_increasing")
            for name, sc in list(hub.scenes.scenes.items()):
                add("button", f"scene_{name}", KO_ZH(lang, f"장면 {sc.title}", f"场景 {sc.title}"),
                    command_topic=f"{r}/scene/{name}/run", payload_press="PRESS", icon="mdi:palette")
        add("sensor", "cpu_temp", KO_ZH(lang, "CPU 온도", "CPU 温度"), state_topic=f"{r}/sensor/cpu_temp",
            device_class="temperature", unit_of_measurement="°C", state_class="measurement",
            entity_category="diagnostic")
        if self.net is not None:
            add("binary_sensor", "internet", KO_ZH(lang, "인터넷", "互联网"), state_topic=f"{r}/sensor/internet",
                device_class="connectivity", entity_category="diagnostic")
        add("notify", "notify", KO_ZH(lang, "LCD 알림", "LCD 通知"), command_topic=f"{r}/notify")
        add("text", "do", KO_ZH(lang, "동작 실행", "执行动作"), command_topic=f"{r}/do", max=MAX_TEXT,
            icon="mdi:console-line")
        add("sensor", "do_result", KO_ZH(lang, "동작 결과", "动作结果"), state_topic=f"{r}/do/result",
            entity_category="diagnostic", icon="mdi:message-reply-text")
        for slot, z in self._zero_items():
            d = zdev(slot)                   # 제로 1: "zero" (3.2까지와 같은 id·주제), 제로 2: "zero2" …
            zt = f"{r}/{d}"
            add("binary_sensor", f"{d}_link", KO_ZH(lang, "연결", "连接"), d, "pi4",
                state_topic=f"{r}/sensor/{d}_link", device_class="connectivity")
            add("sensor", f"{d}_temp", KO_ZH(lang, "CPU 온도", "CPU 温度"), d, state_topic=f"{zt}/temp",
                device_class="temperature", unit_of_measurement="°C", state_class="measurement")
            add("sensor", f"{d}_cpu", "CPU", d, state_topic=f"{zt}/cpu", unit_of_measurement="%",
                state_class="measurement", icon="mdi:cpu-64-bit")
            add("sensor", f"{d}_mem", KO_ZH(lang, "메모리", "内存"), d, state_topic=f"{zt}/mem",
                unit_of_measurement="%", state_class="measurement", icon="mdi:memory")
            add("sensor", f"{d}_wifi", "Wi-Fi", d, state_topic=f"{zt}/wifi", device_class="signal_strength",
                unit_of_measurement="dBm", state_class="measurement", entity_category="diagnostic")
            add("binary_sensor", f"{d}_undervolt", KO_ZH(lang, "전압 부족", "电压不足"), d,
                state_topic=f"{zt}/undervolt", device_class="problem", entity_category="diagnostic")
            pre = "" if slot <= 1 else f"{d}_"
            for wid in sorted(self._w1s.get(slot, {})):
                add("sensor", pre + w1_oid(wid), f"1-Wire {wid[-6:]}", d, state_topic=f"{zt}/w1/{wid}",
                    device_class="temperature", unit_of_measurement="°C", state_class="measurement")
        return out

    def config_topic(self, e: dict) -> str:
        return f"{DISCOVERY}/{e['comp']}/soundclock_{self._node}/{e['oid']}/config"

    def _device(self, which: str) -> dict:
        pi = {"identifiers": [f"soundclock_{self._node}"], "name": f"SOUND CLOCK {self.hostname}"[:60],
              "manufacturer": "SOUND CLOCK", "model": "Raspberry Pi 4", "sw_version": __version__}
        slot = zdev_slot(which)
        z = self.zeros.link(slot) if slot and self.zeros is not None else None
        if z is None:
            return pi
        zs = z.store
        name = "SOUND CLOCK Zero" + ("" if slot <= 1 else f" {slot}")
        d = {"identifiers": [f"soundclock_{self._node}_{zdev(slot)}"],
             "name": f"{name} {zs.hostname}".strip()[:60], "manufacturer": "SOUND CLOCK",
             "model": (zs.model or "Raspberry Pi Zero 2 W")[:60], "via_device": f"soundclock_{self._node}"}
        if self._zero_vers.get(slot):
            d["sw_version"] = self._zero_vers[slot]
        return d

    def config(self, e: dict) -> dict:
        r = self._root
        cfg = {"name": e["name"], "unique_id": f"soundclock_{self._node}_{e['oid']}",
               "device": self._device(e["dev"]), "origin": {"name": "SOUND CLOCK", "sw_version": __version__}}
        if zdev_slot(e["avail"]):
            cfg["availability"] = [{"topic": f"{r}/status"}, {"topic": f"{r}/{e['avail']}/status"}]
            cfg["availability_mode"] = "all"
        else:
            cfg["availability_topic"] = f"{r}/status"
        cfg.update(e["cfg"])
        return cfg

    def _announce(self, c) -> None:
        r = self._root
        c.publish(f"{r}/status", "online", retain=True)
        ents = self.entities()
        topics: list[str] = []
        if self.store.discovery:
            for e in ents:
                t = self.config_topic(e)
                c.publish(t, json.dumps(self.config(e), ensure_ascii=False, separators=(",", ":")), retain=True)
                topics.append(t)
        keep = set(topics)
        hold_w1 = self.store.discovery and bool(self._zero_items())
        old = list(self.store.published)
        held = [t for t in old if t not in keep and hold_w1 and "w1_" in t]    # 제로가 잠깐 없을 뿐일 수 있다
        for t in old:
            if t not in keep and t not in held:
                c.publish(t, "", retain=True)                                   # HA에서 지운다
        new = topics + held
        if new != old:
            self.store.published = new
            try:
                self.store.save()
            except OSError as e:
                log.warning("MQTT 설정을 저장하지 못했어요: %s", e)
        self.announced = ents
        self.announced_at = self.wall()
        self._sent.clear()                   # 상태도 모두 다시

    def _do_forget(self, c) -> None:
        for t in self.store.published:
            c.publish(t, "", retain=True)
        self.store.published = []
        self.store.update(discovery=False)
        self._sig = None

    # ── 상태 보내기 ──
    def _put(self, c, topic: str, value, retain: bool = True) -> None:
        v = str(value)
        if self._sent.get(topic) != v and c.publish(topic, v, retain=retain):
            self._sent[topic] = v

    def _cpu_temp(self):
        hub = self.hub
        t = getattr(getattr(hub, "fan", None), "temp", None) if hub is not None else None
        if t is None:
            if self.read_temp is None:
                from ..gpio.fan import read_cpu_temp
                self.read_temp = read_cpu_temp
            t = self.read_temp()
        return t

    def _publish_states(self, c, now: float) -> None:
        r = self._root
        hub = self.hub
        counts = self._due("count", now, COUNT_S)
        if hub is not None:
            gpio = hub.gpio
            for name in gpio.names:
                sp = gpio.spec(name)
                if sp is None:
                    continue
                t = f"{r}/pin/{name}"
                try:
                    if sp.mode in ("out", "buzzer", "in"):
                        self._put(c, f"{t}/state", on_off(gpio.is_on(name)))
                    elif sp.mode == "pwm":
                        on = gpio.is_on(name)
                        self._put(c, f"{t}/state", on_off(on))
                        if on:
                            self._put(c, f"{t}/level", round(gpio.level(name) * 100))
                    elif sp.mode == "servo":
                        val = gpio.state_value(name)
                        self._put(c, f"{t}/state", "None" if val == "off" else val.replace("deg", ""))
                    elif sp.mode == "count" and counts:
                        hz, _avg, total = gpio.pulse_info(name)
                        if sp.per_rev > 0:
                            self._put(c, f"{t}/rpm", round(hz * 60.0 / sp.per_rev))
                        else:
                            self._put(c, f"{t}/hz", f"{hz:.1f}")
                        self._put(c, f"{t}/total", int(total))
                        if sp.per_unit > 0:
                            self._put(c, f"{t}/amount", f"{total / sp.per_unit:.3f}")
                except (KeyError, AttributeError):
                    continue                 # 핀이 막 사라졌다 (설정을 바꾸는 중)
        temp = self._cpu_temp()
        if isinstance(temp, (int, float)):
            self._put(c, f"{r}/sensor/cpu_temp", half(temp))
        if self.net is not None:
            self._put(c, f"{r}/sensor/internet", on_off(self.net.online))
        self._publish_zero(c, now)

    def _publish_zero(self, c, now: float) -> None:
        for slot, z in self._zero_items():
            self._publish_one_zero(c, now, slot, z)

    def _publish_one_zero(self, c, now: float, slot: int, z) -> None:
        r = self._root
        d = zdev(slot)
        zt = f"{r}/{d}"
        self._put(c, f"{r}/sensor/{d}_link", on_off(z.online))
        self._put(c, f"{zt}/status", "online" if z.online else "offline")
        if not z.online:
            return
        if self._due(d, now, ZERO_S):
            st = z.status if isinstance(z.status, dict) else {}
            temp, cpu, mem = st.get("temp"), st.get("cpu"), st.get("mem")
            if isinstance(temp, (int, float)):
                self._put(c, f"{zt}/temp", half(temp))
            if isinstance(cpu, (int, float)):
                self._put(c, f"{zt}/cpu", round(cpu))
            if isinstance(mem, list) and len(mem) == 2 and mem[1]:
                self._put(c, f"{zt}/mem", round(mem[0] * 100 / mem[1]))
            wifi = st.get("wifi")
            if isinstance(wifi, dict) and isinstance(wifi.get("dbm"), (int, float)):
                self._put(c, f"{zt}/wifi", int(wifi["dbm"]))
            thr = st.get("throttled")
            if isinstance(thr, int):
                self._put(c, f"{zt}/undervolt", on_off(thr & 0x1))
        for wid, temp in list(self._w1s.get(slot, {}).items()):
            if isinstance(temp, (int, float)):
                self._put(c, f"{zt}/w1/{wid}", f"{temp:.1f}")
        if slot not in self._w1_busy and self._due(("w1" if slot <= 1 else f"w1_{d}"), now, W1_S):
            self._w1_busy.add(slot)
            threading.Thread(target=self._read_w1, args=(slot, z), name="soundclock-mqtt-w1", daemon=True).start()

    def _read_w1(self, slot: int = 1, z=None) -> None:
        z = z if z is not None else self.zero
        try:
            ok, data = z.request("onewire", 10.0)
            if ok and isinstance(data, list):
                found = {}
                for d in data[:16]:
                    if isinstance(d, dict) and isinstance(d.get("id"), str) and re.match(r"^[0-9a-f]{2}-[0-9a-f]{6,16}$",
                                                                                          d["id"]):
                        found[d["id"]] = d.get("c")
                if found:
                    self._w1s = {**self._w1s, slot: {**self._w1s.get(slot, {}), **found}}
                    self._wake.set()
        except Exception:
            log.debug("1-Wire 읽기 실패", exc_info=True)
        finally:
            self._w1_busy.discard(slot)

    # ── 명령 (MQTT 스레드) ──
    def _post(self, fn) -> bool:
        """fn(now)를 GPIO 서비스 스레드에서. GPIO가 없으면 여기서 바로."""
        hub = self.hub
        if hub is not None and hasattr(hub, "post"):
            hub.post(fn)
            return True
        fn(self.clock())
        return False

    def _on_message(self, topic: str, payload: bytes, retain: bool = False) -> None:
        text = payload.decode("utf-8", "replace").strip()[:MAX_TEXT]
        if topic == HA_STATUS:
            if text == "online":                 # HA가 다시 켜졌다 → 모두 다시 알린다
                self.resend()
            return
        r = self._root
        if retain or not topic.startswith(r + "/"):
            return                               # 남아 있던 옛 명령은 따르지 않는다
        rest = topic[len(r) + 1:]
        parts = rest.split("/")
        if parts[0] == "pin" and len(parts) in (3, 4) and parts[-1] == "set" and \
                (len(parts) == 3 or parts[2] == "level"):
            kind = "pin"
        elif parts[0] == "scene" and len(parts) == 3 and parts[2] == "run":
            kind = "scene"
        elif rest in ("notify", "do"):
            kind = rest
        else:
            return
        self.commands += 1
        seq = self.commands
        self.last_cmd = (self.wall(), rest, text, "…", seq)
        hub = self.hub
        if kind == "pin":
            self._report(self._pin_cmd(parts[1], text, level=len(parts) == 4), rest, seq)
        elif kind == "scene":
            name = parts[1]
            if hub is None:
                self._report("GPIO가 없어요", rest, seq)
            else:
                self._post(lambda now: self._report(hub.scenes.run(name, "mqtt", now), rest, seq))
        elif kind == "notify":
            title, body = "Home Assistant", text
            if text.startswith("{"):
                try:
                    d = json.loads(text)
                    if isinstance(d, dict):
                        title = str(d.get("title") or title)[:40]
                        body = str(d.get("message") or "")[:MAX_TEXT]
                except ValueError:
                    pass
            self._post(lambda now: self.notify(title, body))
            self._report(None, rest, seq)
        else:
            self._post(lambda now: self._do(text, now, seq))

    def _pin_cmd(self, name: str, text: str, level: bool = False) -> str | None:
        hub = self.hub
        if hub is None:
            return "GPIO가 없어요"
        sp = hub.gpio.spec(name)
        if sp is None:
            return f"'{name}' 핀이 없어요"
        if not sp.is_output:
            return "입력 핀은 바꿀 수 없어요"
        if level and sp.mode != "pwm":
            return "밝기는 PWM 핀만 돼요"
        value = parse_pin_cmd(sp.mode, text, level)
        if value is None:
            return f"모르는 값이에요: {text[:20]}"
        err = hub.gpio.set(name, value, "mqtt", self.clock())
        self._wake.set()                          # 바뀐 상태를 바로 보낸다
        if err:
            log.info("MQTT 핀 명령 %s=%s: %s", name, text, err)
        return err

    def _report(self, err, what: str, seq: int) -> None:
        """명령의 결과를 남긴다 (그새 다른 명령이 왔으면 그것은 두고)."""
        if err:
            log.info("MQTT %s: %s", what, err)
        last = self.last_cmd
        if last is not None and last[4] == seq:
            self.last_cmd = last[:3] + (err or "ok", seq)

    def _do(self, text: str, now: float, seq: int = 0) -> None:
        hub = self.hub
        if hub is None:
            err = "GPIO가 없어요"
        else:
            err = hub.actions.run(text, "mqtt", now)          # run:은 받지 않는다 (allow_run 없음)
        self._report(err, "do", seq)
        c = self.client
        if c is not None:
            c.publish(f"{self._root}/do/result", err or "ok")
