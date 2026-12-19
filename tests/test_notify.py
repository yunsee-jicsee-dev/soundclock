from types import SimpleNamespace

from soundclock.desktop.anim import CARD_W, MARGIN, CardTimeline, stack_tops
from soundclock.desktop.notify import GtkNotifier, HeadlessNotifier, create_notifier


def test_timeline():
    tl = CardTimeline(0.0)
    assert tl.x_offset(0.0) == CARD_W + MARGIN and tl.opacity(0.0) == 0
    assert tl.x_offset(0.36) == 0 and tl.opacity(0.36) == 1
    assert abs(tl.progress(0.36 + 2.0) - 0.5) < 1e-9
    tl.pause(1.0)
    tl.resume(3.0)
    assert abs(tl.progress(3.0) - tl.progress(1.0)) < 1e-9                  # 멈춘 동안 그대로
    assert not tl.done(0.36 + 4.0 + 2.0) and tl.done(0.36 + 4.0 + 2.0 + 0.24 + 0.01)
    tl2 = CardTimeline(0.0)
    tl2.dismiss(1.0)
    assert tl2.done(1.25)
    assert stack_tops(3) == [12, 96, 180]


def test_timeline_exit_motion_and_pause_while_hovered():
    tl = CardTimeline(0.0)
    tl.pause(1.0)
    assert not tl.done(100.0) and tl.x_offset(100.0) == 0                   # 마우스가 올라가 있으면 안 사라짐
    tl.resume(100.0)
    start = 0.36 + 4.0 + 99.0
    assert 0 < tl.x_offset(start + 0.12) < CARD_W + MARGIN and 0 < tl.opacity(start + 0.12) < 1
    assert tl.done(start + 0.25)


def test_create_notifier_fallbacks():                   # Review Focus 5
    assert isinstance(create_notifier(env={}), HeadlessNotifier)

    def broken():
        raise ImportError("no gi")

    assert isinstance(create_notifier(env={"WAYLAND_DISPLAY": "wayland-0"}, import_gtk=broken), HeadlessNotifier)
    mods = SimpleNamespace(Gtk=object(), Gdk=object(), GLib=object(), GtkLayerShell=None)
    n = create_notifier(env={"WAYLAND_DISPLAY": "wayland-0"}, import_gtk=lambda: mods)
    assert isinstance(n, GtkNotifier) and n.layer is None                  # layer-shell 없으면 일반 창
    x11 = create_notifier(env={"DISPLAY": ":0"}, import_gtk=lambda: SimpleNamespace(**{**vars(mods), "GtkLayerShell": 1}))
    assert isinstance(x11, GtkNotifier) and x11.layer is None              # X11에서는 layer-shell을 안 씀
    HeadlessNotifier().show("제목", "본문")                                 # 예외 없이 조용히


def test_timeline_leaving_flag():
    tl = CardTimeline(0.0)
    assert not tl.leaving(1.0)
    tl.dismiss(1.0)
    assert tl.leaving(1.1) and not CardTimeline(0.0).leaving(4.0) and CardTimeline(0.0).leaving(4.4)
