"""통합본(3.1) 검토에서 찾아 고친 것."""
import sys
import threading

import pytest

from soundclock.gpio.manager import PinEvent
from soundclock.ui.gpio_apps import PinDetail

import test_zero_ui
from test_zero_ui import ZRig

no_screen_errors = test_zero_ui.no_screen_errors


def pin_ev(i: int, name: str = "lamp") -> PinEvent:
    return PinEvent(name, "0", "1", "external", float(i), 1765600000.0 + i, on_before=False, on_after=True,
                    duty=1.0)


@pytest.fixture
def busy_switch():
    """스레드를 아주 자주 바꿔서, 다른 스레드가 끼어드는 틈을 늘 만든다."""
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    yield
    sys.setswitchinterval(old)


def flood(recent, stop: threading.Event) -> None:
    """GPIO 서비스 스레드처럼 핀 기록에 사건을 쉬지 않고 넣는다."""
    i = 1000
    while not stop.is_set():
        recent.append(pin_ev(i, "lamp" if i % 2 else "fan"))
        i += 1


def test_pin_events_page_reads_a_snapshot_while_the_gpio_thread_logs(tmp_path, busy_switch):
    r = ZRig(tmp_path)
    recent = r.hub.log.recent
    for i in range(200):
        recent.append(pin_ev(i))
    scr = PinDetail(r.app.screen.core, r.app.screen.fonts, r.app.svc, "lamp")
    stop = threading.Event()
    t = threading.Thread(target=flood, args=(recent, stop))
    t.start()
    try:
        for _ in range(300):
            assert all(e.name == "lamp" for e in scr._my_events())
    finally:
        stop.set()
        t.join()


def test_pin_dashboard_counts_outside_changes_while_the_gpio_thread_logs(tmp_path, busy_switch):
    from soundclock.ui import gpio_apps as ga
    r = ZRig(tmp_path)
    recent = r.hub.log.recent
    for i in range(200):
        recent.append(pin_ev(i))
    stop = threading.Event()
    t = threading.Thread(target=flood, args=(recent, stop))
    t.start()
    try:
        for _ in range(300):
            assert ga.count_outside(r.hub) > 0
    finally:
        stop.set()
        t.join()
    assert ga.count_outside(None) == 0


def test_melody_screen_reads_heard_notes_while_the_analysis_thread_adds(busy_switch):
    from collections import deque
    from types import SimpleNamespace
    from soundclock.ui.sound_apps import heard_notes
    listen = SimpleNamespace(recent=deque(maxlen=8))
    stop = threading.Event()

    def analysis():
        i = 0
        while not stop.is_set():
            listen.recent.append((60 + i % 12, 100.0))
            i += 1
    t = threading.Thread(target=analysis)
    t.start()
    try:
        for _ in range(3000):
            assert len(heard_notes(listen, 101.0)) <= 8
    finally:
        stop.set()
        t.join()
    listen.recent.clear()
    listen.recent.extend([(60, 90.0), (62, 99.0), (64, 100.5)])
    assert heard_notes(listen, 101.0) == [62, 64]          # 3초 안에 들은 음만
    assert heard_notes(None, 101.0) == []


def test_restart_self_keeps_arguments_with_spaces(monkeypatch):
    import os
    import shlex
    from soundclock.ui.sys_apps import restart_self
    monkeypatch.setattr(os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(sys, "argv", ["soundclock", "--config", "/home/pi/내 설정.toml", "--lang", "ko"])
    calls = []
    restart_self(spawn=lambda argv, **kw: calls.append(argv))
    script = calls[0][2]
    assert script.startswith("sleep 2; exec ")
    words = shlex.split(script.split("exec ", 1)[1])
    assert words[0] == sys.executable and words[1:3] == ["-m", "soundclock"]
    assert words[3:] == ["--config", "/home/pi/내 설정.toml", "--lang", "ko"]
