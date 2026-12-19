"""제로 찾기: UDP probe를 IPv4 방송·IPv6 멀티캐스트·아는 주소로 보내고 here 답을 모은다.

답이 온 주소를 우리 인터페이스와 맞춰서 연결 길(usb·lan·wifi)을 붙인다.
같은 제로가 여러 길(USB와 Wi-Fi)로 답하면 하나로 묶고, 길마다 주소를 남긴다.
"""
from __future__ import annotations

import ipaddress
import json
import select
import socket
import time
from dataclasses import dataclass, field

from ..net import sysnet
from ..net.cmd import run_cmd
from .proto import AGENT_APP, APP, DISCO_PORT, MCAST6, PORT

PATH_RANK = {"local": 0, "usb": 1, "lan": 2, "wifi": 3, "other": 4}
PATH_KO = {"usb": "USB", "lan": "랜선", "wifi": "Wi-Fi", "local": "이 Pi", "other": "네트워크"}
PATH_ZH = {"usb": "USB", "lan": "网线", "wifi": "Wi-Fi", "local": "本机", "other": "网络"}


def path_text(path: str, lang: str) -> str:
    return (PATH_ZH if lang == "zh" else PATH_KO).get(path, path)


@dataclass(frozen=True)
class Route:
    ip: str
    scope: int = 0            # IPv6 링크 로컬의 인터페이스 번호
    ifname: str = ""
    path: str = "other"

    @property
    def v6(self) -> bool:
        return ":" in self.ip

    def sockaddr(self, port: int) -> tuple:
        return (self.ip, port, 0, self.scope) if self.v6 else (self.ip, port)

    @property
    def host(self) -> str:
        """socket.create_connection에 줄 주소 (IPv6 링크 로컬은 %번호를 붙인다)."""
        return f"{self.ip}%{self.scope}" if self.v6 and self.scope else self.ip

    @property
    def rank(self) -> tuple:
        return (PATH_RANK.get(self.path, 9), self.v6)

    def label(self) -> str:
        return f"{self.ip}%{self.ifname}" if self.v6 and self.scope else self.ip


@dataclass
class Found:
    id: str
    host: str = ""
    model: str = ""
    paired: bool = False
    port: int = PORT
    ver: str = ""
    routes: list = field(default_factory=list)

    @property
    def best(self) -> Route | None:
        return min(self.routes, key=lambda r: r.rank) if self.routes else None

    @property
    def paths(self) -> list[str]:
        out = []
        for r in sorted(self.routes, key=lambda r: r.rank):
            if r.path not in out:
                out.append(r.path)
        return out


def shared_v4(found: list, ifaces: list) -> set[str]:
    """어느 제로로 갈지 모르는 IPv4 주소들.

    USB로 제로 두 대를 꽂으면 둘 다 10.12.194.1을 쓸 수 있다. 같은 주소로 답한 제로가 둘 이상이거나,
    그 주소가 든 망이 우리 인터페이스 둘 이상에 있으면 (usb0·usb1이 같은 망) 그 주소는 믿지 않는다.
    """
    seen: dict[str, set] = {}
    for f in found:
        for r in getattr(f, "routes", ()):
            if not r.v6:
                seen.setdefault(r.ip, set()).add(f.id)
    out = {ip for ip, ids in seen.items() if len(ids) > 1}
    for ip in seen:
        if sum(1 for x in ifaces if x.kind != "loop" and x.contains(ip)) > 1:
            out.add(ip)
    return out


def route_key(r: Route, ambiguous=frozenset()) -> tuple:
    """길 순서: 좋은 길(USB > 랜선 > Wi-Fi)부터, 같은 길이면 IPv4 → IPv6 → 겹치는 IPv4."""
    return (PATH_RANK.get(r.path, 9), 2 if r.ip in ambiguous else int(r.v6))


def classify(ip: str, scope: int, ifaces: list) -> Route:
    f = sysnet.iface_for(ip, ifaces, scope)
    try:
        if ipaddress.ip_address(ip.split("%")[0]).is_loopback:
            return Route(ip, scope, "lo", "local")
    except ValueError:
        pass
    if f is None:
        local = {a for x in ifaces for a, _, _ in x.v4}
        return Route(ip, scope, "", "local" if ip in local else "other")
    if ip in {a for a, _, _ in f.v4}:
        return Route(ip, scope, f.name, "local")
    return Route(ip, scope, f.name, sysnet.path_of(f, ifaces))


def _targets(ifaces: list) -> tuple[list, list]:
    """(IPv4 방송 주소들, IPv6 인터페이스 번호들)."""
    v4, v6 = [], []
    for f in ifaces:
        if f.kind == "loop" or not f.admin_up or f.master:
            continue
        for _, _, brd in f.v4:
            if brd and brd not in v4:
                v4.append(brd)
        if any(a.startswith("fe80") for a, _, _ in f.v6) and f.index:
            v6.append(f.index)
    return v4, v6


def resolve(host: str, port: int) -> list[tuple]:
    """호스트 이름(예: zero.local) → [(family, sockaddr)] (시간이 걸릴 수 있다)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)
    except (OSError, UnicodeError):
        return []
    out = []
    for fam, _, _, _, sa in infos:
        if fam in (socket.AF_INET, socket.AF_INET6) and (fam, sa) not in out:
            out.append((fam, sa))
    return out


def probe(*, timeout: float = 1.2, port: int = DISCO_PORT, ifaces: list | None = None, targets=(),
          want_id: str = "", run=run_cmd, broadcast: bool = True) -> list[Found]:
    """찾은 제로들 (길이 좋은 것부터). targets는 따로 물어볼 주소·이름 (예전 주소, 127.0.0.1)."""
    if ifaces is None:
        ifaces = sysnet.interfaces(run)
    msg = json.dumps({"op": "probe", "app": APP, "v": 1}).encode("utf-8")
    socks = []
    s4 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s4.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s4.bind(("0.0.0.0", 0))
    socks.append(s4)
    s6 = None
    try:
        s6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        s6.bind(("::", 0))
        socks.append(s6)
    except OSError:
        if s6 is not None:
            s6.close()
        s6 = None
    try:
        v4, v6 = _targets(ifaces) if broadcast else ([], [])
        sends = [(s4, (b, port)) for b in v4]
        if broadcast:
            sends.append((s4, ("255.255.255.255", port)))
        if s6 is not None:
            sends += [(s6, (MCAST6, port, 0, i)) for i in v6]
        for t in targets:
            for fam, sa in resolve(t, port):
                s = s4 if fam == socket.AF_INET else s6
                if s is not None:
                    sends.append((s, sa))
        found: dict[str, Found] = {}
        for attempt in range(2):                     # 한 번 더 (UDP는 잃어버릴 수 있다)
            for s, sa in sends:
                try:
                    s.sendto(msg, sa)
                except OSError:
                    pass
            end = time.monotonic() + timeout / 2
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    break
                r, _, _ = select.select(socks, [], [], left)
                for s in r:
                    try:
                        data, addr = s.recvfrom(2048)
                    except OSError:
                        continue
                    _take(data, addr, found, ifaces)
                if want_id and want_id in found:
                    best = found[want_id].best
                    if best is not None and best.path in ("usb", "local"):
                        break
            if found and (not want_id or want_id in found):
                break
        return sorted(found.values(), key=lambda f: f.best.rank if f.best else (9, True))
    finally:
        for s in socks:
            s.close()


def _take(data: bytes, addr, found: dict, ifaces: list) -> None:
    try:
        msg = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return
    if not isinstance(msg, dict) or msg.get("op") != "here" or msg.get("app") != AGENT_APP:
        return
    zid = str(msg.get("id", ""))
    if not zid or len(zid) > 32:
        return
    ip = addr[0].split("%")[0]
    scope = addr[3] if len(addr) >= 4 else 0
    route = classify(ip, scope, ifaces)
    port = msg.get("port", PORT)
    f = found.get(zid)
    if f is None:
        f = found[zid] = Found(zid, str(msg.get("host", ""))[:40], str(msg.get("model", ""))[:60],
                               bool(msg.get("paired")), port if isinstance(port, int) and 0 < port < 65536 else PORT,
                               str(msg.get("ver", ""))[:10])
    if route not in f.routes:
        f.routes.append(route)
