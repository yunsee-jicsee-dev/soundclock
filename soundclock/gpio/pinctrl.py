"""`pinctrl get 0-27`(또는 옛 `raspi-gpio get`)로 GPIO 0~27 전체 상태를 읽는다.

핀 화면이 보일 때만 0.5초마다 따로 스레드에서 읽는다. Pi OS 버전마다 줄 모양이 조금 달라서
파서는 너그럽게 만든다. 못 읽으면 available=False와 까닭을 남기고 등록 핀만 보여 준다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass

from ..zero.backend import is_zero

POLL_S = 0.5

# " 17: op dh pd | hi // GPIO17 = output" · " 2: a0    pu | hi // GPIO2 = SDA1"
_NEW = re.compile(r"^\s*(\d+):\s*(\w+)\s+(?:(\S\S)\s+)?(p[udn]|--)?\s*\|\s*(hi|lo)\s*(?://\s*(.*))?$")
# "GPIO 17: level=0 fsel=0 func=INPUT pull=DOWN"
_OLD = re.compile(r"^\s*GPIO\s*(\d+):\s*level=(\d)\s.*?func=(\S+)(?:.*?pull=(\S+))?")
_PULL = {"pu": "up", "pd": "down", "pn": "none", "--": "", "UP": "up", "DOWN": "down", "NONE": "none"}


@dataclass(frozen=True)
class PinLine:
    gpio: int
    func: str       # ip · op · a0~a8 · no
    pull: str       # up · down · none · ""
    high: bool
    name: str       # "output", "SDA1", ...


def parse_pinctrl(text: str) -> dict[int, PinLine]:
    out: dict[int, PinLine] = {}
    for line in text.splitlines():
        m = _NEW.match(line)
        if m:
            gpio = int(m.group(1))
            name = (m.group(6) or "").strip()
            if "=" in name:
                name = name.split("=", 1)[1].strip()
            out[gpio] = PinLine(gpio, m.group(2), _PULL.get(m.group(4) or "", ""), m.group(5) == "hi", name)
            continue
        m = _OLD.match(line)
        if m:
            gpio = int(m.group(1))
            func = m.group(3)
            short = {"INPUT": "ip", "OUTPUT": "op"}.get(func, "a?")
            out[gpio] = PinLine(gpio, short, _PULL.get(m.group(4) or "", ""), m.group(2) == "1",
                                func.lower() if short != "a?" else func)
    return {g: v for g, v in out.items() if 0 <= g <= 27}


def run_pinctrl(timeout: float = 1.0) -> tuple[dict[int, PinLine], str]:
    """(표, 까닭). 표가 비면 까닭에 이유가 있다."""
    for cmd in (["pinctrl", "get", "0-27"], ["raspi-gpio", "get"]):
        if shutil.which(cmd[0]) is None:
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {}, f"{cmd[0]} 실패 ({type(e).__name__})"
        table = parse_pinctrl(r.stdout)
        if table:
            return table, ""
        return {}, f"{cmd[0]} 출력을 읽지 못했어요"
    return {}, "pinctrl 없음"


class PinctrlPoller:
    """want(True)인 동안만 읽는다. 등록 출력 핀의 바깥 변화는 gpio.external()로 넘긴다."""

    def __init__(self, gpio=None, runner=run_pinctrl, clock=time.monotonic, wall=time.time):
        self.gpio = gpio
        self.runner = runner
        self.clock, self.wall = clock, wall
        self.table: dict[int, PinLine] = {}
        self.error = ""
        self.available = True
        self.changed_at: dict[int, float] = {}      # gpio → 마지막으로 바뀐 monotonic
        self.other: deque = deque(maxlen=50)        # 등록하지 않은 핀의 변화 (wall, gpio, high)
        self._want_until = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def want(self, on: bool) -> None:
        """핀 화면이 그려질 때마다 부른다. 2초 동안 안 부르면 멈춘다."""
        if on:
            self._want_until = self.clock() + 2.0

    @property
    def wanted(self) -> bool:
        return self.clock() < self._want_until

    def poll_once(self) -> None:
        table, err = self.runner()
        now, w = self.clock(), self.wall()
        by_gpio = {}
        if self.gpio is not None:
            by_gpio = {self.gpio.spec(n).pin: n for n in self.gpio.names if not is_zero(n)}
        with self._lock:
            old = self.table
            self.error = err
            self.available = bool(table)
            if not table:
                return
            for g, line in table.items():
                prev = old.get(g)
                if prev is not None and prev.high != line.high:
                    self.changed_at[g] = now
                    name = by_gpio.get(g)
                    if name is None:
                        self.other.append((w, g, line.high))
                    elif self.gpio is not None and line.func == "op":
                        self.gpio.external(name, line.high, now)
            self.table = table

    def snapshot(self) -> dict[int, PinLine]:
        with self._lock:
            return dict(self.table)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="soundclock-pinctrl", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(POLL_S):
            if self.wanted:
                try:
                    self.poll_once()
                except Exception as e:
                    self.error = str(e)[:60]

    def stop(self) -> None:
        self._stop.set()
