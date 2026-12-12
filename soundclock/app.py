"""앱 조립: 소리 → 분석 → 음 명령/화면, 키보드 → LCD 조작, 알림.

스레드: 소리(AudioSource), 분석, LCD, 키보드(KeyboardManager), 그리고 GTK 메인.
ScreenController는 LCD 스레드에서만 만진다 — start() 뒤에는 다른 스레드의 화면 작업이 대기열을 거친다.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from datetime import datetime

import numpy as np

from .actions import run_detached
from .analysis import Analyzer
from .config import State, save_state
from .desktop.copy import for_lang
from .i18n import strings
from .notecmd import NoteCommandTracker, Trigger
from .render.pages import H, SETTINGS_ITEMS, W, setting_value_text
from .render.screen import ScreenController, SettingsChange
from .ui.registry import Services

log = logging.getLogger(__name__)

ANALYSIS_WAIT_S = 0.03
SETTING_KEYS = ("theme", "source", "notes_enabled", "auto_page", "backlight", "language",
                "fan_mode", "pinlog_on", "schedules")
LCD_ACTIONS = {"home": "home", "menu": "menu", "back": "back", "next": "right", "prev": "left"}


class App:
    def __init__(self, cfg, state: State, state_path, *, display, audio, keyboard, vk, notifier, core, fonts,
                 clock=time.monotonic, wall=datetime.now, hub=None):
        self.cfg, self.state, self.state_path = cfg, state, state_path
        self.display, self.audio, self.keyboard, self.vk, self.notifier = display, audio, keyboard, vk, notifier
        self.core, self.fonts, self.clock, self.wall = core, fonts, clock, wall
        self.hub = hub
        self.svc = Services(hub=hub)
        self.screen = ScreenController(core, fonts, state, cfg.ui, intro=True, svc=self.svc)
        self.analyzer = Analyzer(cfg.audio)
        self.tracker = NoteCommandTracker(cfg.notes)
        self.lcd_mode = False
        self.hold_progress = 0.0
        self.latest = None
        self._mic_status: str | None = None
        self._status_seen: str | None = None
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._started = False
        self._stop_evt = threading.Event()
        self._threads: list[threading.Thread] = []
        self._show_error_logged = False

    # ── 상태 ──────────────────────────────────────────────────────────
    @property
    def notes_enabled(self) -> bool:
        return self.state.notes_enabled and self.state.source == "mic"

    @property
    def copy(self):
        """지금 언어의 알림 문구."""
        return for_lang(self.state.language)

    def _on_screen(self, fn) -> None:
        """화면 작업: start() 뒤에는 LCD 스레드 대기열로, 그 전(테스트·시뮬레이션)에는 바로."""
        if self._started:
            self._queue.put(fn)
        else:
            fn(self.clock())

    # ── 음 명령 ───────────────────────────────────────────────────────
    def handle_trigger(self, t: Trigger) -> None:
        if self.vk is not None:
            try:
                self.vk.tap(t.key)
            except OSError as e:
                log.warning("가상 키 %s를 못 눌렀어요: %s", t.key, e)
        c = self.copy
        sol = strings(self.state.language)["solfege"].get(t.letter, t.solfege)
        argv = self.cfg.notes.run.get(t.letter)
        if argv:
            if run_detached(argv):
                self.notifier.show(*c.note_trigger(sol, t.key, t.note_name, t.hz, os.path.basename(argv[0])))
            else:
                self.notifier.show(*c.run_failed(sol, t.key))
        else:
            self.notifier.show(*c.note_trigger(sol, t.key, t.note_name, t.hz, None))
        title, body = c.lcd_trigger(t.note_name, t.key)
        self._on_screen(lambda now: self.screen.toast(title, body, now))

    # ── LCD 조작 ──────────────────────────────────────────────────────
    def on_key_command(self, cmd: str) -> None:
        """키보드 스레드에서 불린다."""
        self.handle_lcd_command(cmd, self.clock())

    def handle_lcd_command(self, cmd: str, now: float) -> None:
        """키보드(조작 모드), GPIO 버튼("button:<키>"), 동작(open:·lcd:·theme:)에서 온 명령."""
        if cmd in ("toggle", "exit"):
            on = (not self.lcd_mode) if cmd == "toggle" else False
            if on == self.lcd_mode:
                return
            self.lcd_mode = on
            self._on_screen(lambda t: self.screen.set_lcd_mode(on))
            self.notifier.show(*(self.copy.LCD_MODE_ON if on else self.copy.LCD_MODE_OFF))
        elif cmd.startswith("button:"):                 # GPIO 버튼은 조작 모드가 아니어도 된다
            key = cmd[7:]
            self._on_screen(lambda t: self._screen_cmd(key, t))
        elif cmd.startswith(("open:", "lcd:", "theme:")):
            self._on_screen(lambda t: self._ui_cmd(cmd, t))
        else:
            self._on_screen(lambda t: self._screen_cmd(cmd, t))

    def _screen_cmd(self, cmd: str, now: float) -> None:
        res = self.screen.command(cmd, now)
        if res.setting is not None:
            self._apply_change(res.setting, now)
        if res.ui:
            self._ui_cmd(res.ui, now)
        if res.exit_mode and self.lcd_mode:             # 홈에서 뒤로 = 조작 모드 끝
            if self.keyboard is not None:
                try:
                    self.keyboard.on_mode(False)
                except Exception:
                    log.exception("키보드 모드를 끄지 못했어요")
            self.handle_lcd_command("exit", now)

    def _ui_cmd(self, cmd: str, now: float) -> None:
        kind, _, arg = cmd.partition(":")
        if kind == "open":
            self.screen.open(arg, now)
        elif kind == "lcd" and arg in LCD_ACTIONS:
            self._screen_cmd(LCD_ACTIONS[arg], now)
        elif kind == "theme":
            if arg in ("next", "prev"):
                ch = self.screen.command("down" if arg == "next" else "up", now).setting
                if ch is None or ch.key != "theme":         # 화면이 ↑↓를 쓰면 직접 바꾼다
                    ch = self.screen._theme_step(1 if arg == "next" else -1, now)
            else:
                ch = self.screen.set_theme(int(arg), now)
            self._apply_change(ch, now)

    def _apply_if(self, ch: SettingsChange | None) -> None:
        if ch is not None:
            self.apply_setting(ch)

    def _apply_change(self, ch: SettingsChange, now: float) -> None:
        self.apply_setting(ch)
        if ch.key in SETTINGS_ITEMS:
            label = strings(self.state.language)["settings"][SETTINGS_ITEMS.index(ch.key)]
            self.screen.toast(*self.copy.lcd_setting(label, setting_value_text(ch.key, self.state)), now)

    def _enter(self, now: float) -> None:
        ch = self.screen.enter(now)
        if ch is not None:
            self._apply_change(ch, now)

    def on_gpio_notice(self, title: str, body: str) -> None:
        """GPIO 묶음 알림 (서비스 스레드에서): 데스크톱 카드 + LCD 토스트."""
        self.notifier.show(title, body)
        self._on_screen(lambda t: self.screen.toast(title, body, t))

    def apply_setting(self, ch: SettingsChange) -> None:
        if ch.key not in SETTING_KEYS:
            log.warning("알 수 없는 설정 %s", ch.key)
            return
        setattr(self.state, ch.key, ch.value)
        try:
            save_state(self.state, self.state_path)
        except OSError as e:
            log.warning("상태를 저장하지 못했어요: %s", e)
        if ch.key == "source":
            self.audio.restart()
        elif ch.key == "backlight":
            self.display.backlight(bool(ch.value))
        elif ch.key == "notes_enabled" and not ch.value:
            self.notifier.show(*self.copy.NOTES_OFF)
        elif ch.key == "fan_mode" and self.hub is not None:
            self.hub.fan.set_mode(ch.value, self.clock())
        elif ch.key == "pinlog_on" and self.hub is not None:
            self.hub.set_pinlog(bool(ch.value))

    def on_mic_status(self, status: str) -> None:
        if status == "missing" and self._mic_status != "missing":
            self.notifier.show(*self.copy.MIC_MISSING)
        self._mic_status = status

    # ── 한 단계씩 (스레드 루프와 시뮬레이션이 같이 씀) ─────────────────────
    def analysis_step(self, now: float, dt: float) -> Trigger | None:
        frame = self.analyzer.process(self.audio.buf, now, dt, self.audio.last_audio_at)
        trig = self.tracker.update(frame, now, self.notes_enabled)
        self.hold_progress = self.tracker.hold_progress
        self.latest = frame
        if self.hub is not None and frame is not None:
            try:
                self.hub.gpio.follow_update(frame.overall, frame.voiced, now)
            except Exception:
                log.exception("follow 오류")
        if trig is not None:
            self.handle_trigger(trig)
        status = self.audio.status
        if status != self._status_seen:
            self._status_seen = status
            self.on_mic_status(status)
        return trig

    def render_step(self, now: float) -> np.ndarray:
        while True:
            try:
                fn = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn(now)
            except Exception:
                log.exception("화면 작업 오류")
        return self.screen.frame(now, self.wall(), self.latest, self.hold_progress, self.audio.status == "missing")

    # ── 스레드 ────────────────────────────────────────────────────────
    def start(self) -> None:
        self._started = True
        self.display.backlight(self.state.backlight)
        self.audio.start()
        for name, target in (("soundclock-analysis", self._analysis_loop), ("soundclock-lcd", self._lcd_loop)):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        if self.keyboard is not None:
            self.keyboard.start()
        if self.hub is not None:
            self.hub.start()

    def _analysis_loop(self) -> None:
        buf = self.audio.buf
        last_total = buf.total_written
        last_t = self.clock()
        while not self._stop_evt.is_set():
            deadline = self.clock() + ANALYSIS_WAIT_S
            while (buf.total_written - last_total < Analyzer.HOP and self.clock() < deadline
                   and not self._stop_evt.is_set()):
                time.sleep(0.003)
            now = self.clock()
            last_total = buf.total_written
            try:
                self.analysis_step(now, now - last_t)
            except Exception:
                log.exception("분석 오류")
            last_t = now

    def _lcd_loop(self) -> None:
        fps = self.cfg.lcd.fps if getattr(self.core, "name", "") == "c" else min(self.cfg.lcd.fps, 30)
        period = 1.0 / max(1, fps)
        next_t = self.clock()
        while not self._stop_evt.is_set():
            now = self.clock()
            try:
                fb = self.render_step(now)
                self.display.show(self.core.pack_be(fb))
            except OSError as e:
                if not self._show_error_logged:
                    log.error("LCD로 보내지 못했어요: %s", e)
                    self._show_error_logged = True
            except Exception:
                log.exception("LCD 프레임 오류")
            next_t += period
            wait = next_t - self.clock()
            if wait < -period:
                next_t = self.clock()
            elif wait > 0:
                self._stop_evt.wait(wait)

    def stop(self) -> None:
        if self._stop_evt.is_set():
            return
        self._stop_evt.set()
        if self.keyboard is not None:
            try:
                self.keyboard.stop()
            except Exception:
                log.exception("키보드 정리 오류")
        try:
            self.audio.stop()
        except Exception:
            log.exception("소리 입력 정리 오류")
        for t in self._threads:
            t.join(timeout=2.0)
        if self.hub is not None:
            try:
                self.hub.close()                        # 출력 끄고 통계·기록 저장
            except Exception:
                log.exception("GPIO 정리 오류")
        try:
            self.display.show(bytes(W * H * 2))
            self.display.backlight(False)
        except Exception:
            log.exception("LCD 정리 오류")
        if self.vk is not None:
            try:
                self.vk.close()
            except Exception:
                pass
