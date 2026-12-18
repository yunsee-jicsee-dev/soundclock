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
from .clocks import ClockEngine
from .config import State, save_state
from .desktop.copy import for_lang
from .i18n import strings
from .notecmd import NoteCommandTracker, Trigger
from .render.pages import H, SETTINGS_ITEMS, W, setting_value_text
from .render.screen import ScreenController, SettingsChange
from .sound import morse, tones
from .sound.morse import morse_audio
from .sound.listen import SoundCommands
from .sound.out import SoundOut
from .ui.registry import Services

log = logging.getLogger(__name__)

ANALYSIS_WAIT_S = 0.03
SMOOTH_FPS = 60          # 부드러운 움직임: 움직이는 동안 LCD 프레임 수
SETTING_KEYS = ("theme", "source", "notes_enabled", "auto_page", "backlight", "language",
                "fan_mode", "pinlog_on", "schedules", "gpio_pins", "gpio_scenes", "gpio_buttons", "gpio_fan",
                "binds", "volume", "clap_on", "clap_db", "knock_db", "knocks", "morse_out", "morse_wpm",
                "morse_type", "alarms", "home_face", "chime", "alarm_sound", "alarm_pin", "snooze_min",
                "sunrise_pin", "sunrise_min", "timer_s", "pomo", "world", "favorites",
                "zero_on", "zero_off_mode", "zero_pins", "zero_count", "net_notify", "menu_style", "status_bar",
                "counter",
                "smooth_motion")
GPIO_DEF_KEYS = ("gpio_pins", "gpio_scenes", "gpio_buttons", "gpio_fan", "zero_pins")
LCD_ACTIONS = {"home": "home", "menu": "menu", "back": "back", "next": "right", "prev": "left"}


class App:
    def __init__(self, cfg, state: State, state_path, *, display, audio, keyboard, vk, notifier, core, fonts,
                 clock=time.monotonic, wall=datetime.now, hub=None, speaker=None, zero=None, net=None, mqtt=None):
        self.cfg, self.state, self.state_path = cfg, state, state_path
        self.display, self.audio, self.keyboard, self.vk, self.notifier = display, audio, keyboard, vk, notifier
        self.core, self.fonts, self.clock, self.wall = core, fonts, clock, wall
        self.hub = hub
        from .zero.fleet import ZeroFleet
        self.zeros = ZeroFleet.of(zero)      # 제로 여러 대 (ZeroFleet, 없으면 None)
        self.zero = self.zeros.link(1) if self.zeros is not None else None     # 제로 1 (예전 이름)
        self.net = net                       # net.monitor.NetMonitor (없으면 None)
        self.mqtt = mqtt                     # iot.hass.HassBridge (없으면 None)
        self.speaker = speaker if speaker is not None else SoundOut(volume=state.volume, clock=clock)
        self.listen = SoundCommands(state, fire=(hub.binds.fire if hub is not None else None),
                                    melodies=self._melodies, morse_wanted=self._morse_wanted,
                                    on_save=self._listen_save, on_letter=self._morse_letter, a4=cfg.audio.a4_hz)
        self._buf_seen = 0
        self.clocks = ClockEngine(state, save=lambda k, v: self._apply_change(SettingsChange(k, v), self.clock()),
                                  notify=self._clock_notify, play=lambda kind: self.speaker.play(tones.make(kind)),
                                  fire=(hub.binds.fire if hub is not None else None),
                                  set_pin=self._clock_pin, pin_value=self._clock_pin_value,
                                  on_ring=self._on_ring)
        from .sound.rewind import Rewind
        self.rewind = Rewind()
        self.svc = Services(hub=hub, speaker=self.speaker, listen=self.listen, cfg=cfg, clocks=self.clocks,
                            zero=self.zero, zeros=self.zeros, net=net, mqtt=mqtt, audio=audio, rewind=self.rewind,
                            app=self)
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
        self._wake = threading.Event()             # 화면 일이 들어오면 LCD 루프를 바로 깨운다 (키 반응 빠르게)
        self._threads: list[threading.Thread] = []
        self._show_error_logged = False
        if hub is not None:
            hub.actions.handlers.update(key=self._act_key, sound=self._act_sound, morse=self._act_morse,
                                        timer=self._act_clock("timer"), stopwatch=self._act_clock("stopwatch"),
                                        alarm=self._act_clock("alarm"))
            hub.binds.sound_blocked = self.sound_blocked
        if self.zeros is not None:
            self.zeros.on_state = self._on_zero_state
            self.zeros.on_toast = self._on_zero_toast
        if net is not None:
            net.on_event = self._on_net_event
            if self.zeros is not None:
                net.on_ifaces = self.zeros.iface_changed
        if mqtt is not None:
            mqtt.notify = self.on_gpio_notice           # HA → 알림 (서비스 스레드에서)
            mqtt.lang = lambda: self.state.language

    # ── 제로·네트워크 (연결 스레드·감시 스레드에서) ──
    def _on_zero_state(self, slot: int, online: bool, path: str) -> None:
        from .net.text import zero_toast
        from .zero.fleet import event_name
        from .zero.names import slotify
        if self.hub is not None:
            self.hub.trigger(f"{event_name(slot)}:{'online' if online else 'offline'}")
        lang = self.state.language
        title, body = zero_toast(online, path, lang)
        if self.zeros is not None and self.zeros.multi:
            title = slotify(title, slot, lang)
        self._on_screen(lambda t: self.screen.toast(title, body, t))
        if not online:
            self.notifier.show(title, body)

    def _on_zero_toast(self, slot: int, title: str, body: str) -> None:
        from .net.text import msg
        from .zero.names import slotify
        lang = self.state.language
        t, b = msg(title, lang), msg(body, lang)
        if self.zeros is not None and self.zeros.multi:
            t = slotify(t, slot, lang)
        self._on_screen(lambda now: self.screen.toast(t, b, now))

    def _on_net_event(self, ev) -> None:
        from .net.text import event_toast
        if ev.key and self.hub is not None:
            self.hub.trigger(ev.key)
        msg = event_toast(ev, self.state.language)
        if msg is None:
            return
        if ev.kind == "hijack":
            self.notifier.show(*msg)                 # 알림을 꺼도 이것은 알린다 (인터넷이 끊길 수 있다)
        elif not self.state.net_notify:
            return
        self._on_screen(lambda t: self.screen.toast(msg[0], msg[1], t))

    def sound_blocked(self, now: float | None = None) -> bool:
        """소리 명령을 멈출 때: 입력이 Pi 소리이거나, 우리가 소리를 내는 중(과 그 뒤 0.3초), 알람이 울리는 중."""
        return self.state.source != "mic" or self.speaker.busy(now) or self.clocks.ring is not None

    # ── 시계 ──
    def _clock_notify(self, title: str, body: str, card: bool) -> None:
        self.screen.toast(title, body, self.clock())
        if card:
            self.notifier.show(title, body)

    def _clock_pin(self, name: str, value: str) -> str | None:
        if self.hub is None:
            return "GPIO가 꺼져 있어요"
        return self.hub.gpio.set(name, value, "alarm", self.clock())

    def _clock_pin_value(self, name: str) -> str | None:
        if self.hub is None or self.hub.gpio.spec(name) is None:
            return None
        return self.hub.gpio.value(name)

    def _on_ring(self, ring) -> None:
        self.screen.ring = ring

    def _act_clock(self, kind: str):
        """연결 동작 timer:·stopwatch:·alarm: (서비스 스레드에서) → 화면 스레드로."""
        def run(arg: str, source: str, now: float) -> str | None:
            self._on_screen(lambda t: self.clock_cmd(kind, arg, t))
            return None
        return run

    def clock_cmd(self, kind: str, arg: str, now: float) -> str | None:
        c = self.clocks
        if kind == "alarm":
            if arg == "snooze":
                c.snooze(now)
            else:
                c.stop_ring(now)
        elif kind == "timer":
            if arg.isdigit():
                c.timer_start(now, int(arg) * 60)
            elif arg == "toggle":
                c.timer_toggle(now)
            elif arg == "reset":
                c.timer_reset()
        elif kind == "stopwatch":
            c.sw_action(arg, now)
        elif kind == "pomodoro":
            {"toggle": lambda: c.pomo_toggle(now), "next": lambda: c.pomo_next(now),
             "reset": c.pomo_reset}.get(arg, lambda: None)()
        return None

    # ── 소리 명령 도우미 ──
    def _melodies(self) -> list:
        if self.hub is None:
            return []
        return [tuple(b.when.arg.split()) for b in self.hub.binds.binds if b.when.kind == "melody" and b.enabled]

    def _morse_wanted(self) -> bool:
        return self.hub is not None and any(b.when.kind == "morse" and b.enabled for b in self.hub.binds.binds)

    def _listen_save(self, key: str, value) -> None:
        """듣기(분석 스레드)에서 저장할 것 (비밀 박자): 화면 스레드에서 적용한다."""
        self._on_screen(lambda now: self._apply_change(SettingsChange(key, value), now))

    def _morse_letter(self, ch: str) -> None:
        if self.state.morse_type and self.vk is not None and ch.isalnum():
            try:
                self.vk.tap(f"KEY_{ch}")
            except OSError:
                pass

    def _act_sound(self, arg: str, source: str, now: float) -> str | None:
        self.speaker.play(tones.make(arg))
        return self.speaker.error or None

    def _act_morse(self, arg: str, source: str, now: float) -> str | None:
        return self.send_morse(arg, now)

    def send_morse(self, text: str, now: float | None = None) -> str | None:
        steps = morse.timings(text, self.state.morse_wpm)
        if not steps:
            return "보낼 글자가 없어요"
        out = self.state.morse_out
        if out == "speaker":
            self.speaker.play(morse_audio(steps))
            return self.speaker.error or None
        if self.hub is None:
            return "GPIO가 꺼져 있어요"
        return self.hub.sequence(out, steps, "morse", now)

    def _act_key(self, arg: str, source: str, now: float) -> str | None:
        if self.vk is None:
            return "가상 키보드가 없어요"
        self.vk.tap(arg)
        return None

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
            self._wake.set()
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
        if self.hub is not None:
            self.hub.binds.fire(f"note:{t.letter}")

    # ── LCD 조작 ──────────────────────────────────────────────────────
    def on_key_command(self, cmd: str) -> None:
        """키보드 스레드에서 불린다."""
        self.handle_lcd_command(cmd, self.clock())

    def handle_lcd_command(self, cmd: str, now: float) -> None:
        """키보드(조작 모드), GPIO 버튼("button:<키>"), 동작(open:·lcd:·theme:)에서 온 명령."""
        if cmd == "toggle" and self.clocks.ring is not None:     # 울리는 동안 Scroll Lock·Pause = 끄기
            self._on_screen(lambda t: self.clocks.stop_ring(t))
            return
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
        elif cmd.startswith(("open:", "lcd:", "theme:", "alarm:", "timer:", "stopwatch:", "pomodoro:")):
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
        elif kind == "morse":
            err = self.send_morse(arg, now)
            if err:
                self.screen.toast("모스" if self.state.language != "zh" else "摩尔斯", err, now)
        elif kind == "sound":
            self._act_sound(arg, "lcd", now)
        elif kind in ("alarm", "timer", "stopwatch", "pomodoro"):
            self.clock_cmd(kind, arg, now)

    def _apply_if(self, ch: SettingsChange | None) -> None:
        if ch is not None:
            self.apply_setting(ch)

    def _apply_change(self, ch, now: float) -> None:
        if isinstance(ch, (list, tuple)):              # 편집기 하나가 설정 여러 개를 저장할 때
            for c in ch:
                self._apply_change(c, now)
            return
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
        elif ch.key == "favorites":
            self.screen.navigator.replace_favorites(self.screen.effective_favorites())
        elif ch.key in GPIO_DEF_KEYS and self.hub is not None:
            for w in self.hub.rebuild():
                log.warning("%s", w)
        elif ch.key == "binds" and self.hub is not None:
            for w in self.hub.reload_binds():
                log.warning("%s", w)
        elif ch.key == "zero_on" and self.zeros is not None:
            self.zeros.set_enabled(bool(ch.value))
        elif ch.key == "zero_off_mode" and self.zeros is not None:
            self.zeros.set_off_mode(str(ch.value))
        elif ch.key == "zero_count" and self.zeros is not None:
            self.zeros.set_count(int(ch.value))
            if self.mqtt is not None:
                self.mqtt.zeros_changed()
        elif ch.key == "volume":
            self.speaker.volume = float(ch.value)
        elif ch.key in ("clap_db", "knock_db"):
            self.listen.set_sensitivity(**{ch.key: float(ch.value)})

    def on_mic_status(self, status: str) -> None:
        if status == "missing" and self._mic_status != "missing":
            self.notifier.show(*self.copy.MIC_MISSING)
        self._mic_status = status

    # ── 한 단계씩 (스레드 루프와 시뮬레이션이 같이 씀) ─────────────────────
    def analysis_step(self, now: float, dt: float) -> Trigger | None:
        frame = self.analyzer.process(self.audio.buf, now, dt, self.audio.last_audio_at)
        blocked = self.sound_blocked(now)
        buf = self.audio.buf
        total = buf.total_written
        fresh = min(total - self._buf_seen, 8192)
        self._buf_seen = total
        chunk = buf.latest(fresh) if fresh > 0 else None
        try:
            self.listen.step(frame, chunk, now, blocked)
        except Exception:
            log.exception("소리 명령 오류")
        try:
            self.rewind.feed(chunk)
        except Exception:
            log.exception("되감기 녹음 오류")
        notes_on = self.notes_enabled and not blocked and not self.listen.focused("morse", now)
        trig = self.tracker.update(frame, now, notes_on)
        self.hold_progress = self.tracker.hold_progress
        self.latest = frame
        if self.clocks.ring is not None and frame is not None:
            voiced = bool(frame.voiced) and not frame.stale and self.state.source == "mic"
            if self.clocks.whistle(voiced, dt, now, quiet=not self.speaker.busy(now)):
                self._on_screen(lambda t: self.clocks.stop_ring(t, "whistle"))
        if self.hub is not None and frame is not None:
            try:
                self.hub.gpio.follow_update(frame.overall, frame.voiced, now)
                if not frame.stale and not blocked:
                    self.hub.binds.update_loud(frame.level_db, now)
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
        wall = self.wall()
        try:
            self.clocks.tick(now, wall)
        except Exception:
            log.exception("시계 오류")
        router = getattr(self.keyboard, "router", None)
        if router is not None:
            router.text_mode = self.screen.wants_text()
        fb = self.screen.frame(now, wall, self.latest, self.hold_progress, self.audio.status == "missing")
        while self.screen.tick_results:               # 화면 tick이 만든 설정 (예: 일이 끝난 뒤 저장)
            res = self.screen.tick_results.pop(0)
            try:
                if res.setting is not None:
                    self._apply_change(res.setting, now)
                if res.ui:
                    self._ui_cmd(res.ui, now)
            except Exception:
                log.exception("화면 결과 적용 오류")
        return fb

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
        self.speaker.start()
        if self.hub is not None:
            self.hub.start()
            self.hub.binds.fire("start")
        if self.net is not None:
            self.net.start()
        if self.zeros is not None:
            self.zeros.start()
        if self.mqtt is not None:
            self.mqtt.start()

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

    def frame_period(self) -> float:
        """다음 프레임까지 (초). 평소 config [lcd] fps, 움직이는 동안은 60fps (부드러운 움직임 · C 코어일 때)."""
        fast_core = getattr(self.core, "name", "") == "c"
        fps = self.cfg.lcd.fps if fast_core else min(self.cfg.lcd.fps, 30)
        if fast_core and getattr(self.state, "smooth_motion", True):
            try:
                if self.screen.animating:
                    fps = max(fps, SMOOTH_FPS)
            except Exception:
                log.exception("움직임 확인 오류")
        return 1.0 / max(1, fps)

    def _lcd_loop(self) -> None:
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
            period = self.frame_period()
            next_t += period
            wait = next_t - self.clock()
            if wait < -period:
                next_t = self.clock()
            elif wait > 0:
                if self._wake.wait(wait):               # 키가 들어오면 기다리지 않고 바로 다음 프레임
                    self._wake.clear()
                    next_t = self.clock()

    def stop(self) -> None:
        if self._stop_evt.is_set():
            return
        self._stop_evt.set()
        self._wake.set()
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
        try:
            self.speaker.close()
        except Exception:
            log.exception("스피커 정리 오류")
        if self.mqtt is not None:                       # 먼저: HA에 "꺼짐(offline)"을 알리고 끊는다
            try:
                self.mqtt.stop()
            except Exception:
                log.exception("MQTT 정리 오류")
        if self.zeros is not None:                      # GPIO보다 먼저: 제로 핀은 제로의 "끊기면" 설정을 따른다
            self.zeros.on_state = None
            try:
                self.zeros.stop()
            except Exception:
                log.exception("제로 연결 정리 오류")
        if self.net is not None:
            try:
                self.net.stop()
            except Exception:
                log.exception("네트워크 감시 정리 오류")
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
