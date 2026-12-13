"""네트워크 감시: USB 장치·랜선·Wi-Fi·인터넷·블루투스를 주기적으로 읽고, 바뀌면 사건을 낸다.

사건(NetEvent)은 동작 연결 조건(usb:added·lan:up·wifi:down·net:offline …)과 화면 알림이 된다.
처음 읽은 것은 기준으로만 쓰고 사건을 내지 않는다 (켤 때 알림이 쏟아지지 않게).

주기: USB 1초, 인터페이스·경로 2초, NetworkManager 장치 5초, 인터넷 30초,
블루투스는 화면이 볼 때만 5초. 무엇을 바꾼 뒤에는 refresh()로 바로 다시 읽는다.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import bt as btmod
from . import nm, sysnet, usb as usbmod
from .cmd import Runner, run_cmd

log = logging.getLogger(__name__)

EVERY = {"usb": 1.0, "ip": 2.0, "nm": 5.0, "conn": 30.0, "bt": 5.0}
WANT_S = 2.0


@dataclass(frozen=True)
class NetEvent:
    kind: str          # usb · lan · wifi · net · hijack
    what: str          # added · removed · up · down · online · offline · on · off
    name: str = ""     # 장치 이름 · SSID · 인터페이스
    detail: str = ""   # 주소 등

    @property
    def key(self) -> str | None:
        """동작 연결 조건 말 (hijack은 없음)."""
        if self.kind in ("usb", "lan", "wifi", "net"):
            return f"{self.kind}:{self.what}"
        return None


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def wireless_signal(path: str = "/proc/net/wireless") -> dict:
    """{인터페이스: (품질 0~70, dBm)}."""
    out = {}
    for line in _read(path).splitlines()[2:]:
        name, _, rest = line.partition(":")
        parts = rest.split()
        if len(parts) >= 3:
            try:
                out[name.strip()] = (int(float(parts[1])), int(float(parts[2])))
            except ValueError:
                continue
    return out


def signal_bars(dbm: int | None) -> int:
    """dBm → 막대 0~4."""
    if dbm is None:
        return 0
    for bars, edge in ((4, -55), (3, -65), (2, -72), (1, -80)):
        if dbm >= edge:
            return bars
    return 0


class NetMonitor:
    def __init__(self, *, run: Runner = run_cmd, usb_root: str = usbmod.USB_ROOT,
                 block_root: str = usbmod.BLOCK_ROOT, mounts: str = usbmod.MOUNTS, sys_net: str = sysnet.SYS_NET,
                 wireless: str = "/proc/net/wireless", statvfs=os.statvfs, clock=time.monotonic,
                 on_event: Callable[[NetEvent], None] | None = None,
                 on_ifaces: Callable[[list], None] | None = None):
        self.run = run
        self.usb_root, self.block_root, self.mounts, self.sys_net = usb_root, block_root, mounts, sys_net
        self.wireless = wireless
        self.statvfs = statvfs
        self.clock = clock
        self.on_event = on_event or (lambda ev: None)
        self.on_ifaces = on_ifaces or (lambda ifaces: None)
        self.usb: list = []
        self.ifaces: list = []
        self.routes: list = []
        self.nmdev: dict = {}
        self.signal: dict = {}
        self.ssid = ""
        self.connectivity = "unknown"
        self.online: bool | None = None
        self.hijack: dict | None = None
        self.bt: dict = {}
        self.bt_devs: list = []
        self.has_nm = True
        self.history: list = []                  # 최근 사건 (화면 "네트워크" 아래쪽)
        self._next = {k: 0.0 for k in EVERY}
        self._want: dict = {}
        self._base = {k: False for k in ("usb", "ip", "nm", "conn")}
        self._lan_ok: dict = {}
        self._wifi_ok: bool | None = None
        self._if_sig = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ── 바깥에서 ──
    def want(self, what: str) -> None:
        """화면이 그려질 때마다 부른다 (블루투스처럼 볼 때만 읽는 것)."""
        self._want[what] = self.clock() + WANT_S

    def wanted(self, what: str) -> bool:
        return self.clock() < self._want.get(what, 0.0)

    def refresh(self, *which: str) -> None:
        """바로 다시 읽기 (바꾼 뒤)."""
        for k in which or tuple(EVERY):
            self._next[k] = 0.0

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="soundclock-net", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.wait(0.25):
            try:
                self.poll_once()
            except Exception:
                log.exception("네트워크 감시 오류")

    # ── 읽기 ──
    def poll_once(self, now: float | None = None) -> list[NetEvent]:
        now = self.clock() if now is None else now
        events: list[NetEvent] = []
        if now >= self._next["usb"]:
            self._next["usb"] = now + EVERY["usb"]
            events += self._poll_usb()
        if now >= self._next["ip"]:
            self._next["ip"] = now + EVERY["ip"]
            events += self._poll_ip()
        if now >= self._next["nm"]:
            self._next["nm"] = now + EVERY["nm"]
            events += self._poll_nm()
        if now >= self._next["conn"]:
            self._next["conn"] = now + EVERY["conn"]
            events += self._poll_conn()
        if now >= self._next["bt"] and self.wanted("bt"):
            self._next["bt"] = now + EVERY["bt"]
            self._poll_bt()
        for ev in events:
            self.history.append((time.time(), ev))
            del self.history[:-20]
            try:
                self.on_event(ev)
            except Exception:
                log.exception("네트워크 사건 처리 오류")
        return events

    def _poll_usb(self) -> list[NetEvent]:
        new = usbmod.scan(self.usb_root, self.block_root, self.mounts, self.statvfs)
        old = {d.key: d for d in self.usb}
        self.usb = new
        if not self._base["usb"]:
            self._base["usb"] = True
            return []
        cur = {d.key: d for d in new}
        evs = [NetEvent("usb", "added", d.name, d.kind) for k, d in cur.items() if k not in old]
        evs += [NetEvent("usb", "removed", d.name, d.kind) for k, d in old.items() if k not in cur]
        return evs

    def _poll_ip(self) -> list[NetEvent]:
        ifaces = sysnet.interfaces(self.run, self.sys_net)
        routes = sysnet.default_routes(self.run)
        self.ifaces, self.routes = ifaces, routes
        self.signal = wireless_signal(self.wireless)
        sig = tuple((f.name, f.up, tuple(a for a, _, _ in f.v4)) for f in ifaces)
        if sig != self._if_sig:
            self._if_sig = sig
            try:
                self.on_ifaces(ifaces)
            except Exception:
                log.exception("인터페이스 알림 오류")
        evs: list[NetEvent] = []
        first = not self._base["ip"]
        self._base["ip"] = True
        for f in ifaces:
            if f.kind != "lan" or f.master:
                continue
            ok = f.up and bool(f.v4)
            was = self._lan_ok.get(f.name)
            self._lan_ok[f.name] = ok
            if first or was is None:
                continue
            if ok and not was:
                evs.append(NetEvent("lan", "up", f.name, f.ip))
            elif was and not ok:
                evs.append(NetEvent("lan", "down", f.name))
        for name in list(self._lan_ok):
            if not any(f.name == name for f in ifaces):
                if self._lan_ok.pop(name) and not first:
                    evs.append(NetEvent("lan", "down", name))
        hj = sysnet.hijack(routes, ifaces)
        if (hj is None) != (self.hijack is None):
            if not first or hj is not None:
                evs.append(NetEvent("hijack", "on" if hj else "off", (hj or self.hijack or {}).get("dev", "")))
        self.hijack = hj
        if not self.has_nm:
            evs += self._wifi_change(any(f.kind == "wifi" and f.up and f.v4 for f in ifaces), first)
        if self.connectivity == "unknown":
            evs += self._online_change(bool(routes), first)
        return evs

    def _poll_nm(self) -> list[NetEvent]:
        code, _, _ = self.run(["nmcli", "-v"], 3.0) if not self._base["nm"] else (0, "", "")
        if code == 127:
            self.has_nm = False
            self._base["nm"] = True
            return []
        devs = nm.devices(self.run)
        self.nmdev = devs
        first = not self._base["nm"]
        self._base["nm"] = True
        ok = any(d["type"] == "wifi" and d["state"] == "connected" for d in devs.values())
        if ok and (not self.ssid or self._wifi_ok is False):
            self.ssid = nm.active_ssid(self.run) or next(
                (d["conn"] for d in devs.values() if d["type"] == "wifi" and d["state"] == "connected"), "")
        if not ok:
            self.ssid = ""
        return self._wifi_change(ok, first)

    def _wifi_change(self, ok: bool, first: bool) -> list[NetEvent]:
        was, self._wifi_ok = self._wifi_ok, ok
        if first or was is None or was == ok:
            return []
        return [NetEvent("wifi", "up" if ok else "down", self.ssid)]

    def _poll_conn(self) -> list[NetEvent]:
        first = not self._base["conn"]
        self._base["conn"] = True
        c = nm.connectivity(self.run) if self.has_nm else "unknown"
        self.connectivity = c
        if c == "unknown":
            return self._online_change(bool(self.routes), first)
        return self._online_change(c == "full", first)

    def _online_change(self, ok: bool, first: bool) -> list[NetEvent]:
        was, self.online = self.online, ok
        if first or was is None or was == ok:
            return []
        return [NetEvent("net", "online" if ok else "offline")]

    def _poll_bt(self) -> None:
        self.bt = btmod.show(self.run)
        self.bt_devs = btmod.paired(self.run) if self.bt.get("ok") else []

    # ── 화면용 ──
    def iface(self, kind: str) -> list:
        return [f for f in self.ifaces if f.kind == kind and not f.master]

    def wifi_dbm(self, name: str) -> int | None:
        s = self.signal.get(name)
        return s[1] if s else None

    def usb_net_ifaces(self) -> list:
        """USB 네트워크(제로·휴대폰 테더링) 인터페이스."""
        return [f for f in self.ifaces if f.kind == "usb"]
