"""GPIO 묶음: 매니저·통계·기록·pinctrl·팬·장면·동작·예약을 한데 묶고 20Hz 서비스 스레드로 돌린다.

핀 사건은 어느 스레드에서 생기든 대기열 하나에 모였다가, 서비스 스레드에서
통계·기록·화면(최근 변경 반짝임)으로 나뉜다.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from .actions import ActionRunner, SceneRunner
from .backend import FakeBackend, make_backend
from .fan import FanService, read_cpu_temp
from .manager import GpioManager
from .pinctrl import PinctrlPoller
from .pinlog import PinLog, default_log_dir
from .schedule import MinuteTicker, ScheduleItem, due, next_due
from .stats import PinStats, default_stats_path
from .userdefs import build_gpio

log = logging.getLogger(__name__)
TICK_S = 0.05
SAVE_EVERY_S = 60.0


class GpioHub:
    def __init__(self, cfg, state, *, backend=None, no_gpio: bool = False,
                 stats_path: Path | None = None, log_dir: Path | None = None,
                 ui: Callable[[str], None] | None = None,
                 notify: Callable[[str, str], None] | None = None,
                 clock=time.monotonic, wall=time.time, pinctrl_runner=None, read_temp=None, zero=None):
        self.base = cfg.gpio                     # config.toml의 GPIO 설정
        self.lcd = cfg.lcd                       # 잠긴 핀 계산 (핀맵·대시보드·LCD 편집기)
        self.warnings: list[str] = []
        gcfg = build_gpio(self.base, state, cfg.lcd, self.warnings)
        self.cfg = gcfg
        self.state = state
        self.clock, self.wall = clock, wall
        self.notify = notify or (lambda t, b: None)
        self.events: deque = deque()
        self.listeners: list[Callable] = []
        if backend is None:
            backend = FakeBackend(error="--no-gpio") if no_gpio else make_backend(gcfg.enabled)
        self.zero = zero                          # zero.fleet.ZeroFleet 또는 ZeroLink 하나 (없으면 None)
        if zero is not None:
            from ..zero.backend import RoutingBackend, ZeroBackend
            backend = RoutingBackend(backend, ZeroBackend(zero))
        self.triggers: deque = deque()            # 다른 스레드에서 온 연결 사건 ("zero:online", "usb:added" …)
        self.calls: deque = deque()               # 다른 스레드에서 넘긴 일 fn(now) (MQTT 장면·동작·알림)
        self.stats = PinStats({p.name: p.mode for p in gcfg.pins})
        self.stats_path = Path(stats_path) if stats_path else default_stats_path()
        self.stats.load(self.stats_path)
        self.log = PinLog(log_dir or default_log_dir(), {p.name: p.pin for p in gcfg.pins},
                          enabled=gcfg.stats.pinlog and state.pinlog_on, keep_days=gcfg.stats.keep_days)
        self.gpio = GpioManager(gcfg, backend, clock=clock, wall=wall, on_event=self.events.append,
                                on_button=lambda cmd: (ui or (lambda c: None))(f"button:{cmd}"),
                                on_notice=self._notice)
        if zero is not None:
            zero.on_remote = lambda name, level, angle: self.gpio.remote_state(name, level, angle)
        self.poller = PinctrlPoller(self.gpio, **({"runner": pinctrl_runner} if pinctrl_runner else {}),
                                    clock=clock, wall=wall)
        self.fan = FanService(self.gpio, gcfg.fan, state.fan_mode,
                              **({"read_temp": read_temp} if read_temp else {}))
        self.scenes = SceneRunner(self.gpio, gcfg.scenes)
        self.actions = ActionRunner(self.gpio, self.scenes, ui=ui, notify=self.notify)
        self.ticker = MinuteTicker()
        self._seqs: dict[str, list] = {}         # 핀 → [단계들, 다음 번호, 다음 시각, 출처] (모스 보내기)
        from ..binds import BindEngine
        self.config_binds = tuple(getattr(cfg, "binds", ()))
        self.binds = BindEngine(self.actions, clock=clock, wall=wall, gpio=self.gpio,
                                read_temp=read_temp or read_cpu_temp, long_s=gcfg.buttons.long_s)
        self.warnings += self.binds.set_binds(self.config_binds, state.binds)
        self.listeners.append(self.binds.on_pin_event)
        self._next_save = clock() + SAVE_EVERY_S
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.drain()

    # ── LCD에서 바꾼 GPIO 설정 적용 ──
    def rebuild(self) -> list[str]:
        """상태 파일의 LCD 설정이 바뀌었을 때 핀·버튼·팬·장면을 다시 맞춘다. 경고 목록을 돌려준다."""
        warns: list[str] = []
        gcfg = build_gpio(self.base, self.state, self.lcd, warns)
        with self._lock:
            self.gpio.reconfigure(gcfg)
            self.cfg = gcfg
            for p in gcfg.pins:
                self.stats.mode_of[p.name] = p.mode
                self.log.gpio_of[p.name] = p.pin
            self.fan.cfg = gcfg.fan
            self.scenes.scenes = {s.name: s for s in gcfg.scenes}
            self.drain()
        self.binds.long_s = gcfg.buttons.long_s
        warns += self.binds.set_binds(self.config_binds, self.state.binds)
        self.warnings = warns
        return warns

    # ── 핀 켜고 끄기 줄 (모스 보내기) ──
    def sequence(self, pin: str, steps, source: str = "morse", now: float | None = None) -> str | None:
        """[(켜짐?, 초), …]를 차례로. 같은 핀에 하던 줄은 멈춘다."""
        spec = self.gpio.spec(pin)
        if spec is None:
            return f"'{pin}' 핀이 없어요"
        if spec.mode not in ("out", "pwm", "buzzer"):
            return f"'{spec.title}'은 켜고 끌 수 있는 핀이 아니에요"
        now = self.clock() if now is None else now
        with self._lock:
            self._seqs[pin] = [list(steps), 0, now, source]
        return None

    def sequencing(self, pin: str) -> bool:
        return pin in self._seqs

    def stop_sequence(self, pin: str, source: str = "lcd", now: float | None = None) -> bool:
        """하던 켜고 끄기 줄을 멈추고 핀을 끈다. 하던 줄이 있었으면 True."""
        with self._lock:
            had = self._seqs.pop(pin, None) is not None
        if had:
            self.gpio.set(pin, "off", source, self.clock() if now is None else now)
        return had

    def _tick_seqs(self, now: float) -> None:
        for pin, seq in list(self._seqs.items()):
            steps, i, nxt, source = seq
            while i < len(steps) and now >= nxt:
                on, dur = steps[i]
                self.gpio.set(pin, "on" if on else "off", source, nxt, quiet=True)
                nxt += dur
                i += 1
            seq[1], seq[2] = i, nxt
            if i >= len(steps) and now >= nxt:
                self.gpio.set(pin, "off", source, now)
                del self._seqs[pin]

    def is_lcd_pin(self, name: str) -> bool:
        """LCD에서 만든 핀인지 (고칠 수 있는지). 제로 핀은 모두 LCD에서 만든다."""
        from ..zero.backend import short_name, zero_slot
        from .userdefs import pin_slot
        slot = zero_slot(name)
        if slot:
            short = short_name(name)
            return any(isinstance(d, dict) and d.get("name") == short and pin_slot(d) == slot
                       for d in self.state.zero_pins)
        return any(isinstance(d, dict) and d.get("name") == name for d in self.state.gpio_pins) \
            and self.cfg.editable(f"pin:{name}")

    def trigger(self, key: str) -> None:
        """연결 사건을 서비스 스레드로 ("zero:online", "usb:added", "wifi:down" …)."""
        self.triggers.append(key)

    def post(self, fn: Callable[[float], None]) -> None:
        """일 하나를 서비스 스레드로 (다음 tick에서 잠금 안에서 fn(now))."""
        self.calls.append(fn)

    def is_lcd_scene(self, name: str) -> bool:
        return any(isinstance(d, dict) and d.get("name") == name for d in self.state.gpio_scenes) \
            and self.cfg.editable(f"scene:{name}")

    def reload_binds(self) -> list[str]:
        return self.binds.set_binds(self.config_binds, self.state.binds)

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
            while self.calls:
                fn = self.calls.popleft()
                try:
                    fn(now)
                except Exception:                 # 넘겨받은 일 하나가 서비스를 멈추지 않게
                    log.exception("넘겨받은 일 오류")
            while self.triggers:
                self.binds.fire(self.triggers.popleft(), now)
            self.gpio.tick(now)
            self.scenes.tick(now)
            self.fan.tick(now)
            self._tick_seqs(now)
            self.binds.tick(now)
            for minute in self.ticker.step(wall):
                self.binds.on_minute(minute)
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
