"""LCD 화면 상태: 페이지 넘김·토스트·자동 전환·크로스페이드·막대 부드럽게·각종 모션 효과.

LCD 스레드에서만 쓴다. 애니메이션은 프레임마다 잘라 낸 dt(최대 0.1초)를 쌓아서 돌리고,
벽시계(wall)는 시계 페이지 표시에만 쓴다 — 부팅 뒤 NTP로 시간이 튀어도 모션은 튀지 않는다.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from .. import dsp
from ..analysis import AnalysisFrame
from ..config import State, UiConfig
from ..i18n import next_lang, strings
from ..ui.base import Outcome, draw_error, draw_hints, draw_title
from ..ui.motion import QUICK, SNAPPY, Spring
from ..ui.nav import Move, Nav, entry_id
from ..ui.registry import CLASSIC, Registry, Services
from .pages import (H, SETTINGS_ITEMS, W, View, clock_text, draw_dots, draw_mic, render_badge, render_classic,
                    render_frame_flash, render_intro, render_toast, setting_value_text)
from .themes import THEMES

log = logging.getLogger(__name__)

SLIDE_S = 0.38
TOAST_IN_S = 0.25
TOAST_HOLD_S = 1.6
TOAST_OUT_S = 0.3
FADE_S = 0.2
AUTO_ON_S = 1.0
AUTO_OFF_S = 10.0
MANUAL_HOLD_S = 30.0
PEAK_FALL = 0.5
SEL_S = 0.18            # (예전) 설정 선택 막대 시간 — 지금은 스프링 QUICK (약 0.2초)
SWITCH_KEYS = ("notes_enabled", "auto_page", "backlight")      # 설정 화면에서 스위치로 그리는 줄
ROLL_S = 0.24           # 값이 굴러 바뀌는 시간
FLASH_S = 0.35          # Enter 번쩍임
DIGIT_FADE_S = 0.4      # 닉시 숫자 크로스페이드
BADGE_S = 0.22          # "조작" 배지 들어오고 나가기
MODE_FLASH_S = 0.45     # 조작 모드 켤 때 테두리 번쩍임
INTRO_S = 0.9           # 켤 때 CRT 효과
PARALLAX = 0.35         # 넘길 때 나가는 화면은 이 비율만큼만 움직임(깊이감)

MAX_DT = 0.1
MAX_TOASTS = 3
TOAST_TOP, TOAST_HIDDEN = 4, -30
N_BANDS = 32


@dataclass(frozen=True)
class SettingsChange:
    key: str          # "theme", "source", "notes_enabled", "auto_page", "backlight", "language"
    value: object


@dataclass
class CommandResult:
    setting: SettingsChange | None = None
    exit_mode: bool = False
    ui: str | None = None          # 화면이 부탁한 명령 ("theme:next" 등)


@dataclass
class Toast:
    title: str
    body: str


def _clamp01(p: float) -> float:
    return 0.0 if p < 0 else (1.0 if p > 1 else p)


def _ease_out(p: float) -> float:
    return 1.0 - (1.0 - _clamp01(p)) ** 3


def _ease_in(p: float) -> float:
    return _clamp01(p) ** 3


def _ease_out_back(p: float, s: float = 1.2) -> float:
    """살짝 지나쳤다가 돌아오는 부드러운 튕김."""
    x = _clamp01(p) - 1.0
    return 1.0 + (s + 1.0) * x ** 3 + s * x ** 2


class ScreenController:
    def __init__(self, core, fonts, state: State, ui: UiConfig, intro: bool = False,
                 svc: Services | None = None):
        self.core, self.fonts, self.state, self.ui = core, fonts, state, ui
        self.svc = svc or Services()
        self.registry = Registry(core, fonts, self.svc)
        self.navigator = Nav(state.favorites or ui.favorites, state)
        self.sliding = False
        self.slide_offset = 0
        self._slide_elapsed = 0.0
        self._slide_from = self.navigator.top
        self._slide_from_root = True
        self._slide_dir = 1
        self._idle = 0.0
        self._ctx: View | None = None
        self._slide_started = -math.inf      # nav를 막을지 판단하는 데만 쓰는 monotonic 시각
        self.toasts: list[Toast] = []
        from collections import deque as _deque
        self.activity = _deque(maxlen=100)      # 최근 알림 (wall, 제목, 본문): "최근 일" 앱
        self.svc.activity = self.activity
        self.tick_results: list = []          # tick에서 생긴 설정·화면 명령 (App이 가져가 적용한다)
        self.ring = None                       # clocks.Ring: 알람·타이머가 울리는 중이면 화면을 덮는다
        self._toast_elapsed = 0.0
        self.toast_y = TOAST_HIDDEN
        self.settings_sel = 0
        self._sel = Spring(0.0, QUICK)                 # 설정 선택 막대 (줄, 스프링)
        self._knobs = {k: Spring(1.0 if getattr(state, k) else 0.0, SNAPPY, 0.72) for k in SWITCH_KEYS}
        self.rolls: dict[str, list] = {}     # key → [예전 글자, 지난 시간]
        self._last_values: dict[str, str] = {}
        self._flash_elapsed = FLASH_S
        self._last_digits: str | None = None
        self._digit_prev: str | None = None
        self._digit_elapsed = DIGIT_FADE_S
        self.lcd_mode = False
        self._badge_elapsed = BADGE_S
        self._mode_flash_elapsed = MODE_FLASH_S
        self._intro_elapsed = 0.0 if intro else INTRO_S
        self.last_dt = 0.0
        self._last_now: float | None = None
        self.bars_level = np.zeros(N_BANDS)
        self.peaks = np.zeros(N_BANDS)
        self._eye = np.zeros(1)
        self._fade_from: tuple[int, str] | None = None     # (테마, 언어)
        self._fade_elapsed = 0.0
        self._last_lang = state.language
        self._voiced_s = 0.0
        self._quiet_s = 0.0
        self._since_manual = math.inf
        self._auto_entered = False
        self._page_a, self._page_b, self._theme_a, self._theme_b, self._out = (
            np.zeros((H, W), np.uint16) for _ in range(5))

    # ── 읽기용 ────────────────────────────────────────────────────────
    @property
    def sel_pos(self) -> float:
        return self._sel.value

    @property
    def animating(self) -> bool:
        """지금 무언가 움직이는 중인지 (부드러운 움직임이 켜져 있으면 이때만 LCD를 60fps로)."""
        if self.sliding or self._fade_from is not None or self.rolls:
            return True
        if self.toasts and not (TOAST_IN_S <= self._toast_elapsed < TOAST_IN_S + TOAST_HOLD_S):
            return True
        if (self._intro_elapsed < INTRO_S or self._badge_elapsed < BADGE_S or self._mode_flash_elapsed < MODE_FLASH_S
                or self._flash_elapsed < FLASH_S):
            return True
        if self._digit_prev is not None and self._digit_elapsed < DIGIT_FADE_S:
            return True
        if not self._sel.settled or not all(k.settled for k in self._knobs.values()):
            return True
        if self.registry.is_classic(self.navigator.top):
            return False
        scr = self.registry.get(self.navigator.top)
        return bool(getattr(scr, "moving", False))

    @property
    def flash(self) -> float:
        return 0.0 if self._flash_elapsed >= FLASH_S else 1.0 - _ease_out(self._flash_elapsed / FLASH_S)

    # ── 입력 ──────────────────────────────────────────────────────────
    def effective_favorites(self) -> tuple:
        """LCD에서 고른 즐겨찾기가 있으면 그것, 없으면 config.toml (기본 9칸)."""
        return tuple(self.state.favorites) or tuple(self.ui.favorites)

    @property
    def favorites(self) -> tuple:
        return self.navigator.favorites

    @property
    def top_id(self) -> str:
        return self.navigator.top_id

    def nav_delta(self, delta: int, now: float) -> None:
        if delta:
            self.command("right" if delta > 0 else "left", now)

    def nav(self, delta: int, now: float) -> None:      # 1차 이름 (테스트·시뮬레이터)
        self.nav_delta(delta, now)

    def goto(self, page: int, now: float) -> None:
        """숫자키: 그 즐겨찾기로 바로. 오른쪽에 있으면 오른쪽에서, 왼쪽에 있으면 왼쪽에서 들어온다."""
        self.command(f"page{page}", now)

    def up_down(self, delta: int, now: float) -> SettingsChange | None:
        return self.command("up" if delta < 0 else "down", now).setting

    def enter(self, now: float) -> SettingsChange | None:
        return self.command("enter", now).setting

    def _blocked(self, now: float) -> bool:
        return self.sliding and now - self._slide_started < SLIDE_S

    def _manual(self) -> None:
        self._since_manual = 0.0
        self._auto_entered = False

    def wants_text(self) -> bool:
        """지금 맨 위 화면이 글자 입력 칸인지 (키보드를 글자 입력 모드로)."""
        if self.ring is not None:
            return False
        return "text" in self.registry.uses(self.navigator.top)[0]

    def command(self, cmd: str, now: float) -> CommandResult:
        """키 명령 하나 (left·right·up·down·enter·back·home·menu·zero·pageN, 반복은 ":rep")."""
        self._idle = 0.0
        if self.ring is not None:                         # 알람·타이머 울림 창이 키를 먼저 받는다
            base = cmd.split(":")[0]
            if cmd.endswith(":rep"):
                return CommandResult()
            if base == "down" and self.ring.kind == "alarm":
                return CommandResult(ui="alarm:snooze")
            return CommandResult(ui="alarm:stop")
        top = self.navigator.top
        uses, repeat = self.registry.uses(top)
        base = cmd.split(":")[0]
        screen_key = (base in uses or (base.startswith("page") and "digits" in uses)
                      or (base in ("char", "bksp") and "text" in uses))
        if self._blocked(now) and not screen_key and base not in ("up", "down"):
            return CommandResult()
        was_root = self.navigator.at_root
        res = self.navigator.command(cmd, uses, repeat)
        if res.exit_mode:
            return CommandResult(exit_mode=True)
        if res.theme_delta:
            return CommandResult(setting=self._theme_step(res.theme_delta, now))
        if res.move is not None:
            self._begin_move(res.move, was_root, now)
            self._manual()
            return CommandResult()
        if res.to_screen is not None:
            return self._screen_key(top, res.to_screen, now)
        return CommandResult()

    def open(self, sid: str, now: float) -> bool:
        """동작 open:<앱>: 지금 화면 위에 쌓는다."""
        if sid == "home":
            mv = self.navigator.home()
            if mv:
                self._begin_move(mv, self.navigator.at_root, now)
            return True
        if not self.registry.known(sid):
            return False
        was_root = self.navigator.at_root
        entry = sid
        if not self.registry.ready(sid):
            from ..ui.base import ComingSoon
            entry = ComingSoon(self.core, self.fonts, self.svc, sid)
        self._begin_move(self.navigator.push(entry), was_root, now)
        self._manual()
        return True

    def _theme_step(self, delta: int, now: float) -> SettingsChange:
        old = self.state.theme
        new = (old + delta) % len(THEMES)
        self._fade_from, self._fade_elapsed = (old, self.state.language), 0.0
        self.state.theme = new
        s = strings(self.state.language)
        self.toast(s["theme_changed"], s["themes"][new], now)
        return SettingsChange("theme", new)

    def set_theme(self, new: int, now: float) -> SettingsChange:
        return self._theme_step((new - self.state.theme) % len(THEMES) or len(THEMES), now) \
            if new != self.state.theme else SettingsChange("theme", new)

    def _screen_key(self, entry, cmd: str, now: float) -> CommandResult:
        base = cmd.split(":")[0]
        if self.registry.is_classic(entry):
            if entry == "settings":
                return CommandResult(setting=self._settings_key(base, now))
            return CommandResult()
        scr = self.registry.get(entry)
        ctx = self._ctx_view(now)
        scr._lang = ctx.lang
        try:
            out = scr.key(cmd, ctx)
        except Exception:
            log.exception("화면 %s 키 오류", scr.app_id)
            self.toast(strings(self.state.language)["pages"][0], "오류가 났어요", now)
            return CommandResult()
        return self._outcome(out, now)

    def _outcome(self, out: Outcome | None, now: float) -> CommandResult:
        if out is None:
            return CommandResult()
        if out.toast:
            self.toast(out.toast[0], out.toast[1], now)
        was_root = self.navigator.at_root
        if out.push is not None:
            if out.pop:                                          # 바꾸기: 확인 창 등을 닫고 새 화면
                for _ in range(out.pop if type(out.pop) is int else 1):
                    if self.navigator.pop() is None:
                        break
            self._begin_move(self.navigator.push(out.push), was_root, now)
        elif out.pop:
            n = out.pop if type(out.pop) is int else 1          # pop=2: 편집기에서 지운 뒤 상세 화면까지
            first = last = None
            for _ in range(n):
                mv = self.navigator.pop()
                if mv is None:
                    break
                first, last = first or mv, mv
            if last is not None:
                self._begin_move(Move(first.from_entry, last.to_entry, -1), was_root, now)
        return CommandResult(setting=out.setting, ui=out.ui)

    def _settings_key(self, base: str, now: float) -> SettingsChange | None:
        if base in ("up", "down"):
            delta = -1 if base == "up" else 1
            self.settings_sel = (self.settings_sel + delta) % len(SETTINGS_ITEMS)
            self._sel.set(self.settings_sel)          # 지금 위치·속도에서 이어서 (빨리 눌러도 매끄럽게)
            return None
        if base == "enter":
            self._flash_elapsed = 0.0
            key = SETTINGS_ITEMS[self.settings_sel]
            if key == "source":
                return SettingsChange(key, "desktop" if self.state.source == "mic" else "mic")
            if key == "language":
                return SettingsChange(key, next_lang(self.state.language))
            return SettingsChange(key, not getattr(self.state, key))
        return None

    def toast(self, title: str, body: str, now: float) -> None:
        import time as _time
        self.activity.append((_time.time(), str(title), str(body)))
        self.toasts.append(Toast(title, body))
        if len(self.toasts) > MAX_TOASTS:
            del self.toasts[0]               # 가장 오래된 것(지금 보이는 것)을 버리고 다음 것을 처음부터
            self._toast_elapsed = 0.0

    def set_lcd_mode(self, on: bool) -> None:
        on = bool(on)
        if on != self.lcd_mode:
            self._badge_elapsed = 0.0
            if on:
                self._mode_flash_elapsed = 0.0
        self.lcd_mode = on

    # ── 프레임 ────────────────────────────────────────────────────────
    def frame(self, now: float, wall: datetime, analysis: AnalysisFrame | None,
              hold_progress: float, mic_missing: bool) -> np.ndarray:
        """보낼 프레임버퍼 (128, 160) uint16. 버퍼는 다음 프레임에 다시 쓰이니 보관하려면 복사할 것."""
        dt = 0.0 if self._last_now is None else min(MAX_DT, max(0.0, now - self._last_now))
        self._last_now = now
        self.last_dt = dt
        self._frame_args = (wall, analysis, hold_progress, mic_missing)
        self._advance(dt, analysis, now, wall)
        args = (wall, analysis, hold_progress, mic_missing)
        theme = THEMES[self.state.theme]
        self._tick_screen(dt, now)
        if self._fade_from is not None:
            ft, fl = self._fade_from
            self._compose(self._theme_a, THEMES[ft], fl, *args)
            self._compose(self._theme_b, theme, self.state.language, *args)
            alpha = int(round(min(1.0, self._fade_elapsed / FADE_S) * 255))
            self.core.crossfade(self._out, self._theme_a, self._theme_b, alpha)
        else:
            self._compose(self._out, theme, self.state.language, *args)
        if self._intro_elapsed < INTRO_S:
            render_intro(self.core, self._out, theme, self._intro_elapsed / INTRO_S)
        return self._out

    def _begin_move(self, move: Move | None, from_root: bool, now: float) -> None:
        if move is None:
            return
        self._slide_from = move.from_entry
        self._slide_from_root = from_root
        self._slide_dir = move.direction
        self._slide_elapsed = 0.0
        self._slide_started = now
        self.sliding = True
        self.slide_offset = 0
        scr = self.registry.get(self.navigator.top)
        if scr is not None:
            try:
                scr.on_show(self._ctx_view(now))
            except Exception:
                log.exception("화면 %s on_show 오류", scr.app_id)

    def _start_slide(self, fav_index: int, direction: int, now: float) -> None:
        was_root = self.navigator.at_root
        self._begin_move(self.navigator.goto_fav(fav_index, direction), was_root, now)

    def _ctx_view(self, now: float) -> View:
        wall, analysis, hold, mic = getattr(self, "_frame_args", (datetime.now(), None, 0.0, False))
        v = self._view(THEMES[self.state.theme], self.state.language, wall, analysis, hold, mic)
        v.now = now
        return v

    def _tick_screen(self, dt: float, now: float) -> None:
        scr = self.registry.get(self.navigator.top)
        if scr is None:
            return
        if scr.wants_pinctrl and self.svc.hub is not None:
            self.svc.hub.poller.want(True)
        try:
            scr._lang = self.state.language
            scr.tick(dt, self._ctx_view(now))
            out = getattr(scr, "pending", None)
            if out is not None:                     # tick에서 생긴 화면 이동 (예: 멜로디를 다 배움)
                scr.pending = None
                res = self._outcome(out, now)
                if res.setting is not None or res.ui:
                    self.tick_results.append(res)
        except Exception:
            log.exception("화면 %s tick 오류", scr.app_id)

    def _advance(self, dt: float, analysis: AnalysisFrame | None, now: float, wall: datetime) -> None:
        if self.sliding:
            self._slide_elapsed += dt
            if self._slide_elapsed >= SLIDE_S:
                self.sliding, self.slide_offset = False, W
            else:
                self.slide_offset = int(round(_ease_out(self._slide_elapsed / SLIDE_S) * W))

        if self.toasts:
            self._toast_elapsed += dt
            if self._toast_elapsed >= TOAST_IN_S + TOAST_HOLD_S + TOAST_OUT_S:
                self.toasts.pop(0)
                self._toast_elapsed = 0.0
        self.toast_y = self._toast_position()

        if self.state.language != self._last_lang:          # 언어가 바뀌면 크로스페이드
            self._fade_from, self._fade_elapsed = (self.state.theme, self._last_lang), 0.0
            self._last_lang = self.state.language
            self._last_values = {}
        if self._fade_from is not None:
            self._fade_elapsed += dt
            if self._fade_elapsed >= FADE_S:
                self._fade_from = None

        if self._sel.target != self.settings_sel:            # 밖에서 고른 줄을 바꿨어도 따라간다
            self._sel.set(self.settings_sel)
        self._sel.step(dt)
        for k, sp in self._knobs.items():
            sp.set(1.0 if getattr(self.state, k) else 0.0)
            sp.step(dt)
        self._flash_elapsed += dt
        self._badge_elapsed += dt
        self._mode_flash_elapsed += dt
        self._intro_elapsed += dt
        self._advance_rolls(dt)
        self._advance_digits(dt, wall)

        target = np.asarray(analysis.bands, dtype=np.float64) if analysis is not None else np.zeros(N_BANDS)
        dsp.smooth(target, self.bars_level, dt)
        self.peaks = np.maximum(self.bars_level, self.peaks - PEAK_FALL * dt)
        dsp.smooth(np.array([analysis.overall if analysis is not None else 0.0]), self._eye, dt)

        self._since_manual += dt
        self._idle += dt
        if analysis is not None and analysis.voiced:
            self._voiced_s, self._quiet_s = self._voiced_s + dt, 0.0
        else:
            self._voiced_s, self._quiet_s = 0.0, self._quiet_s + dt
        if self.sliding:
            return
        if (not self.navigator.at_root and self._idle >= self.ui.idle_home_s
                and self.registry.kind(self.navigator.top) == "menu"):
            self._begin_move(self.navigator.home(), False, now)      # 메뉴를 그냥 두면 홈으로
            return
        favs = self.navigator.favorites
        if not self.state.auto_page or not self.navigator.at_root or "freq" not in favs or favs[0] != "home":
            return
        if (self.navigator.fav_entry == "home" and self._voiced_s >= AUTO_ON_S
                and self._since_manual >= MANUAL_HOLD_S):
            self._start_slide(favs.index("freq"), 1, now)
            self._auto_entered = True
        elif self.navigator.fav_entry == "freq" and self._auto_entered and self._quiet_s >= AUTO_OFF_S:
            self._start_slide(0, -1, now)
            self._auto_entered = False

    def _advance_rolls(self, dt: float) -> None:
        for key in list(self.rolls):
            self.rolls[key][1] += dt
            if self.rolls[key][1] >= ROLL_S:
                del self.rolls[key]
        for key in SETTINGS_ITEMS:
            text = setting_value_text(key, self.state)
            old = self._last_values.get(key)
            if old is not None and old != text:
                self.rolls[key] = [old, 0.0]
            self._last_values[key] = text

    def _advance_digits(self, dt: float, wall: datetime) -> None:
        self._digit_elapsed += dt
        digits = clock_text(wall, self.ui.clock_24h, self.state.language)[1]
        if self._last_digits is not None and digits != self._last_digits:
            self._digit_prev, self._digit_elapsed = self._last_digits, 0.0
        self._last_digits = digits

    def _toast_position(self) -> int:
        if not self.toasts:
            return TOAST_HIDDEN
        t = self._toast_elapsed
        span = TOAST_TOP - TOAST_HIDDEN
        if t < TOAST_IN_S:
            return int(round(TOAST_HIDDEN + span * _ease_out_back(t / TOAST_IN_S)))
        if t < TOAST_IN_S + TOAST_HOLD_S:
            return TOAST_TOP
        return int(round(TOAST_TOP - span * _ease_in((t - TOAST_IN_S - TOAST_HOLD_S) / TOAST_OUT_S)))

    def _view(self, theme, lang, wall, analysis, hold_progress, mic_missing) -> View:
        fading = self._digit_prev is not None and self._digit_elapsed < DIGIT_FADE_S
        return View(wall=wall, frame=analysis, bars=self.bars_level, peaks=self.peaks, eye=float(self._eye[0]),
                    hold_progress=hold_progress, lcd_mode=self.lcd_mode, mic_missing=mic_missing,
                    clock_24h=self.ui.clock_24h, theme=theme, state=self.state, settings_sel=self.settings_sel,
                    lang=lang, sel_y=self.sel_pos, knobs={k: sp.value for k, sp in self._knobs.items()},
                    rolls={k: (old, e / ROLL_S) for k, (old, e) in self.rolls.items()},
                    flash=self.flash, clock_prev=self._digit_prev if fading else None,
                    clock_fade=_ease_out(self._digit_elapsed / DIGIT_FADE_S) if fading else 1.0,
                    now=self._last_now or 0.0, svc=self.svc, favorites=self.navigator.favorites)

    def _compose(self, dst: np.ndarray, theme, lang, wall, analysis, hold_progress, mic_missing) -> None:
        view = self._view(theme, lang, wall, analysis, hold_progress, mic_missing)
        if self.sliding:
            self._render_entry(self._page_a, self._slide_from, view, self._slide_from_root)
            self._render_entry(self._page_b, self.navigator.top, view, self.navigator.at_root)
            self._compose_slide(dst, self._page_a, self._page_b, theme)
        else:
            self._render_entry(dst, self.navigator.top, view, self.navigator.at_root)
        if self.ring is not None:
            from ..ui.clock_apps import render_ring
            render_ring(self.core, self.fonts, dst, self.ring, view)
        if self.toasts and self.toast_y > TOAST_HIDDEN:
            render_toast(self.core, self.fonts, dst, self.toasts[0].title, self.toasts[0].body, self.toast_y,
                         theme, lang)
        if self.lcd_mode or self._badge_elapsed < BADGE_S:
            p = self._badge_elapsed / BADGE_S
            slide = (1.0 - _ease_out(p)) if self.lcd_mode else _ease_in(p)
            render_badge(self.core, self.fonts, dst, theme, lang, slide)
        if self._mode_flash_elapsed < MODE_FLASH_S:
            render_frame_flash(self.core, dst, theme, 1.0 - _ease_out(self._mode_flash_elapsed / MODE_FLASH_S))

    def _render_entry(self, dst: np.ndarray, entry, view: View, root: bool) -> None:
        """화면 하나. 즐겨찾기(root)면 아래에 위치 점, 쌓인 화면이면 키 안내 줄."""
        from .. import appids
        lang = view.lang
        favs = self.navigator.favorites
        dots = (len(favs), self.state.page % len(favs)) if root else None
        sid = entry_id(entry)
        if self.registry.is_classic(entry):
            title = strings(lang)["pages"][CLASSIC[sid]] if sid != "home" or root else appids.title("home", lang)
            render_classic(self.core, self.fonts, dst, CLASSIC[sid], view, title, dots)
            if not root:
                hints = [("left", "뒤로" if lang != "zh" else "返回")]
                if sid == "settings":
                    hints += [("OK", "바꾸기" if lang != "zh" else "切换"), ("ud", "고르기" if lang != "zh" else "选择")]
                draw_hints(self.core, self.fonts, dst, hints, view)
            return
        scr = self.registry.get(entry)
        self.core.fill(dst, view.theme.bg)
        scr._lang = lang
        try:
            scr.render(dst, view)
        except Exception:
            log.exception("화면 %s 그리기 오류", scr.app_id)
            self.core.fill(dst, view.theme.bg)
            draw_error(self.core, self.fonts, dst, view)
        if getattr(scr, "fullscreen", False):
            return
        self.core.fill_rect(dst, 0, 0, W, 14, view.theme.bg)
        draw_title(self.core, self.fonts, dst, scr.title(lang), scr.corner(view), view)
        draw_mic(self.core, self.fonts, dst, view)
        if root:
            draw_dots(self.core, dst, dots[0], dots[1], view.theme)
        else:
            draw_hints(self.core, self.fonts, dst, scr.hints(lang), view)

    def _compose_slide(self, dst: np.ndarray, old: np.ndarray, new: np.ndarray, theme) -> None:
        """새 화면이 덮으며 들어오고, 나가는 화면은 천천히 밀리며 어두워진다 + 경계에 빛 한 줄."""
        off = self.slide_offset
        e = off / W
        s = int(round(off * PARALLAX))
        if self._slide_dir > 0:
            dst[:, W - off:] = new[:, :off]
            dst[:, :W - off] = old[:, s:s + W - off]
            out_x0, out_w, seam = 0, W - off, W - off
            shadow = range(seam - 6, seam)
        else:
            dst[:, :off] = new[:, W - off:]
            dst[:, off:] = old[:, off - s:W - s]
            out_x0, out_w, seam = off, W - off, off
            shadow = range(seam + 5, seam - 1, -1)
        if out_w <= 0:
            return
        self.core.blend_rect(dst, out_x0, 0, out_w, H, 0x0000, int(round(e * 150)))
        for k, x in enumerate(shadow):                       # 경계 쪽으로 갈수록 진한 그림자
            self.core.blend_rect(dst, x, 0, 1, H, 0x0000, 20 + k * 18)
        glow = int(round(180 * (1.0 - abs(2.0 * e - 1.0))))
        self.core.blend_rect(dst, seam - 1, 0, 2, H, theme.accent, glow)
