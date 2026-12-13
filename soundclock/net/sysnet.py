"""네트워크 인터페이스와 경로 읽기: `ip -j addr`·`ip -j route` + /sys/class/net.

인터페이스 종류(kind):
  usb  — USB 케이블 네트워크 (제로 USB 연결, 휴대폰 USB 테더링): cdc_ether·rndis_host·cdc_ncm·cdc_eem
  wifi — 무선 (wireless 폴더가 있음)
  lan  — 유선 랜 (USB 랜 동글 포함)
  loop — lo
  other — 브리지·가상 (docker·tun 등)
"""
from __future__ import annotations

import ipaddress
import json
import os
from dataclasses import dataclass, field

from .cmd import Runner, run_cmd

USB_NET_DRIVERS = {"cdc_ether", "rndis_host", "cdc_ncm", "cdc_eem", "cdc_subset"}
ZERO_SHARED_NET = ipaddress.ip_network("10.12.194.0/28")      # rpi-usb-gadget SHARED 모드
SYS_NET = "/sys/class/net"


@dataclass
class Iface:
    name: str
    index: int = 0
    kind: str = "other"
    up: bool = False                 # 케이블·연결이 살아 있음 (LOWER_UP)
    admin_up: bool = False           # 켜 둠 (UP)
    mac: str = ""
    driver: str = ""
    master: str = ""                 # 브리지 안쪽이면 브리지 이름
    v4: list = field(default_factory=list)     # [(주소, 접두 길이, 방송 주소)]
    v6: list = field(default_factory=list)     # [(주소, 접두 길이, scope)]
    speed: int = 0                   # 유선: Mb/s (모르면 0)

    @property
    def ip(self) -> str:
        return self.v4[0][0] if self.v4 else ""

    def contains(self, addr: str) -> bool:
        """addr이 이 인터페이스의 IPv4 망 안에 있는지."""
        try:
            a = ipaddress.ip_address(addr)
        except ValueError:
            return False
        for ip, plen, _ in self.v4:
            try:
                if a in ipaddress.ip_interface(f"{ip}/{plen}").network:
                    return True
            except ValueError:
                continue
        return False


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def driver_of(name: str, root: str = SYS_NET) -> str:
    try:
        return os.path.basename(os.readlink(f"{root}/{name}/device/driver"))
    except OSError:
        return ""


def kind_of(name: str, root: str = SYS_NET, driver: str | None = None) -> str:
    if name == "lo":
        return "loop"
    if os.path.isdir(f"{root}/{name}/wireless") or os.path.exists(f"{root}/{name}/phy80211"):
        return "wifi"
    drv = driver_of(name, root) if driver is None else driver
    if drv in USB_NET_DRIVERS:
        return "usb"
    if name.startswith("wlan"):
        return "wifi"
    if os.path.exists(f"{root}/{name}/device") or name.startswith(("eth", "en")):
        return "lan"
    return "other"


def _ip_json(run: Runner, args: list) -> list | None:
    code, out, _ = run(["ip", "-j"] + args, 3.0)
    if code != 0:
        return None
    try:
        d = json.loads(out or "[]")
    except ValueError:
        return None
    return d if isinstance(d, list) else None


def interfaces(run: Runner = run_cmd, root: str = SYS_NET) -> list[Iface]:
    """모든 인터페이스 (lo 포함). `ip`가 없으면 /sys만으로 (주소 없이)."""
    data = _ip_json(run, ["addr", "show"])
    out: list[Iface] = []
    if data is None:
        try:
            names = sorted(os.listdir(root))
        except OSError:
            names = []
        for i, n in enumerate(names):
            drv = driver_of(n, root)
            oper = _read(f"{root}/{n}/operstate")
            out.append(Iface(n, i + 1, kind_of(n, root, drv), up=oper == "up", admin_up=oper == "up",
                             mac=_read(f"{root}/{n}/address"), driver=drv))
        return out
    for it in data:
        n = it.get("ifname", "")
        if not n:
            continue
        flags = it.get("flags", [])
        drv = driver_of(n, root)
        f = Iface(n, int(it.get("ifindex", 0) or 0), kind_of(n, root, drv), up="LOWER_UP" in flags,
                  admin_up="UP" in flags, mac=it.get("address", ""), driver=drv, master=it.get("master", ""))
        for a in it.get("addr_info", []):
            fam, local = a.get("family"), a.get("local", "")
            if fam == "inet":
                f.v4.append((local, int(a.get("prefixlen", 32)), a.get("broadcast", "")))
            elif fam == "inet6":
                f.v6.append((local, int(a.get("prefixlen", 128)), a.get("scope", "")))
        if f.kind == "lan":
            sp = _read(f"{root}/{n}/speed")
            f.speed = int(sp) if sp.lstrip("-").isdigit() and int(sp) > 0 else 0
        out.append(f)
    return out


def default_routes(run: Runner = run_cmd) -> list[dict]:
    """[{"dev","gateway","metric"}] 낮은 metric(먼저 쓰는 길)부터."""
    data = _ip_json(run, ["route", "show", "default"]) or []
    out = []
    for r in data:
        if not r.get("dev"):
            continue
        out.append({"dev": r.get("dev"), "gateway": r.get("gateway", ""), "metric": int(r.get("metric", 0) or 0)})
    return sorted(out, key=lambda r: r["metric"])


def iface_for(addr: str, ifaces: list[Iface], scope: int = 0) -> Iface | None:
    """상대 주소로 그쪽으로 가는 우리 인터페이스를 찾는다 (IPv6 링크 로컬은 scope 번호로)."""
    if scope:
        for f in ifaces:
            if f.index == scope:
                return f
    try:
        a = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return None
    if a.is_loopback:
        return next((f for f in ifaces if f.kind == "loop"), Iface("lo", kind="loop"))
    for f in ifaces:
        if f.contains(str(a)):
            return f
    return None


def path_of(f: Iface | None, ifaces: list[Iface] | None = None) -> str:
    """연결 길 이름: usb · lan · wifi · local · other. 브리지 안쪽이면 그 안의 실제 장치로."""
    if f is None:
        return "other"
    if f.kind == "loop":
        return "local"
    if f.kind == "other" and ifaces:
        ports = [x for x in ifaces if x.master == f.name]
        kinds = {x.kind for x in ports}
        for k in ("usb", "lan", "wifi"):
            if k in kinds:
                return k
    return f.kind


def hijack(routes: list[dict], ifaces: list[Iface]) -> dict | None:
    """제로(USB, SHARED 모드)가 Pi 4의 인터넷 길을 가로챘는지.

    USB 쪽 기본 경로가 Wi-Fi·랜 기본 경로보다 앞서 있으면 {"dev","via","other"}.
    """
    if not routes:
        return None
    first = routes[0]
    kinds = {f.name: f.kind for f in ifaces}
    if kinds.get(first["dev"]) != "usb":
        return None
    others = [r for r in routes[1:] if kinds.get(r["dev"]) in ("wifi", "lan")]
    if not others:
        return None
    try:
        via_zero = bool(first["gateway"]) and ipaddress.ip_address(first["gateway"]) in ZERO_SHARED_NET
    except ValueError:
        via_zero = False
    return {"dev": first["dev"], "via": first["gateway"], "other": others[0]["dev"], "zero": via_zero}
