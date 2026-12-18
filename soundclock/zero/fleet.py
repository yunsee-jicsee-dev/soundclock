"""제로 여러 대 (3.3): 제로 한 대마다 연결(ZeroLink) 하나와 짝 파일 하나.

- 제로 1은 예전 그대로 zero.json, 제로 2~4는 zero2.json… (같은 폴더, 권한 600).
- 제로 개수(설정 zero_count)만큼 연결을 돌린다. 개수를 줄이면 남는 제로는 끄기만 한다 (짝은 그대로).
- 한 제로는 한 칸에만: 다른 칸에 짝 맺은 제로로 또 짝을 맺으려 하면 거절한다.
  (그 칸이 개수를 줄여서 안 보이는 칸이면 그 칸의 짝을 풀고 이 칸으로 옮긴다.)
- USB로 제로 두 대를 꽂으면 둘 다 같은 IPv4 주소(10.12.194.1)를 쓸 수 있다. 그런 주소는 어느 제로로
  갈지 모르니 인터페이스가 정해진 IPv6 링크 로컬 길을 먼저 해 본다 (discover.route_key).
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from .backend import MAX_ZEROS, zero_prefix
from .store import PairStore, default_zero_path


def slot_path(slot: int, base: Path | None = None) -> Path:
    """제로 칸의 짝 파일 (1 → zero.json, 2 → zero2.json)."""
    base = Path(base) if base else default_zero_path()
    return base if slot <= 1 else base.with_name(f"{base.stem}{int(slot)}{base.suffix}")


def clamp_count(n) -> int:
    try:
        return max(1, min(MAX_ZEROS, int(n)))
    except (TypeError, ValueError):
        return 1


def event_name(slot: int) -> str:
    """연결 조건 사건 이름 (1 → "zero", 2 → "zero2")."""
    return "zero" if slot <= 1 else f"zero{int(slot)}"


class ZeroFleet:
    """제로 칸 1~4. link(n)은 n번 칸의 연결 (없으면 factory로 만든다)."""

    def __init__(self, links=None, *, count: int = 1, enabled: bool = True, off_mode: str = "keep",
                 factory: Callable[[int], object] | None = None):
        self.factory = factory
        self.count = clamp_count(count)
        self.enabled = bool(enabled)
        self.off_mode = off_mode
        self._links: dict[int, object] = {}
        self._lock = threading.RLock()
        self._started = False
        self._on_state: Callable | None = None       # (slot, online, path)
        self._on_toast: Callable | None = None       # (slot, title, body)
        self._on_remote: Callable | None = None      # (전체 핀 이름, level, angle)
        items = links.items() if isinstance(links, dict) else enumerate(links or (), 1)
        for slot, link in items:
            if link is not None and 1 <= slot <= MAX_ZEROS:
                self._adopt(int(slot), link)

    # ── 만들기 ──
    @classmethod
    def of(cls, zero) -> "ZeroFleet | None":
        """None·ZeroFleet·ZeroLink 하나(제로 1)를 받아서 ZeroFleet으로."""
        if zero is None or isinstance(zero, ZeroFleet):
            return zero
        return cls({1: zero}, count=1, enabled=bool(getattr(zero, "enabled", True)),
                   off_mode=str(getattr(zero, "off_mode", "keep")))

    @classmethod
    def open(cls, *, count: int = 1, enabled: bool = True, off_mode: str = "keep", base: Path | None = None,
             **link_kw) -> "ZeroFleet":
        """진짜 연결들 (__main__). 칸마다 PairStore(slot_path)."""
        from .link import ZeroLink
        fleet: ZeroFleet

        def make(slot: int):
            return ZeroLink(PairStore(slot_path(slot, base)), enabled=fleet.enabled and slot <= fleet.count,
                            off_mode=fleet.off_mode, **link_kw)
        fleet = cls(count=count, enabled=enabled, off_mode=off_mode, factory=make)
        for slot in range(1, MAX_ZEROS + 1):          # 짝 맺은 칸은 미리 (개수 밖이어도: "이미 제로 N" 검사)
            if slot <= fleet.count or PairStore(slot_path(slot, base)).paired:
                fleet.link(slot)
        return fleet

    def _adopt(self, slot: int, link) -> None:
        link.slot = slot
        link.taken = lambda zid, s=slot: self._taken(zid, s)
        link.on_state = lambda online, path, s=slot: self._state(s, online, path)
        link.on_toast = lambda title, body, s=slot: self._toast(s, title, body)
        if self._on_remote is not None:
            link.on_remote = self._on_remote
        self._links[slot] = link

    # ── 칸 ──
    def link(self, slot: int):
        """slot번 제로의 연결 (1~4). 없으면 factory로 만들고, 없으면 None."""
        try:
            slot = int(slot)
        except (TypeError, ValueError):
            return None
        if not 1 <= slot <= MAX_ZEROS:
            return None
        with self._lock:
            z = self._links.get(slot)
            if z is None and self.factory is not None:
                z = self.factory(slot)
                self._adopt(slot, z)
                if self._started and slot <= self.count:
                    z.start()
            return z

    def peek(self, slot: int):
        """slot번 제로의 연결이 이미 있으면 그것 (새로 만들지 않는다: 보기만 하는 화면용)."""
        with self._lock:
            return self._links.get(slot)

    def links(self) -> list:
        """지금 쓰는 칸들의 연결 (1~개수, 순서대로)."""
        return [z for z in (self.link(s) for s in range(1, self.count + 1)) if z is not None]

    def items(self) -> list[tuple[int, object]]:
        """지금 쓰는 칸 (번호, 연결)."""
        return [(s, z) for s in range(1, self.count + 1) if (z := self.link(s)) is not None]

    def slots(self) -> list[int]:
        return [s for s, _ in self.items()]

    def slot_of(self, link) -> int:
        with self._lock:
            return next((s for s, z in self._links.items() if z is link), 0)

    def slot_of_id(self, zid: str) -> int:
        """짝 맺은 제로 id → 칸 번호 (0: 없음)."""
        if not zid:
            return 0
        with self._lock:
            return next((s for s, z in sorted(self._links.items()) if z.paired and z.store.id == zid), 0)

    def _taken(self, zid: str, slot: int) -> int:
        """zid 제로가 다른 칸에 짝 맺어져 있으면 그 칸 (안 보이는 칸이면 거기서 풀고 0)."""
        with self._lock:
            others = [(s, z) for s, z in self._links.items() if s != slot and z.paired and z.store.id == zid]
        for s, z in others:
            if s <= self.count:
                return s
            z.store.forget()                          # 개수 밖 칸: 이 칸으로 옮긴다
        return 0

    @property
    def multi(self) -> bool:
        return self.count > 1

    @property
    def online_count(self) -> int:
        return sum(1 for z in self.links() if z.online)

    @property
    def paired_count(self) -> int:
        return sum(1 for z in self.links() if z.paired)

    @property
    def any_online(self) -> bool:
        return self.online_count > 0

    def prefix(self, slot: int) -> str:
        return zero_prefix(slot)

    # ── 설정 ──
    def set_count(self, n) -> None:
        with self._lock:
            self.count = clamp_count(n)
            slots = sorted(set(self._links) | set(range(1, self.count + 1)))
        for s in slots:
            z = self.link(s) if s <= self.count else self._links.get(s)
            if z is None:
                continue
            want = self.enabled and s <= self.count
            if bool(z.enabled) != want:
                z.set_enabled(want)
            if want and self._started:
                z.start()

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        with self._lock:
            items = list(self._links.items())
        for s, z in items:
            z.set_enabled(self.enabled and s <= self.count)

    def set_off_mode(self, mode: str) -> None:
        self.off_mode = mode
        with self._lock:
            links = list(self._links.values())
        for z in links:
            z.set_off_mode(mode)

    def iface_changed(self, ifaces: list) -> None:
        with self._lock:
            links = list(self._links.values())
        for z in links:
            z.iface_changed(ifaces)

    def start(self) -> None:
        self._started = True
        for z in self.links():
            z.start()

    def stop(self) -> None:
        self._on_state = None
        with self._lock:
            links = list(self._links.values())
        for z in links:
            z.stop()

    # ── 알림 (연결 스레드에서) ──
    @property
    def on_state(self):
        return self._on_state

    @on_state.setter
    def on_state(self, fn) -> None:
        self._on_state = fn

    @property
    def on_toast(self):
        return self._on_toast

    @on_toast.setter
    def on_toast(self, fn) -> None:
        self._on_toast = fn

    @property
    def on_remote(self):
        return self._on_remote

    @on_remote.setter
    def on_remote(self, fn) -> None:
        self._on_remote = fn
        with self._lock:
            for z in self._links.values():
                z.on_remote = fn

    def _state(self, slot: int, online: bool, path: str) -> None:
        fn = self._on_state
        if fn is not None:
            fn(slot, online, path)

    def _toast(self, slot: int, title: str, body: str) -> None:
        fn = self._on_toast
        if fn is not None:
            fn(slot, title, body)
