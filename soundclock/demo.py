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
from .zero.link import NOT_ONLINE, ZeroLink

ZERO_ID = "a1b2c3d4e5f60718"
ZERO_TOKEN = "ab" * 32


def zero_pinctrl_text(levels: dict[int, bool] | None = None) -> str:
    levels = levels or {}
    lines = []
    for g in range(28):
        func = "op" if g in (6, 16, 26) else ("a0" if g in (2, 3) else "ip")
        hi = "hi" if levels.get(g, g in (2, 3)) else "lo"
        lines.append(f"{g:2d}: {func}    pu | {hi} // GPIO{g} = {'output' if func == 'op' else 'input'}")
    return "\n".join(lines)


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


class DemoZero(ZeroLink):
    """연결 스레드 없이 "붙어 있는" 제로. requests·sent·kicks로 무엇을 했는지 볼 수 있다."""

    def __init__(self, store, online: bool = True, paired: bool = True, clock=time.monotonic, wall=time.time,
                 found: list | None = None):
        super().__init__(store, name="pi4", run=lambda argv, timeout=10.0: (127, "", ""),
                         probe=lambda **kw: list(self.demo_found), ifaces=lambda: [], clock=clock, wall=wall)
        self.replies = demo_replies()
        self.requests: list = []
        self.sent: list = []
        self.kicks = 0
        self.demo_found = found if found is not None else [
            Found(ZERO_ID, "zero2w", "Raspberry Pi Zero 2 W Rev 1.0", True, 47811, "1.0",
                  [Route("10.12.194.1", 0, "usb0", "usb"), Route("192.168.0.42", 0, "wlan0", "wifi")])]
        if paired:
            store.set_pair(ZERO_ID, ZERO_TOKEN, "zero2w", "Raspberry Pi Zero 2 W Rev 1.0", 47811, "10.12.194.1")
        self.set_online(online)

    def set_online(self, online: bool) -> None:
        self.online = online
        self.since = self.clock()
        if online:
            self.route = Route("10.12.194.1", 0, "usb0", "usb")
            self.hello = {"host": "zero2w", "model": "Raspberry Pi Zero 2 W Rev 1.0", "gpio": True, "ver": "1.0",
                          "id": ZERO_ID}
            self.status = {"temp": 47.2, "cpu": 6.5, "mem": [128, 427], "up": 9240, "load": 0.12,
                           "throttled": 0x50000, "gpio": True, "ips": {"usb0": "10.12.194.1"},
                           "wifi": {"if": "wlan0", "q": 52, "dbm": -58, "ssid": "HomeWiFi"}}
            self.latency_ms = 3.2
            now = self.wall()
            self.temps = deque(((now - (150 - i) * 2, 46.0 + (i % 23) * 0.12 + (i // 50) * 0.6) for i in range(150)),
                               maxlen=150)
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

    def request(self, op: str, timeout: float = 10.0, **args) -> tuple:
        self.requests.append((op, args))
        if not self.online:
            return False, NOT_ONLINE
        r = self.replies.get(op)
        if callable(r):
            return r(**args)
        return r if r is not None else (False, "모르는 명령")

    def pair(self, found, code: str, route=None) -> tuple:
        if code != "123456":
            return False, "코드가 달라요 (남은 기회 4번)"
        self.store.set_pair(found.id, ZERO_TOKEN, found.host, found.model, found.port, "10.12.194.1")
        self.denied = False
        self.kick()
        return True, "짝을 맺었어요"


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
