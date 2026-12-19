"""하드웨어 없이 제로·네트워크 화면을 보이기 위한 가짜 (갤러리·시험용).

DemoZero: 진짜 ZeroLink에서 연결 스레드만 빼고, 제로에 묻는 요청에는 정해 둔 답을 준다.
demo_net(): 네트워크 감시(NetMonitor)에 랜선·Wi-Fi·제로 USB·USB 장치·블루투스를 채워 둔다.
"""
from __future__ import annotations

import time
from collections import deque

from .net.bt import BtDev
from .net.monitor import NetEvent, NetMonitor
from .net.sysnet import Iface
from .net.usb import Disk, Part, UsbDev
from .zero.discover import Found, Route
from .zero.fleet import ZeroFleet
from .zero.link import NOT_ONLINE, ZeroLink
from .zero.perf import point as perf_point

ZERO_ID = "a1b2c3d4e5f60718"
ZERO_TOKEN = "ab" * 32
ZERO2_ID = "b2c3d4e5f6071829"            # 데모 제로 2 (제로 여러 대, 3.3)
ZERO2_TOKEN = "cd" * 32


def zero_pinctrl_text(levels: dict[int, bool] | None = None) -> str:
    levels = levels or {}
    lines = []
    for g in range(28):
        func = "op" if g in (6, 16, 26) else ("a0" if g in (2, 3) else "ip")
        hi = "hi" if levels.get(g, g in (2, 3)) else "lo"
        lines.append(f"{g:2d}: {func}    pu | {hi} // GPIO{g} = {'output' if func == 'op' else 'input'}")
    return "\n".join(lines)


DEMO_ADMIN_OPS = ("job_start", "job_poll", "job_cancel", "job_list", "apt_search", "apt_upgradable", "pip_list",
                  "svc_list", "svc_info", "svc_do", "logs", "ssh_info", "ssh_set", "ssh_key_add", "ssh_key_del", "ls",
                  "file_get", "file_put", "update_begin", "update_chunk", "update_commit", "camera", "speed", "about")
DEMO_CAPS = ["sign", "jobs", "pkg", "svc", "logs", "ssh", "files", "update", "camera", "speed", "about", "perf"]
APT_LINES = ["$ apt-get update", "Hit:1 http://deb.debian.org/debian trixie InRelease",
             "Get:2 http://archive.raspberrypi.com/debian trixie InRelease [55.0 kB]", "Fetched 55.0 kB in 1s (48.2 kB/s)",
             "Reading package lists...", "$ apt-get install htop", "Reading package lists...",
             "Building dependency tree...", "The following NEW packages will be installed:", "  htop",
             "Need to get 152 kB of archives.", "Get:1 http://deb.debian.org/debian trixie/main arm64 htop arm64 3.4.1-4 "
             "[152 kB]", "Selecting previously unselected package htop.", "Unpacking htop (3.4.1-4) ...",
             "Setting up htop (3.4.1-4) ...", "Processing triggers for man-db (2.13.0-1) ..."]


def demo_jpeg(w: int = 272, h: int = 204) -> bytes:
    """갤러리·시험용 카메라 사진 (하늘·땅·해)."""
    import io

    import numpy as np
    from PIL import Image
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(0, 1, w)[None, :]
    sky = np.stack([40 + 60 * y + 0 * x, 90 + 100 * y + 0 * x, 200 - 40 * y + 0 * x], -1)
    ground = np.stack([60 + 40 * x + 0 * y, 120 + 30 * x + 0 * y, 50 + 0 * x + 0 * y], -1)
    img = np.where((y > 0.62)[..., None], ground, sky)
    sun = (x - 0.72) ** 2 * 1.8 + (y - 0.28) ** 2 < 0.012
    img[sun] = (255, 220, 120)
    out = io.BytesIO()
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(out, "JPEG", quality=80)
    return out.getvalue()


class DemoJobs:
    """가짜 제로 작업: 시작하면 바로 출력이 다 있고, finish()로 끝낸다."""

    def __init__(self):
        self.jobs: dict = {}
        self.cancelled: list = []

    def start(self, kind="", action="", pkgs=None, cmd="", **kw):
        jid = f"j{len(self.jobs) + 1}"
        names = " ".join(pkgs or [])
        if kind == "sh":
            title = str(kw.get("title") or "").strip()[:40] or str(cmd)[:40]
            if "MQTT" in title:                       # 브로커 만들기 (iot.broker.SETUP_SCRIPT)
                lines = ["$ " + str(cmd), "→ mosquitto 설치", "Reading package lists...",
                         "Setting up mosquitto (2.0.21-1) ...", "→ 사용자 만들기 (soundclock)",
                         "→ 설정 쓰기 (/etc/mosquitto/conf.d/soundclock.conf)", "→ 다시 시작"]
            else:
                lines = ["$ " + str(cmd), "Filesystem      Size  Used Avail Use% Mounted on",
                         "/dev/mmcblk0p2   29G  5.1G   23G  19% /"]
        elif kind == "pip":
            title, lines = "pip " + names, ["$ pip install " + names, f"Collecting {names}", f"Successfully installed {names}"]
        else:
            title = {"install": "설치 " + names, "remove": "지우기 " + names, "upgrade": "시스템 업그레이드",
                     "update": "apt update", "autoremove": "안 쓰는 패키지 정리", "fix": "설치 고치기"}.get(action, action)
            lines = list(APT_LINES)
        self.jobs[jid] = {"jid": jid, "kind": kind, "title": title, "state": "running", "code": None,
                          "lines": [[i + 1, t] for i, t in enumerate(lines)], "progress": 0.62,
                          "phase": "Unpacking htop (3.4.1-4)" if kind == "apt" else "", "secs": 23}
        return True, {"jid": jid, "title": title}

    def finish(self, jid: str = "", state: str = "done", code: int = 0) -> None:
        for j in self.jobs.values():
            if not jid or j["jid"] == jid:
                j.update(state=state, code=code, progress=1.0 if state == "done" else j["progress"])

    def poll(self, jid="", since=0):
        j = self.jobs.get(jid)
        if j is None:
            return False, "그 작업이 없어요 (에이전트가 다시 시작했나요?)"
        new = [x for x in j["lines"] if x[0] > int(since or 0)]
        return True, {**{k: j[k] for k in ("jid", "kind", "title", "state", "code", "progress", "phase", "secs")},
                      "lines": new, "next": new[-1][0] if new else int(since or 0), "more": False}

    def cancel(self, jid=""):
        self.cancelled.append(jid)
        self.finish(jid, "cancelled", -15)
        return True, {"jid": jid, "state": "cancelled"}

    def list(self):
        return True, {"jobs": [{**{k: j[k] for k in ("jid", "kind", "title", "state", "code", "progress", "secs")},
                                "tail": [t for _, t in j["lines"][-2:]]} for j in reversed(list(self.jobs.values()))]}


def demo_admin_replies(jobs: DemoJobs) -> dict:
    import base64
    picks_installed = {"htop": "3.4.1-4", "git": "1:2.47.2-0.1", "i2c-tools": "4.4-2", "python3-smbus": "4.4-2",
                       "python3-serial": "3.5-2", "python3-venv": "3.13.5-1", "rpicam-apps": "1.7.0-1"}

    def apt_search(q=None, names=None):
        if names is not None:
            return True, {"items": [[n, "", picks_installed.get(n, "")] for n in names], "total": len(names)}
        items = [["mosquitto", "MQTT version 5.0/3.1.1/3.1 compatible message broker", ""],
                 ["mosquitto-clients", "Mosquitto command line MQTT clients", ""],
                 ["python3-paho-mqtt", "MQTT client class (Python 3)", "2.1.0-1"],
                 ["mqtt-cli", "command line MQTT client", ""]]
        return True, {"items": items, "total": 4}

    def svc_info(unit=""):
        return True, {"unit": unit, "desc": "OpenBSD Secure Shell server", "active": "active", "sub": "running",
                      "enabled": "enabled", "pid": "612", "since": "Sun 2026-12-13 09:12:44 KST", "mem": 6 << 20,
                      "restarts": "0", "path": f"/usr/lib/systemd/system/{unit}",
                      "protected": unit == "soundclock-zero.service",
                      "log": ["2026-12-13T09:12:44+09:00 zero2w sshd[612]: Server listening on 0.0.0.0 port 22.",
                              "2026-12-13T10:02:11+09:00 zero2w sshd[901]: Accepted publickey for pi from "
                              "10.12.194.5 port 51544 ssh2: ED25519 SHA256:abc"]}

    def file_get(path="", offset=0, n=32768):
        text = ("# SOUND CLOCK 제로 메모\nGPIO17 = 버튼\nGPIO27 = LED\n" * 4).encode()
        return True, {"path": path, "size": len(text), "offset": 0, "data": base64.b64encode(text).decode(),
                      "eof": True}

    def camera(w=320, h=240):
        if w > 400:
            return True, {"path": "/tmp/soundclock-zero-cam.jpg", "size": 812345, "w": w, "h": h}
        return True, {"path": "/tmp/soundclock-zero-cam.jpg", "size": 9000, "w": w, "h": h,
                      "data": base64.b64encode(demo_jpeg(w, h)).decode()}

    def file_put(path="", offset=0, data="", final=False, sha="", mode=None):
        got = int(offset or 0) + len(base64.b64decode(str(data or "")))
        return True, ({"path": path, "size": got, "done": True} if final else {"path": path, "got": got, "done": False})

    def update_chunk(offset=0, data=""):
        return True, {"got": int(offset or 0) + len(base64.b64decode(str(data or "")))}

    return {
        "file_put": file_put,
        "update_begin": (True, {"chunk": 32768, "from": "2.0"}),
        "update_chunk": update_chunk,
        "update_commit": (True, {"from": "2.0", "to": "2.0"}),
        "job_start": jobs.start, "job_poll": jobs.poll, "job_cancel": jobs.cancel, "job_list": jobs.list,
        "apt_search": apt_search,
        "apt_upgradable": (True, {"count": 12, "names": ["bluez", "curl", "libcurl4t64", "openssh-server"],
                                  "old": False}),
        "pip_list": (True, {"venv": True, "path": "/home/pi/.local/share/soundclock-zero/venv",
                            "items": [["paho-mqtt", "2.1.0"], ["smbus2", "0.5.1"], ["adafruit-blinka", "8.47.0"]]}),
        "svc_list": (True, {"units": [["hciuart.service", "failed", "failed", "enabled", "Configure Bluetooth Modems"],
                                      ["ssh.service", "active", "running", "enabled", "OpenBSD Secure Shell server"],
                                      ["soundclock-zero.service", "active", "running", "enabled", "SOUND CLOCK Zero agent"],
                                      ["NetworkManager.service", "active", "running", "enabled", "Network Manager"],
                                      ["mosquitto.service", "active", "running", "enabled", "Mosquitto MQTT Broker"],
                                      ["cron.service", "active", "running", "enabled", "Regular background program"],
                                      ["bluetooth.service", "inactive", "dead", "enabled", "Bluetooth service"],
                                      ["nginx.service", "inactive", "dead", "disabled", ""]], "failed": 1}),
        "svc_info": svc_info,
        "svc_do": lambda unit="", action="": svc_info(unit),
        "logs": lambda what="warn", n=80, unit="": (True, {"what": what, "lines": [
            "2026-12-13T09:12:40+09:00 zero2w kernel: Under-voltage detected! (0x00050005)",
            "2026-12-13T09:12:47+09:00 zero2w systemd[1]: hciuart.service: Failed with result 'exit-code'.",
            "2026-12-13T09:13:02+09:00 zero2w soundclock-zero[640]: WARNING 서명이 맞지 않는 요청을 버렸어요: ping (10.12.194.5)",
            "2026-12-13T10:02:11+09:00 zero2w sshd[901]: Accepted publickey for pi from 10.12.194.5 port 51544 ssh2"]}),
        "ssh_info": (True, {"active": True, "enabled": True, "state": "active",
                            "host_fp": "SHA256:Qk5n7c0hQ0e1ZxS3bT9mWf2pJr4vL8yUaN6dKcE1o2M (ED25519)", "pw": True,
                            "keys": [{"type": "ssh-ed25519", "comment": "soundclock@pi4",
                                      "fp": "SHA256:7Yb2Kp9sXn3QmV0aLr5tWc8dHf1jGu4eZi6oNk2Bq3A"}],
                            "logins": [{"t": "2026-12-13T09:58:03", "ok": False, "how": "password", "user": "admin",
                                        "from": "192.168.0.77"},
                                       {"t": "2026-12-13T10:02:11", "ok": True, "how": "publickey", "user": "pi",
                                        "from": "10.12.194.5"}],
                            "failed": 1, "user": "pi"}),
        "ssh_set": lambda **kw: (True, {"active": kw.get("on", True), "enabled": True, "pw": kw.get("pw", True),
                                        "keys": [], "logins": [], "failed": 0, "user": "pi", "host_fp": ""}),
        "ssh_key_add": lambda key="": (True, {"added": True, "fp": "SHA256:new", "keys": [
            {"type": "ssh-ed25519", "comment": "soundclock@pi4", "fp": "SHA256:new"}]}),
        "ssh_key_del": lambda fp="": (True, {"removed": 1, "keys": []}),
        "ls": lambda path="~": (True, {"path": "/home/pi" if path in ("~", "") else path, "total": 4, "items": [
            ["projects", True, 0, 1765600000], ["sensors.py", False, 2380, 1765600000],
            ["notes.txt", False, 120, 1765600000], ["photo.jpg", False, 812345, 1765600000]]}),
        "file_get": file_get,
        "camera": camera,
        "about": (True, {"ver": "2.0", "os": "Debian GNU/Linux 13 (trixie)", "kernel": "6.12.47+rpt-rpi-v8",
                         "py": "3.13.5", "disk": [31 << 30, 23 << 30], "rr": True, "sudo": True, "admin": True,
                         "venv": True, "jobs": 0, "caps": DEMO_CAPS, "sha": ""}),
        "speed": lambda down=0, up="": (True, {"down": base64.b64encode(bytes(int(down or 0))).decode(),
                                               "up": len(str(up or ""))}),
    }


def demo_replies() -> dict:
    def wifi_connect(ssid="", password=None):
        if password == "wrongpass":
            return False, "Error: Connection activation failed: Secrets were required, but not provided."
        return True, {"state": "testing", "ssid": ssid, "left": 120}
    return {
        "pinctrl": (True, {"text": zero_pinctrl_text({6: True, 26: False})}),
        "i2c_scan": (True, {"found": [0x3C, 0x76], "busy": [0x68]}),
        "onewire": (True, [{"id": "28-0316a2794bff", "c": 21.44}, {"id": "28-0416b1d2c3ff", "c": 4.06}]),
        "net": (True, {"ifs": [{"if": "usb0", "up": True, "mac": "02:12:34:56:78:9a", "addrs": ["10.12.194.1/28"],
                                "conn": "usb-gadget-shared", "state": "connected", "type": "bridge", "gadget": "shared"},
                               {"if": "wlan0", "up": True, "mac": "b8:27:eb:11:22:33", "addrs": ["192.168.0.42/24"],
                                "conn": "preconfigured", "state": "connected", "type": "wifi"}],
                       "routes": [{"dev": "wlan0", "via": "192.168.0.1"}],
                       "wifi": {"ssid": "HomeWiFi", "signal": 72, "chan": "6", "security": "WPA2"}, "nm": True}),
        "wifi_scan": (True, [{"ssid": "HomeWiFi", "signal": 72, "security": "WPA2", "chan": "6", "in_use": True},
                             {"ssid": "Office-5G", "signal": 58, "security": "WPA2 WPA3", "chan": "36", "in_use": False},
                             {"ssid": "Cafe Free", "signal": 31, "security": "", "chan": "11", "in_use": False}]),
        "wifi_connect": wifi_connect,
        "power": (True, {"what": "reboot"}),
        "unpair": (True, {}),
    }


def _wave(i: int, period: float, phase: float = 0.0) -> float:
    import math
    return 0.5 + 0.5 * math.sin(i * 2 * math.pi / period + phase)


def demo_perf(busy: float, i: int) -> dict:
    """에이전트 2.1의 perf 모양 (코어 4개가 다르게 움직인다)."""
    cores = [round(min(100.0, 3 + busy * 70 * _wave(i, 37, k * 1.7) + 9 * _wave(i, 11, k) + (k == 0) * 6), 1)
             for k in range(4)]
    return {"cores": cores, "mhz": 600 + int(400 * _wave(i, 29)), "max_mhz": 1000,
            "mem": {"total": 427, "avail": 299 - int(busy * 120), "cached": 141, "swap": [12, 99]},
            "disk": {"total": 29.1, "used": 6.4, "r": int(9000 * _wave(i, 17) * (0.3 + busy)),
                     "w": int(42000 * _wave(i, 23, 1.0) ** 6 * (0.2 + busy)), "busy": round(4 + 30 * busy * _wave(i, 23), 1),
                     "dev": "mmcblk0"},
            "net": {"wlan0": [int(2400 + 90000 * busy * _wave(i, 41)), int(1100 + 30000 * busy * _wave(i, 41, 2))],
                    "usb0": [int(800 + 1500 * _wave(i, 7)), int(1500 + 2600 * _wave(i, 9))]},
            "procs": 118 + int(busy * 20), "threads": 164 + int(busy * 40)}


def demo_status(busy: float, i: int, detail: bool = True) -> dict:
    perf = demo_perf(busy, i)
    cpu = round(sum(perf["cores"]) / 4, 1)
    st = {"cpu": cpu, "mem": [427 - perf["mem"]["avail"], 427],
          "temp": round(46.0 + busy * 12 + cpu * 0.08 + (i % 23) * 0.05, 1)}
    if detail:
        st["perf"] = perf
    return st


class DemoZero(ZeroLink):
    """연결 스레드 없이 "붙어 있는" 제로. requests·sent·kicks로 무엇을 했는지 볼 수 있다."""

    def __init__(self, store, online: bool = True, paired: bool = True, clock=time.monotonic, wall=time.time,
                 found: list | None = None, zid: str = ZERO_ID, host: str = "zero2w", token: str = ZERO_TOKEN,
                 route: Route | None = None, lan_ip: str = "192.168.0.42", busy: float = 0.0):
        super().__init__(store, name="pi4", run=lambda argv, timeout=10.0: (127, "", ""),
                         probe=lambda **kw: list(self.demo_found), ifaces=lambda: [], clock=clock, wall=wall)
        self.jobs = DemoJobs()
        self.replies = demo_replies()
        self.replies.update(demo_admin_replies(self.jobs))
        self.agent = "2.1"                    # "1.0"이면 예전 에이전트처럼 (관리 기능 없음), "2.0"이면 성능 자세히 없음
        self.admin_on = True
        self.requests: list = []
        self.sent: list = []
        self.kicks = 0
        self.demo_id, self.demo_host, self.demo_lan = zid, host, lan_ip
        self.demo_route = route or Route("10.12.194.1", 0, "usb0", "usb")
        self.busy = busy                      # 성능 그래프를 얼마나 바쁘게 (0~1, 갤러리용)
        self.demo_found = found if found is not None else [
            Found(zid, host, "Raspberry Pi Zero 2 W Rev 1.0", True, 47811, "1.0",
                  [self.demo_route, Route(lan_ip, 0, "wlan0", "wifi")])]
        if paired:
            store.set_pair(zid, token, host, "Raspberry Pi Zero 2 W Rev 1.0", 47811,
                           "" if self.demo_route.v6 else self.demo_route.ip)
        self.set_online(online)

    def set_online(self, online: bool) -> None:
        self.online = online
        self.since = self.clock()
        if online:
            self.route = self.demo_route
            self.hello = {"host": self.demo_host, "model": "Raspberry Pi Zero 2 W Rev 1.0", "gpio": True,
                          "ver": self.agent, "id": self.demo_id}
            if self.agent != "1.0":
                caps = [c for c in DEMO_CAPS if c != "perf" or self.agent >= "2.1"]
                self.hello.update(caps=caps, admin=self.admin_on)
            b = self.busy
            self.status = {"temp": round(47.2 + b * 12, 1), "cpu": round(6.5 + b * 50, 1),
                           "mem": [128 + int(b * 120), 427], "up": 9240, "load": round(0.12 + b * 1.5, 2),
                           "throttled": 0x50000, "gpio": True,
                           "ips": {"usb0": "10.12.194.1"},
                           "wifi": {"if": "wlan0", "q": 52, "dbm": -58, "ssid": "HomeWiFi"}}
            if self.agent >= "2.1":
                self.status["perf"] = demo_perf(b, 149)
            self.latency_ms = 3.2
            now = self.wall()
            self.temps = deque(((now - (150 - i) * 2, 46.0 + b * 12 + (i % 23) * 0.12 + (i // 50) * 0.6)
                                for i in range(150)), maxlen=150)
            self.perf = deque(((now - (150 - i) * 2, perf_point(demo_status(b, i, self.agent >= "2.1")))
                               for i in range(150)), maxlen=150)
            self.problem = ""
        else:
            self.route = None
            self.latency_ms = None
            self.problem = "닿지 않아요"

    # 연결 스레드가 없으니 보내기·요청을 바로 처리한다
    def start(self) -> None:
        pass

    def kick(self) -> None:
        self.kicks += 1

    def send(self, msg: dict) -> bool:
        self.sent.append(msg)
        return self.online

    def set_agent(self, ver: str = "2.0", admin: bool = True) -> None:
        """붙어 있는 에이전트를 바꾼다 ("1.0" = 관리 기능 없는 예전 것)."""
        self.agent, self.admin_on = ver, admin
        self.set_online(self.online)

    def request(self, op: str, timeout: float = 10.0, **args) -> tuple:
        self.requests.append((op, args))
        if not self.online:
            return False, NOT_ONLINE
        if self.agent == "1.0" and op in DEMO_ADMIN_OPS:
            return False, "모르는 명령"
        r = self.replies.get(op)
        if callable(r):
            return r(**args)
        return r if r is not None else (False, "모르는 명령")

    def pair(self, found, code: str, route=None) -> tuple:
        other = self.taken(found.id) if self.taken is not None else 0
        if other:
            from .zero.names import josa
            return False, f"이 제로는 이미 제로 {other}{josa(other, '이에요', '예요')}"
        if code != "123456":
            return False, "코드가 달라요 (남은 기회 4번)"
        self.store.set_pair(found.id, ZERO_TOKEN, found.host, found.model, found.port, "10.12.194.1")
        self.denied = False
        self.kick()
        return True, "짝을 맺었어요"


def demo_fleet(folder, count: int = 2, clock=time.monotonic, wall=time.time, online2: bool = True,
               paired2: bool = True) -> ZeroFleet:
    """제로 두 대 (갤러리·시험): 제로 1은 USB(IPv4), 제로 2는 USB 두 번째 포트(IPv6 링크 로컬)."""
    from pathlib import Path
    from .zero.fleet import slot_path
    from .zero.store import PairStore
    base = Path(folder) / "zero.json"
    z1 = DemoZero(PairStore(slot_path(1, base)), clock=clock, wall=wall, busy=0.3)
    z2 = DemoZero(PairStore(slot_path(2, base)), online=online2, paired=paired2, clock=clock, wall=wall,
                  zid=ZERO2_ID, host="zero2w-b", token=ZERO2_TOKEN,
                  route=Route("fe80::2c3d:4eff:fe5f:6071", 5, "usb1", "usb"), lan_ip="192.168.0.43", busy=0.6)
    found = z1.demo_found + z2.demo_found
    z1.demo_found = z2.demo_found = found
    return ZeroFleet({1: z1, 2: z2}, count=count,
                     factory=lambda slot: DemoZero(PairStore(slot_path(slot, base)), online=False, paired=False,
                                                   clock=clock, wall=wall, zid=f"c{slot}d4e5f607182930"[:16],
                                                   host=f"zero{slot}"))


def demo_net(clock=time.monotonic, wall=time.time, hijack: bool = False) -> NetMonitor:
    """랜선(eth0) · Wi-Fi(wlan0) · 제로 USB(usb0), USB 장치 3개, 블루투스 기기 2개."""
    calls: list = []

    def run(argv, timeout=10.0):
        calls.append(list(argv))
        if argv[:2] == ["nmcli", "radio"]:
            return 0, "enabled\n", ""
        if argv[:4] == ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,CHAN"]:
            return 0, "*:HomeWiFi:72:WPA2:6\n:Office-5G:58:WPA2 WPA3:36\n:Cafe Free:31::11\n", ""
        if argv[:5] == ["nmcli", "-t", "-f", "NAME,TYPE", "connection"]:
            return 0, "HomeWiFi:802-11-wireless\nWired connection 1:802-3-ethernet\n", ""
        if "show" in argv and "device" in argv:
            dev = argv[-1]
            if dev == "usb0":
                return 0, "GENERAL.CONNECTION:Wired connection 2\nIP4.GATEWAY:\n", ""
            conn = "HomeWiFi" if dev == "wlan0" else "Wired connection 1"
            return 0, f"GENERAL.CONNECTION:{conn}\nIP4.GATEWAY:192.168.0.1\nIP4.DNS[1]:192.168.0.1\n", ""
        if "connect" in argv or "disconnect" in argv or argv[:3] == ["nmcli", "connection", "up"]:
            return 0, "Device 'eth0' successfully activated.\n", ""
        if argv[:1] == ["udisksctl"]:
            return 0, "Unmounted /dev/sda1.\n", ""
        return 0, "", ""

    net = NetMonitor(run=run, clock=clock)
    net.calls = calls
    net.ifaces = [
        Iface("lo", 1, "loop", True, True, v4=[("127.0.0.1", 8, "")]),
        Iface("eth0", 2, "lan", True, True, "dc:a6:32:01:02:03", "bcmgenet", "", [("192.168.0.10", 24, "192.168.0.255")],
              [], 1000),
        Iface("wlan0", 3, "wifi", True, True, "dc:a6:32:01:02:04", "brcmfmac", "", [("192.168.0.11", 24, "")]),
        Iface("usb0", 4, "usb", True, True, "02:12:34:56:78:9b", "cdc_ether", "", [("10.12.194.5", 28, "")]),
    ]
    net.routes = [{"dev": "eth0", "gateway": "192.168.0.1", "metric": 100},
                  {"dev": "wlan0", "gateway": "192.168.0.1", "metric": 600}]
    if hijack:
        net.routes.insert(0, {"dev": "usb0", "gateway": "10.12.194.1", "metric": 50})
        net.hijack = {"dev": "usb0", "via": "10.12.194.1", "other": "eth0", "zero": True}
    net.nmdev = {"eth0": {"type": "ethernet", "state": "connected", "conn": "Wired connection 1"},
                 "wlan0": {"type": "wifi", "state": "connected", "conn": "HomeWiFi"},
                 "usb0": {"type": "ethernet", "state": "connected", "conn": "Wired connection 2"}}
    net.ssid = "HomeWiFi"
    net.signal = {"wlan0": (52, -58)}
    net.online = True
    net.connectivity = "full"
    gb = 1 << 30
    disk = Disk("/dev/sda", 32 * gb, [Part("/dev/sda1", 32 * gb - (1 << 20), "MUSIC", "/media/pi/MUSIC", 12 * gb)])
    net.usb = [
        UsbDev("1-1.2", "046d", "c52b", "Logitech USB Receiver", "keyboard", "12", 1, "1.2"),
        UsbDev("1-1.3", "0781", "5583", "SanDisk Ultra Fit", "storage", "5000", 2, "1.3", [], [disk]),
        UsbDev("1-1.4", "1d6b", "0104", "Raspberry Pi Zero 2 W", "net", "480", 1, "1.4", ["usb0"]),
    ]
    net.bt = {"ok": True, "powered": True, "name": "pi4", "addr": "DC:A6:32:01:02:05", "error": ""}
    net.bt_devs = [BtDev("AA:BB:CC:DD:EE:01", "JBL Go 3", True), BtDev("AA:BB:CC:DD:EE:02", "Keyboard K380", False)]
    now = wall()
    net.history = [(now - 3600, NetEvent("usb", "added", "Raspberry Pi Zero 2 W", "net")),
                   (now - 1800, NetEvent("wifi", "down", "HomeWiFi")),
                   (now - 1750, NetEvent("wifi", "up", "HomeWiFi")),
                   (now - 600, NetEvent("usb", "added", "SanDisk Ultra Fit", "storage"))]
    return net


class DemoMqttClient:
    """연결 스레드 없이 바로 "붙는" MQTT 클라이언트 (iot.mqtt.MqttClient 대신, 갤러리·데모).
    보낸 것은 pubs에, 구독은 subs에 남는다. deliver()로 브로커(HA)가 보낸 것처럼 넣는다."""

    def __init__(self, host, port: int = 1883, *, client_id: str, user: str = "", password: str = "",
                 tls: bool = False, keepalive: int = 30, will=None, on_connect=None, on_message=None, on_state=None,
                 up_s: float = 3725.0):
        self.host_fn = host if callable(host) else (lambda: host)
        self.port, self.client_id, self.user, self.password, self.tls = port, client_id, user, password, tls
        self.keepalive, self.will = keepalive, will
        self.on_connect, self.on_message = on_connect, on_message
        self.state, self.error, self.host = "off", "", ""
        self.up_s = up_s
        self.since, self.retry_at = time.monotonic(), None
        self.sent = self.received = self.dropped = 0
        self.pubs: list = []
        self.subs: list = []

    @property
    def connected(self) -> bool:
        return self.state == "connected"

    def start(self) -> None:
        self.host = str(self.host_fn() or "")
        self.state = "connected"
        self.since = time.monotonic() - self.up_s          # 한동안 붙어 있던 것처럼
        if self.on_connect is not None:
            self.on_connect(self)

    def stop(self, goodbye=(), timeout: float = 3.0) -> None:
        self.state = "off"

    def publish(self, topic: str, payload, retain: bool = False) -> bool:
        if self.state != "connected":
            return False
        self.pubs.append((topic, str(payload), retain))
        self.sent += 1
        return True

    def subscribe(self, filters) -> None:
        self.subs += list(filters)

    def deliver(self, topic: str, payload, retain: bool = False) -> None:
        self.received += 1
        if self.on_message is not None:
            self.on_message(topic, payload.encode() if isinstance(payload, str) else payload, retain)


def demo_mqtt(path, hub=None, zero=None, net=None, lang=None, clock=time.monotonic, wall=time.time,
              note: str = "택배가 왔어요"):
    """192.168.0.5 브로커에 붙어 HA에 알린 다리 (알림 명령 하나를 받은 뒤). path: mqtt.json."""
    from .iot.hass import HassBridge
    from .iot.store import MqttStore
    store = MqttStore(path)
    store.update(on=True, host="192.168.0.5", user="soundclock", password="Xk3v9QmL2pRt7WzA1bNc4dEf", node="pi4")
    b = HassBridge(store, hub=hub, zero=zero, net=net, lang=lang, client_factory=DemoMqttClient, clock=clock,
                   wall=wall, read_temp=lambda: 47.3, hostname="pi4")
    b.step()                                                 # 붙고 → 알리고 → 상태 보내기
    b.client.deliver(f"{b.root}/notify", note)
    return b
