"""GPIO 묶음: 매니저·통계·기록·pinctrl·팬·장면·동작·예약을 한데 묶고 20Hz 서비스 스레드로 돌린다.

핀 사건은 어느 스레드에서 생기든 대기열 하나에 모였다가, 서비스 스레드에서
통계·기록·화면(최근 변경 반짝임)으로 나뉜다.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from .actions import ActionRunner, SceneRunner
from .backend import FakeBackend, make_backend
from .fan import FanService
from .manager import GpioManager
from .pinctrl import PinctrlPoller
from .pinlog import PinLog, default_log_dir
from .schedule import MinuteTicker, ScheduleItem, due, next_due
from .stats import PinStats, default_stats_path

TICK_S = 0.05
SAVE_EVERY_S = 60.0


class GpioHub:
    def __init__(self, cfg, state, *, backend=None, no_gpio: bool = False,
                 stats_path: Path | None = None, log_dir: Path | None = None,
                 ui: Callable[[str], None] | None = None,
                 notify: Callable[[str, str], None] | None = None,
                 clock=time.monotonic, wall=time.time, pinctrl_runner=None, read_temp=None):
        gcfg = cfg.gpio
        self.cfg = gcfg
        self.lcd = cfg.lcd                       # 잠긴 핀 계산 (핀맵·대시보드)
        self.state = state
        self.clock, self.wall = clock, wall
        self.notify = notify or (lambda t, b: None)
        self.events: deque = deque()
        self.listeners: list[Callable] = []
        if backend is None:
            backend = FakeBackend(error="--no-gpio") if no_gpio else make_backend(gcfg.enabled)
        self.stats = PinStats({p.name: p.mode for p in gcfg.pins})
        self.stats_path = Path(stats_path) if stats_path else default_stats_path()
        self.stats.load(self.stats_path)
        self.log = PinLog(log_dir or default_log_dir(), {p.name: p.pin for p in gcfg.pins},
                          enabled=gcfg.stats.pinlog and state.pinlog_on, keep_days=gcfg.stats.keep_days)
        self.gpio = GpioManager(gcfg, backend, clock=clock, wall=wall, on_event=self.events.append,
                                on_button=lambda cmd: (ui or (lambda c: None))(f"button:{cmd}"),
                                on_notice=self._notice)
        self.poller = PinctrlPoller(self.gpio, **({"runner": pinctrl_runner} if pinctrl_runner else {}),
                                    clock=clock, wall=wall)
        self.fan = FanService(self.gpio, gcfg.fan, state.fan_mode,
                              **({"read_temp": read_temp} if read_temp else {}))
        self.scenes = SceneRunner(self.gpio, gcfg.scenes)
        self.actions = ActionRunner(self.gpio, self.scenes, ui=ui, notify=self.notify)
        self.ticker = MinuteTicker()
        self._next_save = clock() + SAVE_EVERY_S
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.drain()

    # ── 알림 ──
    def _notice(self, name: str, what: str) -> None:
        spec = self.gpio.spec(name)
        title = spec.title if spec else name
        if what == "auto_off":
            self.notify(f"{title} 꺼짐", f"{spec.auto_off_min:g}분 넘게 켜져 있어서 껐어요")
        elif what == "warn_on":
            self.notify(f"{title} 켜져 있어요", f"{spec.warn_on_min:g}분 넘게 켜져 있어요")

    # ── 예약 ──
    def schedules(self) -> list[ScheduleItem]:
        return [ScheduleItem.from_dict(d) for d in self.state.schedules]

    def next_schedule(self):
        return next_due(self.schedules(), self.wall())

    # ── 사건 나누기 ──
    def drain(self) -> None:
        while self.events:
            ev = self.events.popleft()
            self.stats.on_event(ev)
            self.log.on_event(ev)
            for fn in self.listeners:
                try:
                    fn(ev)
                except Exception:
                    pass

    def set_pinlog(self, on: bool) -> None:
        self.log.enabled = self.cfg.stats.pinlog and on

    def tick(self, now: float | None = None, wall: float | None = None) -> None:
        now = self.clock() if now is None else now
        wall = self.wall() if wall is None else wall
        with self._lock:
            self.gpio.tick(now)
            self.scenes.tick(now)
            self.fan.tick(now)
            for minute in self.ticker.step(wall):
                for it in due(self.schedules(), minute):
                    err = self.actions.run(it.action_text(), "schedule", now)
                    if err:
                        self.notify("예약을 못 했어요", err)
            self.drain()
            self.log.tick(now, wall)
            if now >= self._next_save:
                self._next_save = now + SAVE_EVERY_S
                self.save(now, wall)

    def save(self, now: float | None = None, wall: float | None = None) -> None:
        now = self.clock() if now is None else now
        wall = self.wall() if wall is None else wall
        self.stats.flush(now, wall)
        if self.stats.dirty:
            try:
                self.stats.save(self.stats_path)
            except OSError:
                pass

    def snapshot(self) -> dict:
        """소켓 `gpio` 명령과 터미널 표에 쓰는 지금 상태."""
        now, wall = self.clock(), self.wall()
        self.stats.flush(now, wall)
        rows = []
        for name in self.gpio.names:
            spec = self.gpio.spec(name)
            today = self.stats.sum_days(name, wall, 1)
            week = self.stats.sum_days(name, wall, 7)
            src, last_wall = self.gpio.last_change(name)
            row = {"name": name, "label": spec.title, "gpio": spec.pin, "mode": spec.mode,
                   "value": self.gpio.value(name), "on": self.gpio.is_on(name),
                   "on_for_s": round(now - self.gpio.on_since(name), 1),
                   "last_source": src, "last_wall": last_wall, "error": self.gpio.pin_error(name),
                   "today": today, "week": week, "watts": spec.watts}
            if spec.mode == "count":
                hz, avg, total = self.gpio.pulse_info(name)
                row["pulse"] = {"hz": hz, "avg_hz": avg, "total": total}
            rows.append(row)
        return {"backend": self.gpio.backend.name, "error": self.gpio.error, "pins": rows,
                "scenes": self.scenes.names(), "fan": {"mode": self.fan.mode, "temp": self.fan.temp,
                                                       "pin": self.cfg.fan.pin}}

    # ── 스레드 ──
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="soundclock-services", daemon=True)
            self._thread.start()
            self.poller.start()

    def _run(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:
                pass

    def close(self) -> None:
        self._stop.set()
        self.poller.stop()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        with self._lock:
            self.gpio.close()
            self.drain()
            now, wall = self.clock(), self.wall()
            self.log.tick(now, wall, force=True)
            self.save(now, wall)
