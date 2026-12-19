"""데스크톱 알림 카드 띄우기 (GTK3, Wayland면 gtk-layer-shell).

show()는 아무 스레드에서나 불러도 되고, 실제 창 작업은 GLib.idle_add로 GTK 메인 스레드에서 한다.
데스크톱 세션이 없거나 GTK를 못 불러오면 HeadlessNotifier로 조용히 대체된다.
"""
from __future__ import annotations

import logging
import os
import time
from types import SimpleNamespace
from typing import Protocol

from .anim import CARD_H, CARD_W, MARGIN, MAX_CARDS, PUSH_S, CardTimeline, ease_out_cubic, stack_tops

log = logging.getLogger(__name__)


class Notifier(Protocol):
    def show(self, title: str, body: str) -> None: ...


class HeadlessNotifier:
    """알림 카드를 못 띄우는 환경(SSH, 데스크톱 없음)용: 로그에만 남긴다."""

    def show(self, title: str, body: str) -> None:
        log.info("알림: %s — %s", title, body)


def _import_gtk() -> SimpleNamespace:
    import cairo
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    from .cardpaint import paint_card
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell
    except (ValueError, ImportError):
        GtkLayerShell = None
    return SimpleNamespace(Gtk=Gtk, Gdk=Gdk, GLib=GLib, GtkLayerShell=GtkLayerShell, cairo=cairo, paint_card=paint_card)


def create_notifier(env=os.environ, import_gtk=_import_gtk) -> Notifier:
    wayland = bool(env.get("WAYLAND_DISPLAY")) and env.get("GDK_BACKEND", "") != "x11"
    if not wayland and not env.get("DISPLAY"):
        log.info("데스크톱 세션이 없어 알림 카드는 쓰지 않아요")
        return HeadlessNotifier()
    try:
        mods = import_gtk()
    except Exception as e:                       # ImportError, ValueError(typelib 없음) 등
        log.warning("GTK를 불러오지 못해 알림 카드는 쓰지 않아요: %s", e)
        return HeadlessNotifier()
    layer = mods.GtkLayerShell if wayland else None
    if wayland and layer is None:
        log.warning("gtk-layer-shell이 없어 알림 카드를 일반 창으로 띄워요")
    return GtkNotifier(mods, layer, wayland)


class GtkNotifier:
    def __init__(self, mods, layer, wayland: bool = True):
        self.mods, self.layer, self.wayland = mods, layer, wayland
        self.cards: list[_Card] = []             # 0번이 가장 새 카드(맨 위)
        self._checked = False

    def show(self, title: str, body: str) -> None:
        self.mods.GLib.idle_add(self._show_main, title, body)

    # ── 여기부터는 GTK 메인 스레드 ─────────────────────────────────────
    def _show_main(self, title: str, body: str) -> bool:
        try:
            self._add_card(title, body)
        except Exception:
            log.exception("알림 카드를 띄우지 못했어요")
        return False                              # GLib.SOURCE_REMOVE

    def _add_card(self, title: str, body: str) -> None:
        if not self._checked:
            self._checked = True
            if self.layer is not None:
                try:
                    supported = self.layer.is_supported()
                except Exception:
                    supported = True
                if not supported:
                    log.warning("이 컴포지터는 layer-shell을 지원하지 않아 일반 창으로 띄워요")
                    self.layer = None
        now = time.monotonic()
        active = [c for c in self.cards if not c.leaving(now)]
        if len(active) >= MAX_CARDS:
            active[-1].timeline.dismiss(now)      # 4장째가 오면 가장 오래된 카드부터 나감
        self.cards.insert(0, _Card(self, title, body, now))
        self._restack(now)

    def _restack(self, now: float) -> None:
        for card, y in zip(self.cards, stack_tops(len(self.cards))):
            card.move_to_slot(y, now)

    def _remove(self, card: "_Card") -> None:
        if card in self.cards:
            self.cards.remove(card)
            self._restack(time.monotonic())

    def dark(self) -> bool:
        try:
            s = self.mods.Gtk.Settings.get_default()
            name = s.get_property("gtk-theme-name") or ""
            return bool(s.get_property("gtk-application-prefer-dark-theme")) or "dark" in name.lower()
        except Exception:
            return False


class _Card:
    def __init__(self, owner: GtkNotifier, title: str, body: str, now: float):
        Gtk, Gdk = owner.mods.Gtk, owner.mods.Gdk
        self.owner, self.title, self.body = owner, title, body
        self.timeline = CardTimeline(now)
        self.dark = owner.dark()
        self._slotted = False
        self.y_from = self.y_to = float(MARGIN)
        self.y_t0 = now
        popup = owner.layer is None and not owner.wayland      # X11: 창 관리자 장식 없는 팝업
        win = Gtk.Window(type=Gtk.WindowType.POPUP if popup else Gtk.WindowType.TOPLEVEL)
        win.set_title("soundclock")
        win.set_app_paintable(True)
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_size_request(CARD_W, CARD_H)
        win.set_default_size(CARD_W, CARD_H)
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_keep_above(True)
        win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        screen = win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)
        win.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
                       | Gdk.EventMask.BUTTON_PRESS_MASK)
        win.connect("draw", self._on_draw)
        win.connect("enter-notify-event", self._on_enter)
        win.connect("leave-notify-event", self._on_leave)
        win.connect("button-press-event", self._on_click)
        L = owner.layer
        if L is not None:
            L.init_for_window(win)
            L.set_layer(win, L.Layer.OVERLAY)
            L.set_anchor(win, L.Edge.TOP, True)
            L.set_anchor(win, L.Edge.RIGHT, True)
            if hasattr(L, "set_keyboard_mode"):
                L.set_keyboard_mode(win, L.KeyboardMode.NONE)
            else:
                L.set_keyboard_interactivity(win, False)
            L.set_exclusive_zone(win, 0)
            L.set_namespace(win, "soundclock-notify")
        self.win = win
        self._apply_position(now)
        win.show_all()
        win.add_tick_callback(self._on_tick)

    def leaving(self, now: float) -> bool:
        return self.timeline.leaving(now)

    def move_to_slot(self, y: int, now: float) -> None:
        if not self._slotted:
            self._slotted = True
            self.y_from = self.y_to = float(y)
            return
        if y != self.y_to:
            self.y_from, self.y_to, self.y_t0 = self.current_y(now), float(y), now

    def current_y(self, now: float) -> float:
        return self.y_from + (self.y_to - self.y_from) * ease_out_cubic((now - self.y_t0) / PUSH_S)

    def _apply_position(self, now: float) -> None:
        x_off = self.timeline.x_offset(now)
        y = int(round(self.current_y(now)))
        L = self.owner.layer
        if L is not None:
            L.set_margin(self.win, L.Edge.TOP, y)
            L.set_margin(self.win, L.Edge.RIGHT, int(round(MARGIN - x_off)))
        elif not self.owner.wayland:
            display = self.owner.mods.Gdk.Display.get_default()
            mon = display.get_primary_monitor() or display.get_monitor(0)
            geo = mon.get_geometry()
            self.win.move(int(round(geo.x + geo.width - CARD_W - MARGIN + x_off)), geo.y + y)
        # Wayland인데 layer-shell이 없으면 위치는 컴포지터가 정한다(페이드만)

    def _on_tick(self, widget, frame_clock) -> bool:
        now = time.monotonic()
        if self.timeline.done(now):
            self.win.destroy()
            self.owner._remove(self)
            return False
        self._apply_position(now)
        widget.queue_draw()
        return True

    def _on_draw(self, widget, cr) -> bool:
        cairo = self.owner.mods.cairo
        now = time.monotonic()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.push_group()
        self.owner.mods.paint_card(cr, self.title, self.body, self.timeline.progress(now), self.dark)
        cr.pop_group_to_source()
        cr.paint_with_alpha(self.timeline.opacity(now))
        return False

    def _on_enter(self, widget, event) -> bool:
        self.timeline.pause(time.monotonic())
        return False

    def _on_leave(self, widget, event) -> bool:
        self.timeline.resume(time.monotonic())
        return False

    def _on_click(self, widget, event) -> bool:
        self.timeline.dismiss(time.monotonic())
        return True
