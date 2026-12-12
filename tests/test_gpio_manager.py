from soundclock.gpio.backend import FakeBackend, make_backend
from soundclock.gpio.manager import GpioManager
from soundclock.gpio.spec import ButtonsConfig, GpioConfig, PinSpec


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def _mgr(*specs, buttons=ButtonsConfig(), backend=None):
    clk = Clock()
    events, buttons_seen, notices = [], [], []
    be = backend or FakeBackend()
    m = GpioManager(GpioConfig(pins=tuple(specs), buttons=buttons), be, clock=clk,
                    wall=lambda: 1_800_000_000.0 + clk.t, on_event=events.append,
                    on_button=buttons_seen.append, on_notice=lambda n, w: notices.append((n, w)))
    return m, be, clk, events, buttons_seen, notices


def test_start_events_and_initial_value():
    m, be, clk, ev, *_ = _mgr(PinSpec("lamp", 17, initial=True), PinSpec("led", 18, mode="pwm"))
    assert [(e.name, e.new, e.source) for e in ev] == [("lamp", "1", "start"), ("led", "0%", "start")]
    assert be.devices[17].level == 1.0 and m.is_on("lamp") and not m.is_on("led")


def test_set_on_off_toggle_and_pwm_values():
    m, be, clk, ev, *_ = _mgr(PinSpec("lamp", 17), PinSpec("led", 18, mode="pwm"))
    ev.clear()
    assert m.set("lamp", "on", "lcd") is None and be.devices[17].level == 1.0
    assert m.set("lamp", "on", "lcd") is None          # 같은 값은 사건 없음
    assert m.set("lamp", "toggle", "terminal") is None and not m.is_on("lamp")
    assert m.set("led", "40%", "scene") is None and m.value("led") == "40%"
    assert m.set("led", "off", "lcd") is None
    assert m.set("led", "on", "lcd") is None and m.value("led") == "40%"   # 마지막 밝기로 켜짐
    assert [(e.name, e.old, e.new, e.source) for e in ev] == [
        ("lamp", "0", "1", "lcd"), ("lamp", "1", "0", "terminal"),
        ("led", "0%", "40%", "scene"), ("led", "40%", "0%", "lcd"), ("led", "0%", "40%", "lcd")]
    assert ev[0].on_after and not ev[0].on_before and ev[2].duty == 0.4


def test_set_errors_are_sentences():
    m, *_ = _mgr(PinSpec("lamp", 17), PinSpec("door", 27, mode="in"))
    assert "없어요" in m.set("nope", "on", "lcd")
    assert "입력" in m.set("door", "on", "lcd")
    assert "모르는 값" in m.set("lamp", "blue", "lcd")
    assert "쓸 수 없어요" in m.set("lamp", "40%", "lcd")


def test_pin_that_fails_to_open_stays_listed_with_error():
    m, *_ = _mgr(PinSpec("lamp", 17), backend=FakeBackend(fail_pins=(17,)))
    assert m.names == ["lamp"] and "busy" in m.pin_error("lamp")
    assert "열지 못했어요" in m.set("lamp", "on", "lcd")


def test_pulse_returns_to_previous_value_on_tick():
    m, be, clk, ev, *_ = _mgr(PinSpec("bell", 17))
    ev.clear()
    m.set("bell", "pulse:300", "terminal")
    assert m.is_on("bell")
    clk.t += 0.2
    m.tick()
    assert m.is_on("bell")
    clk.t += 0.2
    m.tick()
    assert not m.is_on("bell") and [e.new for e in ev] == ["1", "0"] and ev[1].source == "terminal"


def test_servo_angle_and_percent_and_detach():
    m, be, clk, ev, *_ = _mgr(PinSpec("arm", 12, mode="servo"))
    assert m.value("arm") == "-" and not m.is_on("arm")
    m.set("arm", "30deg", "lcd")
    assert be.devices[12].angle == 30.0 and m.value("arm") == "30°"
    m.set("arm", "100%", "lcd")
    assert be.devices[12].angle == 90.0
    m.set("arm", "off", "lcd")
    assert be.devices[12].angle is None and m.value("arm") == "-"


def test_input_edges_become_events_on_tick_only():
    m, be, clk, ev, *_ = _mgr(PinSpec("door", 27, mode="in"))
    ev.clear()
    be.drive(27, True)
    assert ev == []
    m.tick()
    be.drive(27, True)                 # 같은 값 두 번은 하나
    be.drive(27, False)
    m.tick()
    assert [(e.new, e.source) for e in ev] == [("1", "button"), ("0", "button")]


def test_count_pin_sums_per_second_and_reports_hz():
    m, be, clk, ev, *_ = _mgr(PinSpec("flow", 22, mode="count"))
    ev.clear()
    m.tick()
    for _ in range(25):
        be.drive(22, True)
    hz, avg, total = m.pulse_info("flow")
    assert (hz, total) == (25.0, 25)
    clk.t += 1.0
    m.tick()
    assert [(e.kind, e.count) for e in ev] == [("pulse", 25)]
    clk.t += 1.5
    m.tick()
    hz, avg, total = m.pulse_info("flow")
    assert hz == 0.0 and avg == 12.5 and total == 25


def test_auto_off_and_warn_on():
    m, be, clk, ev, _, notices = _mgr(PinSpec("heater", 17, auto_off_min=1),
                                      PinSpec("tv", 18, warn_on_min=2))
    m.set("heater", "on", "lcd")
    m.set("tv", "on", "lcd")
    clk.t += 61
    m.tick()
    assert not m.is_on("heater") and ev[-1].source == "auto_off" and ("heater", "auto_off") in notices
    clk.t += 60
    m.tick()
    m.tick()
    assert m.is_on("tv") and notices.count(("tv", "warn_on")) == 1


def test_follow_level_and_pause_after_manual_change():
    m, be, clk, ev, *_ = _mgr(PinSpec("glow", 18, mode="pwm", follow="level"),
                              PinSpec("lamp", 17, follow="level"), PinSpec("v", 5, follow="voiced"))
    ev.clear()
    m.follow_update(0.6, True)
    assert m.value("glow") == "60%" and m.is_on("lamp") and m.is_on("v")
    m.follow_update(0.45, False)
    assert m.value("glow") == "45%" and m.is_on("lamp") and not m.is_on("v")   # 40~50%는 그대로
    glow_events = [e for e in ev if e.name == "glow"]
    assert len(glow_events) == 1                                                # 켜짐만 사건
    m.set("lamp", "off", "lcd")
    m.follow_update(0.9, True)
    assert not m.is_on("lamp")
    clk.t += 31
    m.follow_update(0.9, True)
    assert m.is_on("lamp")


def test_buttons_press_repeat_and_long_back():
    m, be, clk, ev, seen, _ = _mgr(buttons=ButtonsConfig(up=5, back=6))
    be.drive(5, True)
    m.tick()
    clk.t += 0.6
    m.tick()
    clk.t += 0.16
    m.tick()
    be.drive(5, False)
    m.tick()
    be.drive(6, True)
    m.tick()
    clk.t += 1.2
    be.drive(6, False)
    m.tick()
    assert seen == ["up", "up:rep", "up:rep", "back", "home"]


def test_external_change_and_close_turns_outputs_off():
    m, be, clk, ev, *_ = _mgr(PinSpec("lamp", 17), PinSpec("relay", 18, active_high=False))
    ev.clear()
    m.external("lamp", True)
    m.external("relay", False)         # active_high=false라 LOW = 켜짐
    assert m.is_on("lamp") and m.is_on("relay") and {e.source for e in ev} == {"external"}
    m.close()
    assert [(e.name, e.source) for e in ev[2:]] == [("lamp", "end"), ("relay", "end")]
    assert be.devices[17].closed and be.devices[18].closed


def test_make_backend_never_raises():
    be = make_backend(enabled=False)
    assert be.name == "fake" and "꺼져" in be.error
    be = make_backend(enabled=True)    # 이 컨테이너는 Pi가 아니다
    assert be.name in ("fake", "gpiozero")
